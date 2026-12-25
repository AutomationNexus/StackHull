"""Observe push ingest routes: check order, fail-closed auth before any body byte, caps, sinks, hosts, no token leak."""

from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace

import pytest
from _api_helpers import BRIDGE
from _wire_helpers import entry, push_request, sample, stream, time_series, write_request
from starlette.requests import Request

from stackhull.api.bridge import bridge_path_allowed
from stackhull.api.deps import PUBLIC_ROUTES
from stackhull.api.errors import ApiError
from stackhull.api.hosts import INGEST_PATHS
from stackhull.api.routers import observe_ingest
from stackhull.observe import quota, registry, sinks, state, tokens, wire

METRICS = "/api/observe/ingest/metrics"
LOGS = "/api/observe/ingest/logs"
AGENT = {"id": "pve-a", "name": "Proxmox A", "kind": "node", "site": "home"}
RW_HEADERS = {"Content-Type": "application/x-protobuf", "Content-Encoding": "snappy",
              "X-Prometheus-Remote-Write-Version": "0.1.0"}  # fmt: skip
FORGED = [("__name__", "up"), ("agent", "evil"), ("site", "elsewhere"), ("job", "node")]


def _rw_body(labels=FORGED):
    return wire.snappy_encode(write_request([time_series(labels, sample(1.0, 1000) + sample(2.0, 2000))]))


def _loki_body():
    doc = {"streams": [{"stream": {"job": "x", "agent": "evil", "site": "elsewhere"}, "values": [["1", "hello"]]}]}
    return json.dumps(doc).encode()


@pytest.fixture
def hub(papi, monkeypatch):
    return make_hub(papi, monkeypatch)


def make_hub(papi, monkeypatch):
    """A hub with one agent and a live token, its stores faked; ``push`` posts to an ingest route."""
    rt = papi.rt
    rt.store.update("federation", {"role": "hub"}, actor="operator")
    registry.add(rt.store, AGENT, actor="operator")
    minted = tokens.mint(rt.db, "pve-a")
    sent = {"metrics": [], "logs": []}
    monkeypatch.setattr(sinks, "missing", lambda _rt: [])
    # receipts and errors written at once, and no state left over from another test
    monkeypatch.setattr(observe_ingest, "FLUSH_EVERY_S", 0.0)
    monkeypatch.setattr(observe_ingest, "ERROR_EVERY_S", 0.0)
    monkeypatch.setattr(observe_ingest, "_quota", quota.Buckets())
    tokens.forget_cached()
    for name, fresh in (("_busy", {}), ("_held", {}), ("_receipts", {}), ("_error_at", {}), ("_named", {}),
                        ("_flushed_at", 0.0)):
        monkeypatch.setattr(observe_ingest, name, fresh)
    monkeypatch.setattr(sinks, "forward_metrics", lambda _rt, body: sent["metrics"].append(body))
    monkeypatch.setattr(sinks, "forward_logs", lambda _rt, payload: sent["logs"].append(payload))
    client = papi.client(token=False)

    def push(path=METRICS, body=None, token=minted.token, headers=None, **kw):
        hdrs = dict(RW_HEADERS if path == METRICS else {"Content-Type": "application/json"})
        if token is not None:
            hdrs["Authorization"] = f"Bearer {token}"
        hdrs.update(headers or {})
        if body is None:
            body = _rw_body() if path == METRICS else _loki_body()
        return client.post(path, content=body, headers=hdrs, **kw)

    return SimpleNamespace(api=papi, rt=rt, token=minted.token, token_id=minted.id, sent=sent, push=push,
                           client=client)  # fmt: skip


class Untouched:
    """A request body that records whether the app ever pulled a chunk of it."""

    def __init__(self, chunks=(b"x" * 16,)):
        self.chunks, self.pulled = list(chunks), 0

    def __iter__(self):
        for chunk in self.chunks:
            self.pulled += 1
            yield chunk


