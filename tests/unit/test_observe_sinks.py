"""The hub's forwarding to its own stores: address cache, status mapping, logins and the real POST."""

from __future__ import annotations

import http.client
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from stackhull.apps import generations
from stackhull.core.secrets import SecretNotFound
from stackhull.lifecycle import health, records
from stackhull.observe import sinks


class Store:
    """Stands in for the secret store: ``get(name).reveal()`` or ``SecretNotFound``."""

    def __init__(self, **values):
        self.values = values

    def get(self, name):
        if name not in self.values:
            raise SecretNotFound(name)
        return SimpleNamespace(reveal=lambda v=self.values[name]: v)


@pytest.fixture(autouse=True)
def _clean():
    sinks.forget_addresses()
    yield
    sinks.forget_addresses()


@pytest.fixture
def sent(monkeypatch):
    calls = []
    state = {"status": 204, "raises": None}

    def send(url, headers, body, timeout):
        calls.append((url, headers, body, timeout))
        if state["raises"]:
            raise state["raises"]
        return state["status"]

    monkeypatch.setattr(sinks, "_send", send)
    monkeypatch.setattr(sinks, "missing", lambda rt: [])
    monkeypatch.setattr(sinks, "_resolve", lambda rt, app: f"http://10.0.0.1:{9090 if app == 'prometheus' else 3100}")
    return SimpleNamespace(calls=calls, state=state)


RT = SimpleNamespace(secrets=Store())


def test_missing_lists_the_uninstalled_stores_in_order(monkeypatch):
    monkeypatch.setattr(records, "installed_apps", lambda db: ["loki"])
    assert sinks.missing(SimpleNamespace(db=None)) == ["prometheus"]
    monkeypatch.setattr(records, "installed_apps", lambda db: [])
    assert sinks.missing(SimpleNamespace(db=None)) == ["prometheus", "loki"]


def test_metrics_go_to_the_remote_write_path_without_a_login_before_it_exists(sent):
    sinks.forward_metrics(RT, b"snappy")
    (url, headers, body, timeout) = sent.calls[0]
    assert url == "http://10.0.0.1:9090/api/v1/write" and body == b"snappy" and timeout == sinks.TIMEOUT_S
    assert headers == sinks.METRICS_HEADERS and "Authorization" not in headers


def test_metrics_carry_the_stored_login_and_it_follows_a_rotation(sent):
    store = Store(**{"prometheus.web_password": "one"})
    rt = SimpleNamespace(secrets=store)
    sinks.forward_metrics(rt, b"x")
    first = sent.calls[-1][1]["Authorization"]
    assert first.startswith("Basic ") and sinks.metrics_login(rt) == {"Authorization": first}
    store.values["prometheus.web_password"] = "two"
    sinks.forward_metrics(rt, b"x")
    assert sent.calls[-1][1]["Authorization"] != first


def test_logs_are_posted_as_compact_utf8_json_with_the_gateway_login(sent):
    rt = SimpleNamespace(secrets=Store(**{"loki.web_password": "pw"}))
    sinks.forward_logs(RT, {"streams": [{"line": "é"}]})
    url, headers, body, _ = sent.calls[0]
    assert url == "http://10.0.0.1:3100/loki/api/v1/push" and "Authorization" not in headers
    assert body == '{"streams":[{"line":"é"}]}'.encode()
    assert headers["Content-Type"] == "application/json"
    sinks.forward_logs(rt, {})
    assert sent.calls[1][1]["Authorization"].startswith("Basic ")


def test_a_store_that_is_not_installed_is_missing_and_nothing_is_sent(sent, monkeypatch):
    monkeypatch.setattr(sinks, "missing", lambda rt: ["loki"])
    with pytest.raises(sinks.SinkMissing, match="loki is not installed"):
        sinks.forward_logs(RT, {})
    assert not sent.calls


def test_the_address_is_cached_until_a_failure_drops_it(sent, monkeypatch):
    lookups = []
    monkeypatch.setattr(sinks, "_resolve", lambda rt, app: lookups.append(app) or "http://10.0.0.2:9090")
    sinks.forward_metrics(RT, b"a")
    sinks.forward_metrics(RT, b"b")
    assert lookups == ["prometheus"] and sinks.store_base(RT, "prometheus") == "http://10.0.0.2:9090"
    sent.state["status"] = 500
    with pytest.raises(sinks.SinkFailed):
        sinks.forward_metrics(RT, b"c")
    sent.state["status"] = 204
    sinks.forward_metrics(RT, b"d")
    assert lookups == ["prometheus", "prometheus"]


