"""A health probe that sends basic auth from the app's own secret (Prometheus' login), and one without a login yet."""

from __future__ import annotations

import base64
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from test_health import Gate

from stackhull.apps.registry import Registry
from stackhull.core.secrets import SecretNotFound
from stackhull.lifecycle import health
from stackhull.lifecycle.health import HealthGateFailed, probe_once
from stackhull.links import reconcile

PASSWORD = "probe-pass-Zq9"  # a test value: never in any detail or log line


class Store:
    def __init__(self, values=None, broken=False):
        self.values, self.broken = dict(values or {}), broken

    def exists(self, name):
        if self.broken:
            raise OSError("store unreadable")
        return name in self.values

    def get(self, name):
        if name not in self.values:
            raise SecretNotFound(name)
        return SimpleNamespace(reveal=lambda: self.values[name])


def login_server(password: str | None):
    """Like Prometheus with web.yml: 401 without the right login, 200 with it; ``None``: no login at all (200)."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            got = self.headers.get("Authorization")
            self.server.seen.append(got)
            want = None if password is None else "Basic " + base64.b64encode(f"stackhull:{password}".encode()).decode()
            status = 200 if want is None or got == want else 401
            self.send_response(status)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.seen = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


def _spec(port: int) -> str:
    return (f"{{ http: {{ container: main, port: {port}, path: /-/ready, expect: [200], "
            f"auth: {{ user: stackhull, secret: web_password }} }} }}")  # fmt: skip


@pytest.fixture
def gate_for(tmp_path):
    servers = []

    def make(password, stored):
        server, port = login_server(password)
        servers.append(server)
        gate = Gate(tmp_path, _spec(port), secrets=[{"name": "web_password", "kind": "password", "harvest": "preseed"}])
        gate.rt.secrets = stored
        gate.add()
        return gate, server

    yield make
    for s in servers:
        s.shutdown()


def test_the_bundled_prometheus_probe_expects_200_with_its_login():
    http = Registry.load().get("prometheus").health.http
    assert http.expect == (200,) and http.path == "/-/ready"
    assert (http.auth.user, http.auth.secret) == ("stackhull", "web_password")


def test_a_prometheus_with_its_login_passes_and_the_detail_never_holds_the_value(gate_for):
    gate, server = gate_for(PASSWORD, Store({"web.web_password": PASSWORD}))
    gate.run()  # start, restart, update and the backups gate all run health_gate
    assert gate.lines[-1] == health.PASS_LINE
    assert server.seen and all(s and s.startswith("Basic ") for s in server.seen)
    assert PASSWORD not in "\n".join(gate.lines)


def test_a_prometheus_without_a_login_yet_is_probed_without_one_and_passes(gate_for):
    gate, server = gate_for(None, Store())
    gate.run()
    assert gate.lines[-1] == health.PASS_LINE
    assert server.seen and set(server.seen) == {None}


def test_a_wrong_login_fails_the_gate_on_its_401(gate_for):
    gate, _ = gate_for(PASSWORD, Store({"web.web_password": "something-else"}))
    with pytest.raises(HealthGateFailed, match="-> 401"):
        gate.run(timeout=3)


def test_an_unreadable_store_probes_without_a_login(gate_for, caplog):
    gate, server = gate_for(None, Store(broken=True))
    gate.run()
    assert set(server.seen) == {None}
    assert "could not be read (OSError)" in caplog.text


def test_link_sync_and_the_sweep_probe_send_the_login_too(gate_for, monkeypatch):
    gate, server = gate_for(PASSWORD, Store({"web.web_password": PASSWORD}))
    assert probe_once(gate.app, gate.rt).ok  # the notify sweep's probe
    gate.rt.registry = SimpleNamespace(get=lambda _id: gate.app)
    monkeypatch.setattr(reconcile, "run_phase", lambda *a, **k: SimpleNamespace(ok=True, message=""))
    assert reconcile._health_error(gate.rt, None, "web") is None  # the link sync's probe
    gate.rt.secrets = Store()  # a Prometheus without its login: the link sync passes on its 200
    server.shutdown()
    plain, port = login_server(None)
    try:
        gate.app = gate.app.model_copy(update={"health": gate.app.health.model_copy(update={
            "http": gate.app.health.http.model_copy(update={"port": port})})})
        assert reconcile._health_error(gate.rt, None, "web") is None
        assert set(plain.seen) == {None}
    finally:
        plain.shutdown()


def test_rotating_the_login_gates_with_the_pending_value_and_succeeds(gate_for, monkeypatch):
    """The rotation renders the new hash; its gate must probe with the new value, not the store's old one."""
    from stackhull.lifecycle import rotate

    new = "probe-pass-new-Kp4"
    gate, server = gate_for(new, Store({"web.web_password": PASSWORD}))  # the app already runs with ``new``
    gate.rt.db = None  # records are stubbed below
    steps: list[str] = []
    ctx = SimpleNamespace(runtime=gate.rt, log=gate.lines.append, step=steps.append)
    monkeypatch.setattr(rotate, "spec_of", lambda m, name: SimpleNamespace(harvest="generate", kind="password"))
    monkeypatch.setattr(rotate, "run_phase", lambda *a, **k: SimpleNamespace(ok=True, status="skipped"))
    monkeypatch.setattr(rotate, "records", SimpleNamespace(get_app=lambda db, i: None,
                                                           active_deployment=lambda db, i: None))  # fmt: skip
    monkeypatch.setattr(rotate, "_prepare", lambda *a, **k: (SimpleNamespace(render=None), None))
    monkeypatch.setattr(rotate, "_rendered", lambda m, name, render: (False, True))
    monkeypatch.setattr(rotate, "_compose", lambda *a, **k: None)
    real_gate = health.health_gate
    monkeypatch.setattr(rotate, "health_gate", lambda c, m, **k: real_gate(c, m, timeout=3, **k))
    state = {"placed": set(), "healthy": False}
    overlay, _dep = rotate._apply(ctx, gate.app, "web_password", new, None, hook=False, state=state)
    assert state["healthy"] is True and gate.lines[-1] == health.PASS_LINE
    want = "Basic " + base64.b64encode(f"stackhull:{new}".encode()).decode()
    assert server.seen and set(server.seen) == {want}
    assert overlay.get("web.web_password").reveal() == new
    assert new not in "\n".join(gate.lines) and PASSWORD not in "\n".join(gate.lines)
    with pytest.raises(HealthGateFailed, match="-> 401"):  # the store alone still holds the old value
        gate.run(timeout=3)