def _is_401(r):
    return r.status_code == 401 and r.headers.get("www-authenticate") == "Bearer" and r.json()["code"] == "unauthorized"


# ------------------------------------------------------------------------------------------- order and auth


def test_not_a_hub_is_the_same_401_as_a_wrong_token(hub):
    wrong = hub.push(token="hull_" + "x" * 40)
    for role in ("off", "spoke"):
        hub.rt.store.update("federation", {"role": role}, actor="operator")
        for path in (METRICS, LOGS):
            body = Untouched()
            r = hub.push(path, body=body)
            assert _is_401(r) and body.pulled == 0 and r.json() == wrong.json()


def test_no_live_token_at_all_is_401(hub):
    tokens.revoke_agent(hub.rt.db, "pve-a")
    for path in (METRICS, LOGS):
        assert _is_401(hub.push(path))
    assert hub.sent == {"metrics": [], "logs": []}


@pytest.mark.parametrize("header", [None, "", "Bearer", "Bearer ", "Basic abc", "Bearer a b", "bearer\tx",
                                    "Bearer hullpush_wrong", "Bearer " + "a" * 300])  # fmt: skip
def test_missing_malformed_or_wrong_token_is_401(hub, header):
    body = Untouched()
    headers = {**RW_HEADERS, **({"Authorization": header} if header is not None else {})}
    r = hub.client.post(METRICS, content=body, headers=headers)
    assert _is_401(r) and body.pulled == 0
    assert hub.sent["metrics"] == []


def test_revoked_token_is_401_at_once(hub):
    other = tokens.mint(hub.rt.db, "pve-a")  # one token stays live, so the refusal is about this token
    assert hub.push().status_code == 204
    tokens.revoke(hub.rt.db, hub.token_id)
    assert _is_401(hub.push())
    assert hub.push(token=other.token).status_code == 204


def test_token_of_a_retired_agent_is_401(hub):
    hub.rt.store.update("observe", {"agents": []}, actor="operator")  # a live row left behind (no revoke)
    assert tokens.has_live(hub.rt.db)
    assert _is_401(hub.push())


def test_auth_happens_before_the_body_is_read(hub):
    for path in (METRICS, LOGS):
        body = Untouched([b"a" * 1024] * 8)
        r = hub.push(path, body=body, token="hullpush_not-a-token")
        assert _is_401(r) and body.pulled == 0
        body = Untouched([b"a" * 1024] * 8)  # over the length cap as declared: refused without a read either
        r = hub.push(path, body=body, token="hullpush_not-a-token",
                     headers={"Content-Length": str(observe_ingest.MAX_BODY + 1)})  # fmt: skip
        assert _is_401(r) and body.pulled == 0


def test_a_session_cookie_is_ignored_and_no_csrf_is_needed(hub):
    hub.client.cookies.set("hull_admin", "forged")
    assert hub.push().status_code == 204
    assert _is_401(hub.push(token=None))  # a cookie never stands in for the bearer token


# ------------------------------------------------------------------------------------------------ headers


def test_store_not_installed_is_503_after_auth(hub, monkeypatch):
    monkeypatch.setattr(sinks, "missing", lambda _rt: ["prometheus"])
    body = Untouched()
    r = hub.push(METRICS, body=body)
    assert r.status_code == 503 and body.pulled == 0
    assert hub.push(LOGS).status_code == 204  # Loki is there
    assert _is_401(hub.push(METRICS, token="hullpush_wrong"))  # nothing about the hub before auth