def test_the_cache_expires_after_its_ttl(sent, monkeypatch):
    lookups = []
    monkeypatch.setattr(sinks, "_resolve", lambda rt, app: lookups.append(app) or "http://10.0.0.2:9090")
    clock = [1000.0]
    monkeypatch.setattr(sinks.time, "monotonic", lambda: clock[0])
    sinks.store_base(RT, "prometheus")
    clock[0] += sinks.ADDRESS_TTL_S - 1
    sinks.store_base(RT, "prometheus")
    assert len(lookups) == 1
    clock[0] += 2
    sinks.store_base(RT, "prometheus")
    assert len(lookups) == 2


@pytest.mark.parametrize(("status", "cls", "text"), [
    (429, sinks.SinkBusy, "429"),
    (400, sinks.SinkRefused, "refused the data (400)"),
    (413, sinks.SinkRefused, "413"),
    (422, sinks.SinkRefused, "422"),
    (401, sinks.SinkLogin, "login (401)"),
    (403, sinks.SinkLogin, "403"),
    (404, sinks.SinkFailed, "answered 404"),
    (503, sinks.SinkFailed, "answered 503"),
])
def test_each_answer_maps_to_its_own_error(sent, status, cls, text):
    sent.state["status"] = status
    with pytest.raises(sinks.SinkFailed) as info:
        sinks.forward_metrics(RT, b"x")
    assert type(info.value) is cls and text in str(info.value)


def test_a_404_is_retryable_not_a_refusal(sent):
    sent.state["status"] = 404
    with pytest.raises(sinks.SinkFailed) as info:
        sinks.forward_metrics(RT, b"x")
    assert not isinstance(info.value, sinks.SinkRefused)


@pytest.mark.parametrize("exc", [ConnectionRefusedError("secret-host"), http.client.BadStatusLine("x"), TimeoutError()])
def test_a_transport_failure_reports_the_class_only(sent, exc):
    sent.state["raises"] = exc
    with pytest.raises(sinks.SinkFailed) as info:
        sinks.forward_metrics(RT, b"x")
    assert type(exc).__name__ in str(info.value) and "secret-host" not in str(info.value)


# ---------------------------------------------------------------- address lookup


def _patch_lookup(monkeypatch, *, ip="172.30.0.5", port=9090, fail=False):
    def manifest_for(rt, app):
        if fail:
            raise RuntimeError("boom")
        return SimpleNamespace(id=app)

    monkeypatch.setattr(generations, "manifest_for", manifest_for)
    monkeypatch.setattr(health, "running", lambda rt, m: SimpleNamespace(http_port=port))
    monkeypatch.setattr(health, "_address", lambda rt, name, info: ip)


def _rt():
    return SimpleNamespace(docker=SimpleNamespace(inspect_container=lambda name: {"name": name}))


def test_resolve_builds_the_bridge_url_from_the_running_container(monkeypatch):
    _patch_lookup(monkeypatch)
    assert sinks.__dict__["_resolve"](_rt(), "prometheus") == "http://172.30.0.5:9090"


@pytest.mark.parametrize("kwargs", [{"ip": None}, {"port": None}, {"fail": True}])
def test_resolve_says_missing_when_there_is_no_address(monkeypatch, kwargs):
    _patch_lookup(monkeypatch, **kwargs)
    with pytest.raises(sinks.SinkMissing):
        sinks.__dict__["_resolve"](_rt(), "loki")


def test_a_lookup_failure_names_the_exception_class_only(monkeypatch):
    _patch_lookup(monkeypatch, fail=True)
    with pytest.raises(sinks.SinkMissing, match=r"\(RuntimeError\)") as info:
        sinks.__dict__["_resolve"](_rt(), "loki")
    assert "boom" not in str(info.value)


# ---------------------------------------------------------------- the real POST


class _Handler(BaseHTTPRequestHandler):
    seen: list = []
    status = 204

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        type(self).seen.append((self.path, self.headers.get("X-Test"), self.rfile.read(n)))
        self.send_response(type(self).status)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *a):
        pass


def test_post_sends_the_body_and_returns_the_status_without_following_redirects():
    _Handler.seen = []
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/v1/write"
        assert sinks._post(url, {"X-Test": "1"}, b"payload", 5.0) == 204
        _Handler.status = 302
        assert sinks._post(url, {}, b"", 5.0) == 302
    finally:
        _Handler.status = 204
        server.shutdown()
        server.server_close()
    assert _Handler.seen[0] == ("/api/v1/write", "1", b"payload")


def test_json_payload_round_trips_through_the_logs_body(sent):
    sinks.forward_logs(RT, {"a": [1, "b"]})
    assert json.loads(sent.calls[0][2]) == {"a": [1, "b"]}