@pytest.mark.parametrize("path, headers", [
    (METRICS, {"Content-Type": "application/json"}),
    (METRICS, {"Content-Type": "application/x-protobuf;proto=io.prometheus.write.v2.Request"}),
    (METRICS, {"X-Prometheus-Remote-Write-Version": "2.0.0"}),
    (METRICS, {"X-Prometheus-Remote-Write-Version": ""}),
    (METRICS, {"Content-Encoding": "gzip"}),
    (LOGS, {"Content-Type": "text/plain"}),
    (LOGS, {"Content-Encoding": "gzip"}),
    (LOGS, {"Content-Encoding": "snappy"}),  # JSON is never snappy
    (LOGS, {"Content-Type": "application/x-protobuf", "Content-Encoding": "gzip"}),
])  # fmt: skip
def test_unsupported_type_encoding_or_version_is_415(hub, path, headers):
    body = Untouched()
    r = hub.push(path, body=body, headers=headers)
    assert r.status_code == 415 and r.json()["code"] == "unsupported_media" and body.pulled == 0


@pytest.mark.parametrize("encoding", [None, "snappy", "identity"])
def test_loki_protobuf_push_is_accepted_with_or_without_snappy_encoding(hub, encoding):
    # Alloy's loki.write sends Content-Encoding: snappy with its snappy-compressed protobuf body
    body = wire.snappy_encode(push_request([stream('{job="x", agent="evil"}', [entry(1, 0, "hello")])]))
    headers = {"Content-Type": "application/x-protobuf"}
    if encoding is not None:
        headers["Content-Encoding"] = encoding
    r = hub.push(LOGS, body=body, headers=headers)
    assert r.status_code == 204
    (payload,) = hub.sent["logs"]
    (got,) = payload["streams"]
    assert got["stream"]["agent"] == "pve-a" and got["stream"]["site"] == "home"
    assert [v[1] for v in got["values"]] == ["hello"]


def test_remote_write_1_proto_parameter_is_accepted(hub):
    r = hub.push(headers={"Content-Type": "application/x-protobuf; proto=prometheus.WriteRequest"})
    assert r.status_code == 204


def test_declared_length_over_the_cap_is_413_without_a_read(hub):
    body = Untouched()
    r = hub.push(body=body, headers={"Content-Length": str(observe_ingest.MAX_BODY + 1)})
    assert r.status_code == 413 and r.json()["code"] == "too_large" and body.pulled == 0


def test_streamed_body_over_the_cap_is_413(hub, monkeypatch):
    monkeypatch.setattr(observe_ingest, "MAX_BODY", 1024)
    r = hub.push(body=Untouched([b"a" * 512] * 10))  # chunked: no Content-Length to refuse up front
    assert r.status_code == 413 and r.json()["code"] == "too_large"
    assert hub.sent["metrics"] == []
    assert hub.push(body=Untouched([b"a" * 512] * 2)).status_code == 400  # at the cap: read, then malformed


def test_the_body_reader_stops_at_the_first_chunk_past_the_cap(monkeypatch):
    monkeypatch.setattr(observe_ingest, "MAX_BODY", 1024)
    pulled = []

    async def receive():
        pulled.append(1)
        return {"type": "http.request", "body": b"a" * 512, "more_body": True}  # an endless stream

    request = Request({"type": "http", "method": "POST", "path": METRICS, "headers": []}, receive)
    with pytest.raises(ApiError) as info:
        asyncio.run(observe_ingest._read_body(request))
    assert info.value.code == "too_large" and len(pulled) == 3


def test_semaphore_full_is_429_with_retry_after(hub):
    slots = observe_ingest._slots
    taken = [slots.acquire(blocking=False) for _ in range(observe_ingest.CONCURRENCY)]
    try:
        assert all(taken)
        body = Untouched()
        r = hub.push(body=body)  # the slot is taken after the (authenticated, capped) body is read
        assert r.status_code == 429 and r.headers["retry-after"] == "5" and body.pulled == 1
        assert hub.sent["metrics"] == []
    finally:
        for _ in taken:
            slots.release()
    assert hub.push().status_code == 204  # the slots are free again


# --------------------------------------------------------------------------------------------- body, sink


@pytest.mark.parametrize("path, body", [(METRICS, b"\xff\xff\xff\xff\xff\xff"), (METRICS, b"not snappy"),
                                        (LOGS, b"{not json"), (LOGS, b"[]")])  # fmt: skip
def test_malformed_body_is_400_without_echo(hub, path, body):
    r = hub.push(path, body=body)
    assert r.status_code == 400 and r.json()["code"] == "malformed"
    assert "snappy" not in r.text and "json" not in r.text.lower()
    assert state.get(hub.rt.db, "pve-a").last_error


def test_store_missing_or_failing(hub, monkeypatch, caplog):
    def gone(_rt, _body):
        raise sinks.SinkMissing("prometheus has no bridge address")

    def broken(_rt, _body):
        raise sinks.SinkFailed("prometheus unreachable (ConnectionRefusedError)")

    def refused(_rt, _body):
        raise sinks.SinkRefused("prometheus refused the data (400)")

    def busy(_rt, _body):
        raise sinks.SinkBusy("prometheus answered 429")

    monkeypatch.setattr(sinks, "forward_metrics", gone)
    assert hub.push().status_code == 503
    monkeypatch.setattr(sinks, "forward_metrics", broken)
    r = hub.push()
    assert r.status_code == 502 and r.json()["code"] == "bad_gateway" and "unreachable" not in r.text
    assert state.get(hub.rt.db, "pve-a").last_error == "prometheus unreachable (ConnectionRefusedError)"
    assert state.get(hub.rt.db, "pve-a").last_push_at is None
    monkeypatch.setattr(sinks, "forward_metrics", refused)
    assert hub.push().status_code == 400

    def stale_login(_rt, _body):
        raise sinks.SinkLogin("prometheus refused this hub's login (401)")

    monkeypatch.setattr(sinks, "forward_metrics", stale_login)
    r = hub.push()
    assert r.status_code == 503 and r.headers.get("retry-after") == "5" and r.json()["code"] == "unavailable"
    assert "login" not in r.text  # a fixed message: nothing about the hub's own login reaches the agent
    # the operator still sees it: one rate-limited warning with the status only
    assert any("metrics push" in m and "(401)" in m for m in caplog.messages), caplog.messages
    monkeypatch.setattr(sinks, "forward_metrics", busy)
    r = hub.push()
    assert r.status_code == 429 and r.headers["retry-after"] == "5"


def _labels(snappy_body):
    raw = wire.snappy_decode(snappy_body)
    out = []
    for series in wire.iter_fields(raw):
        for part in wire.iter_fields(raw, series.value_start, series.end):
            if part.number == 1:
                kv = {p.number: raw[p.value_start:p.end].decode()
                      for p in wire.iter_fields(raw, part.value_start, part.end)}  # fmt: skip
                out.append((kv[1], kv[2]))
    return out


def test_success_stamps_the_hub_identity_and_records_a_receipt(hub):
    r = hub.push()
    assert r.status_code == 204 and r.content == b""
    assert _labels(hub.sent["metrics"][0]) == [("__name__", "up"), ("agent", "pve-a"), ("job", "node"),
                                               ("site", "home")]  # fmt: skip
    st = state.get(hub.rt.db, "pve-a")
    assert st.last_push_at and st.first_push_at and st.last_samples == 2 and st.last_error is None
    assert st.last_bytes == len(_rw_body())
    r = hub.push(LOGS)
    assert r.status_code == 204
    (stream,) = hub.sent["logs"][0]["streams"]
    assert stream["stream"] == {"agent": "pve-a", "job": "x", "site": "home"}
    assert state.get(hub.rt.db, "pve-a").last_samples == 1


def test_identity_comes_from_the_token_record_only(hub):
    registry.add(hub.rt.store, {**AGENT, "id": "pve-b", "site": "away"}, actor="operator")
    other = tokens.mint(hub.rt.db, "pve-b")
    assert hub.push(token=other.token, headers={"X-Agent": "pve-a"}).status_code == 204
    assert ("agent", "pve-b") in _labels(hub.sent["metrics"][0]) and ("site", "away") in _labels(hub.sent["metrics"][0])
    assert state.get(hub.rt.db, "pve-a") is None


RECEIPTS = ("hull_observe_agent_last_push_timestamp_seconds", "hull_observe_agent_expected")


def _names(snappy_body):
    return [v for k, v in _labels(snappy_body) if k == "__name__"]


def _receipt_body(*extra):
    """Both receipt series (``extra`` labels added, e.g. the job) and a site daemon family."""
    series = [time_series(sorted([("__name__", n), ("observe_agent", "pve-b"), ("observe_site", "home"), *extra]),
                          sample(1.0, 1000)) for n in RECEIPTS]  # fmt: skip
    series.append(time_series([("__name__", "hull_build_info"), ("version", "2.0.0")], sample(1.0, 1000)))
    return wire.snappy_encode(write_request(series))


def test_a_pushed_series_of_the_hubs_own_receipt_families_is_dropped(hub):
    assert hub.push(body=_receipt_body()).status_code == 204
    assert _names(hub.sent["metrics"][0]) == ["hull_build_info"]  # a site's daemon families stay allowed
    assert state.get(hub.rt.db, "pve-a").last_samples == 1  # the dropped series are not counted
    # a site agent of another site is not the hub's own agent either
    hub.rt.store.update("site", {"id": "hub-site"}, actor="operator")
    registry.add(hub.rt.store, {"id": "spoke", "name": "Spoke", "kind": "site", "site": "spoke"}, actor="operator")
    other = tokens.mint(hub.rt.db, "spoke")
    assert hub.push(token=other.token, body=_receipt_body()).status_code == 204
    assert _names(hub.sent["metrics"][1]) == ["hull_build_info"]


def test_the_hubs_own_site_agent_keeps_its_receipt_series(hub):
    hub.rt.store.update("site", {"id": "hub-site"}, actor="operator")
    registry.add(hub.rt.store, {"id": "hub-site", "name": "Hub", "kind": "site", "site": "hub-site"},
                 actor="operator")  # fmt: skip
    own = tokens.mint(hub.rt.db, "hub-site")
    assert hub.push(token=own.token, body=_receipt_body(("job", "prometheus.scrape.daemon"))).status_code == 204
    assert _names(hub.sent["metrics"][0]) == [*RECEIPTS, "hull_build_info"]


def test_the_hubs_own_agent_drops_receipt_series_from_any_scrape_but_its_daemon(hub):
    """An exporter the hub's own agent scrapes for the operator cannot fake or hide another agent's receipts."""
    hub.rt.store.update("site", {"id": "hub-site"}, actor="operator")
    registry.add(hub.rt.store, {"id": "hub-site", "name": "Hub", "kind": "site", "site": "hub-site"},
                 actor="operator")  # fmt: skip
    own = tokens.mint(hub.rt.db, "hub-site")
    bodies = (_receipt_body(("job", "prometheus.scrape.scrape_lan"), ("hull_target", "lan")),  # an operator scrape
              _receipt_body(("job", "prometheus.scrape.daemon"), ("hull_target", "lan")),  # even under the job
              _receipt_body(("job", "prometheus.scrape.scrape_lan")),  # another job, no target label
              _receipt_body())  # no job at all
    for i, body in enumerate(bodies):
        assert hub.push(token=own.token, body=body).status_code == 204
        assert _names(hub.sent["metrics"][i]) == ["hull_build_info"]


def _migrated(hub, **extra):
    """The agent as the 1.x upgrade leaves it: not expected until its first push."""
    registry.update(hub.rt.store, "pve-a", {"expected": False, "auto_expect": True, **extra}, actor="system")


def test_the_first_push_of_a_migrated_agent_turns_its_alerting_on(hub):
    _migrated(hub)
    registry.update(hub.rt.store, "pve-a", {"name": "Renamed", "expected": False}, actor="operator")  # unchanged
    assert registry.get(hub.rt.store.get("observe"), "pve-a").auto_expect is True
    assert hub.push().status_code == 204
    agent = registry.get(hub.rt.store.get("observe"), "pve-a")
    assert (agent.expected, agent.auto_expect) == (True, False)
    # the operator turns it off again: a later push never overrides that
    registry.update(hub.rt.store, "pve-a", {"expected": False}, actor="operator")
    assert hub.push().status_code == 204
    assert registry.get(hub.rt.store.get("observe"), "pve-a").expected is False


def test_an_operator_choice_before_the_first_push_wins(hub):
    _migrated(hub)
    registry.update(hub.rt.store, "pve-a", {"expected": True}, actor="operator")
    registry.update(hub.rt.store, "pve-a", {"expected": False}, actor="operator")
    agent = registry.get(hub.rt.store.get("observe"), "pve-a")
    assert (agent.expected, agent.auto_expect) == (False, False)
    assert hub.push().status_code == 204
    assert registry.get(hub.rt.store.get("observe"), "pve-a").expected is False


def test_an_agent_added_by_hand_is_never_switched_by_a_push(hub):
    registry.add(hub.rt.store, {**AGENT, "id": "quiet", "expected": False}, actor="operator")
    assert registry.get(hub.rt.store.get("observe"), "quiet").auto_expect is None
    assert registry.expect_pushed(hub.rt.store, ["quiet", "pve-a"]) == []


def test_a_first_push_switch_another_writer_already_made_writes_nothing(hub, monkeypatch):
    from stackhull.core import activity

    before = len(activity.list_recent(hub.rt.db, 500, action="settings.update"))
    waiting = [SimpleNamespace(id="pve-a", auto_expect=True)]  # the first look still sees it waiting
    monkeypatch.setattr(registry, "agents", lambda _settings: waiting)
    assert registry.expect_pushed(hub.rt.store, ["pve-a"]) == []  # under the write lock it no longer waits
    assert len(activity.list_recent(hub.rt.db, 500, action="settings.update")) == before


# ------------------------------------------------------------------------------------------------- hosts


def test_ingest_host_answers_only_the_ingest_paths(hub):
    hub.rt.store.update("observe", {"ingest_hosts": ["ingest.example.net"]}, actor="operator")
    c = hub.api.client(base=BRIDGE, token=False)
    auth = {**RW_HEADERS, "Authorization": f"Bearer {hub.token}", "Host": "ingest.example.net"}
    assert c.post(METRICS, content=_rw_body(), headers=auth).status_code == 204
    for method, path in (("GET", "/api/health"), ("GET", "/api/system/info"), ("POST", "/api/auth/login"),
                         ("GET", "/"), ("GET", "/api/observe/ingest/metrics/../../health"),
                         ("GET", METRICS)):  # fmt: skip
        r = c.request(method, path, headers={"Host": "ingest.example.net"})
        assert r.status_code in (404, 405), (method, path, r.status_code)
        assert r.status_code == 404 or path == METRICS
    # the panel host still answers the ingest paths and everything else
    assert c.post(METRICS, content=_rw_body(), headers={**auth, "Host": "stackhull.example.com"}).status_code == 204
    assert c.get("/api/health", headers={"Host": "stackhull.example.com"}).status_code == 200
    # an unknown host is still refused, and dropping the setting closes the ingest host again
    assert c.post(METRICS, content=_rw_body(), headers={**auth, "Host": "other.example.net"}).status_code == 400
    hub.rt.store.update("observe", {"ingest_hosts": []}, actor="operator")
    assert c.post(METRICS, content=_rw_body(), headers=auth).status_code == 400


def test_bridge_peers_may_post_to_the_ingest_paths_only():
    for path in INGEST_PATHS:
        assert bridge_path_allowed("POST", path)
        assert not bridge_path_allowed("GET", path)
        assert not bridge_path_allowed("POST", path + "/../../auth/login")
    for path in ("/api/auth/login", "/api/health", "/api/observe/agents", "/api/observe/ingest/other"):
        assert not bridge_path_allowed("POST", path)


def test_public_routes_gained_exactly_the_two_ingest_routes():
    before = {
        ("GET", "/api/health"), ("GET", "/api/health/ready"), ("GET", "/api/auth/setup"),
        ("POST", "/api/auth/setup"), ("POST", "/api/auth/login"), ("POST", "/api/auth/login/totp"),
        ("GET", "/api/auth/verify"), ("GET", "/.well-known/acme-challenge/{token}"),
    }  # fmt: skip
    assert set(PUBLIC_ROUTES) - before == {("POST", METRICS), ("POST", LOGS)}
    assert before <= set(PUBLIC_ROUTES)


# ------------------------------------------------------------------------------------------------ no leak


def test_the_token_never_leaks(hub, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    answers = [hub.push(), hub.push(LOGS), hub.push(body=b"junk"), hub.push(token=hub.token + "x"),
               hub.push(token=hub.token[:-1])]  # fmt: skip

    def broken(_rt, _body):
        raise sinks.SinkFailed("prometheus answered 500")

    monkeypatch.setattr(sinks, "forward_metrics", broken)
    answers.append(hub.push())
    tokens.revoke(hub.rt.db, hub.token_id)
    answers.append(hub.push())
    assert [a.status_code for a in answers] == [204, 204, 400, 401, 401, 502, 401]
    secret = hub.token
    for a in answers:
        assert secret not in a.text and all(secret not in v for v in a.headers.values())
    assert secret not in caplog.text
    conn = hub.rt.db.connection()
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    assert {"jobs", "activity", "observe_agent_state"} <= set(tables)
    for table in tables:
        for row in conn.execute(f'SELECT * FROM "{table}"'):  # nosec B608 - names from sqlite_master
            assert all(secret not in str(v) for v in tuple(row)), table


# ------------------------------------------------------------------------------------------------- sinks


def test_sinks_map_store_answers(monkeypatch, papi):
    rt = papi.rt
    monkeypatch.setattr(sinks, "missing", lambda _rt: [])
    monkeypatch.setattr(sinks, "_base", lambda _rt, app: "http://10.0.0.9:9090")
    calls = []

    def answer(status):
        def send(url, headers, body, timeout):
            calls.append((url, headers, body))
            if isinstance(status, Exception):
                raise status
            return status
        return send

    monkeypatch.setattr(sinks, "_send", answer(204))
    sinks.forward_metrics(rt, b"snappy")
    assert calls[-1] == ("http://10.0.0.9:9090/api/v1/write", sinks.METRICS_HEADERS, b"snappy")
    sinks.forward_logs(rt, {"streams": []})
    assert calls[-1][0].endswith("/loki/api/v1/push") and json.loads(calls[-1][2]) == {"streams": []}
    for status, error in ((400, sinks.SinkRefused), (413, sinks.SinkRefused), (422, sinks.SinkRefused),
                          (429, sinks.SinkBusy), (500, sinks.SinkFailed), (503, sinks.SinkFailed),
                          (ConnectionRefusedError("10.0.0.9 refused"), sinks.SinkFailed)):  # fmt: skip
        monkeypatch.setattr(sinks, "_send", answer(status))
        with pytest.raises(error) as info:
            sinks.forward_metrics(rt, b"x")
        assert "10.0.0.9" not in str(info.value)
    # a store that is not the receiver this hub expects is a retryable failure, never a refusal of the data
    for status in (404, 405, 302):
        monkeypatch.setattr(sinks, "_send", answer(status))
        with pytest.raises(sinks.SinkFailed) as info:
            sinks.forward_metrics(rt, b"x")
        assert type(info.value) is sinks.SinkFailed, status
    # the store refused this hub's own login (a rotation's window): retryable, the status alone in the message
    monkeypatch.setattr(sinks.loki_login, "password", lambda store: "sekret-login-value")
    for status in (401, 403):
        monkeypatch.setattr(sinks, "_send", answer(status))
        for forward, arg in ((sinks.forward_metrics, b"x"), (sinks.forward_logs, {"streams": []})):
            with pytest.raises(sinks.SinkLogin) as info:
                forward(rt, arg)
            assert str(status) in str(info.value) and "sekret" not in str(info.value)
    monkeypatch.setattr(sinks, "missing", lambda _rt: ["loki"])
    with pytest.raises(sinks.SinkMissing):
        sinks.forward_logs(rt, {"streams": []})


def test_sinks_missing_reads_installed_apps(papi):
    assert sinks.missing(papi.rt) == ["prometheus", "loki"]


@pytest.mark.parametrize(("trusted", "named"), [(True, "192.0.2.77"), (False, "172.30.0.5")])
def test_a_refused_push_names_the_sender_behind_a_trusted_proxy_only(hub, monkeypatch, caplog, trusted, named):
    from stackhull.api import auth as web
    from stackhull.core import logsetup

    monkeypatch.setattr(web, "trusted_proxy_peers", lambda: frozenset({"172.30.0.5"} if trusted else ()))
    monkeypatch.setattr(web, "_refresh_peers", lambda: None)
    logsetup.reset_limits()
    client = hub.api.client(base=BRIDGE, peer=("172.30.0.5", 40000), token=False)
    r = client.post(METRICS, content=b"x", headers={"X-Forwarded-For": "198.51.100.1, 192.0.2.77"})
    assert r.status_code == 401
    lines = [m for m in caplog.messages if "refused observe push" in m]
    assert len(lines) == 1 and lines[0].endswith(f"from {named}")


@pytest.mark.parametrize("token", [None, "not-a-token"])
def test_a_refusal_looks_the_sender_up_off_the_event_loop(hub, monkeypatch, token):
    """The lookup can ask Docker for the proxy's addresses: a slow daemon must not hold the panel."""
    seen = []

    def client_ip(_request):
        try:
            asyncio.get_running_loop()
            seen.append("loop")
        except RuntimeError:
            seen.append("thread")
        return "192.0.2.1"

    monkeypatch.setattr(observe_ingest, "client_ip", client_ip)
    assert hub.push(token=token).status_code == 401
    assert set(seen) == {"thread"}


def test_many_senders_share_one_log_line_and_push_no_other_key_out(hub, monkeypatch, caplog):
    from stackhull.core import logsetup

    logsetup.reset_limits()
    logsetup.warn_limited(observe_ingest.log, "another-key", "another warning")
    monkeypatch.setattr(observe_ingest, "client_ip", lambda request: request)
    for i in range(logsetup.MAX_KEYS + 50):
        observe_ingest._refuse(f"2001:db8::{i:x}", "bad token")
    lines = [m for m in caplog.messages if "refused observe push" in m]
    assert len(lines) == observe_ingest.MAX_NAMED + 1
    assert lines[-1] == f"refused observe push: bad token from more than {observe_ingest.MAX_NAMED} addresses"
    assert "another-key" in logsetup._seen
    # another reason has its own places, and a new window names senders again
    observe_ingest._refuse("198.51.100.9", "not a hub")
    assert caplog.messages[-1] == "refused observe push: not a hub from 198.51.100.9"
    monkeypatch.setattr(observe_ingest, "REFUSAL_WINDOW_S", 0.0)
    observe_ingest._refuse("198.51.100.9", "bad token")
    assert caplog.messages[-1] == "refused observe push: bad token from 198.51.100.9"
