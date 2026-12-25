"""Observe push ingest hardening: CPU and memory caps of the codec, reserved labels, Go escapes, the route's
fairness and timing rules, receipts, sink answers, the hub-only receiver and the edge block on its write path."""

from __future__ import annotations

import json
import logging
import math
import time
from pathlib import Path
from types import SimpleNamespace

import anyio
import pytest
import yaml
from _api_helpers import BRIDGE
from _render_helpers import settings as make_settings
from _wire_helpers import ld, pair, push_request, sample, stream, time_series, varint, write_request
from starlette.requests import ClientDisconnect
from test_observe_ingest import AGENT, LOGS, METRICS, Untouched, _is_401, _loki_body, _rw_body, make_hub

from stackhull.api.errors import ApiError
from stackhull.api.routers import observe_ingest
from stackhull.apps.registry import Registry
from stackhull.observe import registry, sinks, state, tokens, wire
from stackhull.observe.limits import DEFAULT_LIMITS, MIB, Limits, TooLarge, TooSlow, WireError
from stackhull.render.traefik import AppEdge, render_edge

HUB = {"agent": "hub-a", "site": "s1"}
NO_DEADLINE = math.inf  # a capacity test opts out of the wall-clock backstop (its own test is separate)
GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "expected"


@pytest.fixture
def hub(papi, monkeypatch):
    return make_hub(papi, monkeypatch)


# ------------------------------------------------------------------------------------------ CPU and memory


def test_sixteen_mib_of_empty_unknown_fields_hits_the_field_budget():
    raw = b"\x28\x00" * (8 * MIB)  # field 5, varint 0: unknown, dropped, but each one still costs a parse step
    with pytest.raises(TooLarge, match="too many fields"):
        wire.rewrite_write_request(raw, **HUB, limits=Limits(max_decode_s=NO_DEADLINE))
    with pytest.raises(TooLarge, match="too many fields"):
        wire.rewrite_write_request(b"\x28\x00" * 11, **HUB, limits=Limits(max_fields=10))
    assert wire.rewrite_write_request(b"\x28\x00" * 10, **HUB, limits=Limits(max_fields=10)) == b""


def test_one_series_of_millions_of_empty_samples_is_too_large():
    raw = write_request([time_series([("__name__", "up")], b"\x12\x00" * 8_000_000)])
    with pytest.raises(TooLarge, match="too many samples"):
        wire.rewrite_write_request(raw, **HUB, limits=Limits(max_decode_s=NO_DEADLINE))


def test_histograms_count_as_samples_and_the_count_comes_back_from_the_same_pass():
    ts = time_series([("__name__", "up")], sample(1.0, 1) + sample(2.0, 2) + ld(4, b"") + ld(3, b""))
    out, count = wire.rewrite_write_request_counted(write_request([ts, ts]), **HUB)
    assert count == 6 and out == wire.rewrite_write_request(write_request([ts, ts]), **HUB)
    with pytest.raises(TooLarge):
        wire.rewrite_write_request(write_request([ts]), **HUB, limits=Limits(max_samples_per_series=2))


def test_many_two_byte_copies_hit_the_snappy_op_budget():
    copies = 2 * MIB - 3  # a 4 MiB block of 4-byte copies: within the size and ratio caps, but 2M operations
    block = varint(1 + 4 * copies) + b"\x00a" + b"\x01\x01" * copies
    assert len(block) <= DEFAULT_LIMITS.max_compressed_bytes
    with pytest.raises(TooLarge, match="too many literals and copies"):
        wire.snappy_decode(block, max_s=NO_DEADLINE)
    with pytest.raises(TooLarge):
        wire.rewrite_remote_write(block, **HUB, limits=Limits(max_decode_s=NO_DEADLINE))
    small = varint(1 + 4 * 10) + b"\x00a" + b"\x01\x01" * 10
    assert wire.snappy_decode(small, max_ops=11) == b"a" * 41
    with pytest.raises(TooLarge):
        wire.snappy_decode(small, max_ops=10)


def test_the_decompression_ratio_is_capped_beyond_the_floor():
    with pytest.raises(TooLarge, match="ratio"):
        wire.snappy_decode(varint(10 * MIB) + b"\x00a")  # refused before any output exists
    # under the floor a tiny block may still expand (and here is merely short)
    with pytest.raises(WireError) as info:
        wire.snappy_decode(varint(60_000) + b"\x00a")
    assert not isinstance(info.value, TooLarge)


def test_line_cap_matches_lokis_default():
    assert DEFAULT_LIMITS.max_line_bytes == 256 * 1024


# ---------------------------------------------------------------------------------------------- labels


def test_reserved_label_names_are_refused_except_a_metric_name():
    ok = write_request([time_series([("__name__", "up"), ("job", "j")], sample(1.0, 1))])
    assert wire.rewrite_write_request(ok, **HUB)
    for name in ("__meta_x", "__address__", "__"):
        with pytest.raises(WireError, match="reserved"):
            wire.rewrite_write_request(write_request([time_series([("__name__", "up"), (name, "v")])]), **HUB)
    js = {"streams": [{"stream": {"__name__": "x"}, "values": [["1", "a"]]}]}
    with pytest.raises(WireError, match="reserved"):
        wire.rewrite_loki_push(json.dumps(js).encode(), "application/json", **HUB)
    js = {"streams": [{"stream": {"job": "x"}, "values": [["1", "a", {"__k": "v"}]]}]}
    with pytest.raises(WireError, match="reserved"):
        wire.rewrite_loki_push(json.dumps(js).encode(), "application/json", **HUB)
    with pytest.raises(WireError, match="reserved"):
        wire.parse_selector('{__name__="x"}')
    entry = ld(1, b"") + ld(2, b"line") + ld(3, pair("__k", "v"))
    body = wire.snappy_encode(push_request([stream('{job="x"}', [entry])]))
    with pytest.raises(WireError, match="reserved"):
        wire.rewrite_loki_push(body, "application/x-protobuf", **HUB)


@pytest.mark.parametrize("quoted, value", [
    (r"\a\b\f\v\n\r\t", "\a\b\f\v\n\r\t"), (r"\x41\101", "AA"), (r"\xc3\xa9", "\u00e9"), (r"\u00e9", "\u00e9"),
    (r"\U0001F600", "\U0001f600"), (r"\"\\\'", "\"\\'"), (r"\x00", "\x00"), ("plain", "plain"),
])  # fmt: skip
def test_selector_accepts_go_quote_escapes(quoted, value):
    assert wire.parse_selector('{a="' + quoted + '"}') == {"a": value}


@pytest.mark.parametrize("quoted", [r"\xff", r"\xc3", r"\ud800", r"\U00110000", r"\q", r"\x4", r"\u12", r"\400"])
def test_selector_refuses_bad_escapes(quoted):
    with pytest.raises(WireError):
        wire.parse_selector('{a="' + quoted + '"}')


# ------------------------------------------------------------------------------------------- Loki JSON


def test_json_with_more_containers_than_the_caps_allow_is_refused_before_parsing():
    small = Limits(max_streams=2, max_lines=3)  # at most 2 + 6 + 6 = 14 objects and arrays
    body = b'{"streams": [' + b",".join([b"[]"] * 20) + b"]}"
    with pytest.raises(TooLarge, match="objects and arrays"):
        wire.rewrite_loki_push(body, "application/json", **HUB, limits=small)
    # brackets inside a line (a JSON log line) do not count
    line = "{[" * 500
    js = {"streams": [{"stream": {"job": "x"}, "values": [["1", line], ["2", line, {"k": "v"}]]}]}
    out = wire.rewrite_loki_push(json.dumps(js).encode(), "application/json", **HUB, limits=small)
    assert out["streams"][0]["values"][0][1] == line


def test_json_with_a_string_that_never_ends_is_malformed():
    for body in (b'"' + b'\\"' * 100_000, b'{"streams": ["abc', b'{"a": "\\'):
        with pytest.raises(WireError) as info:
            wire.rewrite_loki_push(body, "application/json", **HUB)
        assert not isinstance(info.value, TooLarge)


# ------------------------------------------------------------------------------------------------ route


def test_content_length_must_be_a_short_ascii_number():
    def req(value):
        return SimpleNamespace(headers={"content-length": value})

    observe_ingest._check_length(req(" 12 "))
    for bad in ("\u0661\u0662", "1" * 13, "-1", "1e3", ""):
        with pytest.raises(ApiError) as info:
            observe_ingest._check_length(req(bad))
        assert info.value.code == "malformed", bad


def test_a_malformed_header_is_refused_on_the_loop_before_any_lookup(hub, monkeypatch):
    def boom(*_a):
        raise AssertionError("looked up")

    monkeypatch.setattr(observe_ingest, "_authenticate", boom)
    for header in ("Basic abc", "Bearer", "Bearer a b", None):
        hdrs = {"Authorization": header} if header else {}
        r = hub.client.post(METRICS, content=b"x", headers={**hdrs, "Content-Type": "application/x-protobuf"})
        assert _is_401(r), header


def test_a_bounded_number_of_pushes_per_agent_and_route(hub):
    observe_ingest._busy[("pve-a", "metrics")] = 1
    assert hub.push().status_code == 204  # a second metrics push (another remote-write shard) is let in
    assert observe_ingest._busy == {("pve-a", "metrics"): 1}
    observe_ingest._busy[("pve-a", "metrics")] = observe_ingest.PER_AGENT["metrics"]
    body = Untouched()
    r = hub.push(body=body)
    assert r.status_code == 429 and r.headers["retry-after"] == "5" and body.pulled == 0
    assert hub.push(LOGS).status_code == 204  # the agent's logs are not held by its metrics
    observe_ingest._busy[("pve-a", "logs")] = 1
    assert hub.push(LOGS).status_code == 429  # one logs push at a time
    registry.add(hub.rt.store, {**AGENT, "id": "pve-b"}, actor="operator")
    assert hub.push(token=tokens.mint(hub.rt.db, "pve-b").token).status_code == 204  # another agent is not held
    observe_ingest._busy.clear()
    assert hub.push().status_code == 204 and observe_ingest._busy == {}


def test_two_metrics_pushes_of_one_agent_still_leave_a_slot_for_another(hub, monkeypatch):
    """pve-a's two metrics pushes hold their slots; its logs push is refused at its share; pve-b's goes through."""
    import threading

    assert observe_ingest.PER_AGENT["metrics"] <= observe_ingest.SLOT_SHARE < observe_ingest.CONCURRENCY
    inside, release, calls = threading.Semaphore(0), threading.Event(), []

    def forward(_rt, body):
        calls.append(body)
        if len(calls) <= 2:  # pve-a's two pushes stay in the store call until released
            inside.release()
            assert release.wait(10)

    monkeypatch.setattr(sinks, "forward_metrics", forward)
    results: list[int] = []
    pushers = [threading.Thread(target=lambda: results.append(hub.push().status_code)) for _ in range(2)]
    for t in pushers:
        t.start()
    try:
        assert inside.acquire(timeout=10) and inside.acquire(timeout=10)
        assert observe_ingest._held == {"pve-a": 2}
        logs = hub.push(LOGS)  # a global slot is free, but pve-a holds its whole share
        assert logs.status_code == 429 and logs.headers["retry-after"] == observe_ingest.RETRY_AFTER_S
        registry.add(hub.rt.store, {**AGENT, "id": "pve-b"}, actor="operator")
        other = hub.push(token=tokens.mint(hub.rt.db, "pve-b").token)
        assert other.status_code == 204
    finally:
        release.set()
        for t in pushers:
            t.join(10)
    assert results == [204, 204] and observe_ingest._held == {} and observe_ingest._busy == {}


def test_an_agent_never_holds_more_than_its_share_of_the_global_slots():
    taken = [observe_ingest._take_slot("solo") for _ in range(observe_ingest.CONCURRENCY)]
    try:
        assert taken == [True] * observe_ingest.SLOT_SHARE + [False] * (observe_ingest.CONCURRENCY - observe_ingest.SLOT_SHARE)
        assert observe_ingest._take_slot("other")
        observe_ingest._give_slot("other")
    finally:
        for _ in range(observe_ingest.SLOT_SHARE):
            observe_ingest._give_slot("solo")
    assert "solo" not in observe_ingest._held


def test_the_global_slot_is_taken_only_after_the_body_is_in(hub):
    slots = observe_ingest._slots
    taken = [slots.acquire(blocking=False) for _ in range(observe_ingest.CONCURRENCY)]
    try:
        body = Untouched([_rw_body()])
        r = hub.push(body=body)
        assert r.status_code == 429 and body.pulled == 1 and observe_ingest._busy == {}
    finally:
        for _ in taken:
            slots.release()


def test_a_slow_body_is_408(hub, monkeypatch):
    monkeypatch.setattr(observe_ingest, "BODY_DEADLINE_S", 0.05)

    async def slow(_request):  # a sender that stalls mid-body
        await anyio.sleep(5)
        return b""

    monkeypatch.setattr(observe_ingest, "_read_body", slow)
    r = hub.push()
    assert r.status_code == 408 and r.json()["code"] == "request_timeout"
    assert hub.sent["metrics"] == [] and observe_ingest._busy == {}


def test_a_client_that_hangs_up_is_quiet(hub, monkeypatch, caplog):
    async def gone(_request):
        raise ClientDisconnect()

    monkeypatch.setattr(observe_ingest, "_read_body", gone)
    with caplog.at_level(logging.WARNING):
        r = hub.push()
    assert r.status_code == 400 and observe_ingest._busy == {}
    assert not [rec for rec in caplog.records if rec.levelno >= logging.ERROR]


def test_receipts_are_batched_and_a_failed_write_never_fails_the_push(hub, monkeypatch):
    monkeypatch.setattr(observe_ingest, "FLUSH_EVERY_S", 30.0)
    assert hub.push().status_code == 204  # the first push after start is written at once
    first = state.get(hub.rt.db, "pve-a")
    assert first.last_bytes == len(_rw_body())
    bigger = _rw_body([("__name__", "up"), ("job", "node"), ("extra", "x" * 50)])
    assert hub.push(body=bigger).status_code == 204
    assert state.get(hub.rt.db, "pve-a").last_bytes == first.last_bytes  # kept in memory
    assert observe_ingest.flush_receipts(hub.rt) == 1
    assert state.get(hub.rt.db, "pve-a").last_bytes == len(bigger)

    def broken(_db, _pushes):
        raise OSError("disk full")

    monkeypatch.setattr(observe_ingest, "FLUSH_EVERY_S", 0.0)
    monkeypatch.setattr(state, "flush", broken)
    assert hub.push().status_code == 204 and len(hub.sent["metrics"]) == 3
    assert "pve-a" in observe_ingest._receipts  # kept for the next write


def test_errors_are_written_at_most_once_per_window_and_never_before_auth(hub, monkeypatch):
    monkeypatch.setattr(observe_ingest, "ERROR_EVERY_S", 30.0)
    written = []
    monkeypatch.setattr(state, "record_error", lambda _db, agent, error: written.append(agent))
    assert _is_401(hub.push(token="hull_" + "y" * 40, body=b"junk"))
    assert written == []
    for _ in range(3):
        assert hub.push(body=b"not snappy").status_code == 400
    assert written == ["pve-a"]


def test_a_non_2xx_store_answer_drops_the_cached_address(papi, monkeypatch):
    monkeypatch.setattr(sinks, "missing", lambda _rt: [])
    sinks.forget_addresses()
    sinks._addresses["prometheus"] = ("http://10.0.0.9:9090", time.monotonic() + 600)
    monkeypatch.setattr(sinks, "_send", lambda *_a: 404)
    with pytest.raises(sinks.SinkFailed) as info:
        sinks.forward_metrics(papi.rt, b"x")
    assert type(info.value) is sinks.SinkFailed and "prometheus" not in sinks._addresses


def test_an_ingest_host_still_answers_acme_challenges(hub):
    hub.rt.store.update("observe", {"ingest_hosts": ["ingest.example.net"]}, actor="operator")
    webroot = hub.rt.paths.root / "acme" / "webroot" / ".well-known" / "acme-challenge"
    webroot.mkdir(parents=True, exist_ok=True)
    (webroot / "tok-123").write_text("tok-123.key", encoding="utf-8")
    c = hub.api.client(base=BRIDGE, token=False)
    r = c.get("/.well-known/acme-challenge/tok-123", headers={"Host": "ingest.example.net"})
    assert r.status_code == 200 and r.text == "tok-123.key"
    r = c.post("/.well-known/acme-challenge/tok-123", headers={"Host": "ingest.example.net"})
    assert r.status_code == 404  # GET and HEAD only
    assert c.get("/api/health", headers={"Host": "ingest.example.net"}).status_code == 404


# ------------------------------------------------------------------------------------ receiver and edge


def test_the_receiver_flag_is_rendered_on_a_hub_only():
    def command(case):
        doc = yaml.safe_load((GOLDEN / case / "compose.yml").read_text(encoding="utf-8"))
        return doc["services"]["prometheus"]["command"]

    assert "--web.enable-remote-write-receiver" not in command("prometheus")
    assert "--web.enable-remote-write-receiver" not in command("prometheus-domain")
    assert command("prometheus-hub")[-1] == "--web.enable-remote-write-receiver"


def test_the_edge_never_routes_the_prometheus_write_path():
    manifest = Registry.load().get("prometheus")
    out = render_edge(make_settings(), [AppEdge(manifest, "domain", "sso")], ("10.0.0.1", 8800))
    doc = yaml.safe_load(out.files["dynamic/prometheus.yml"])["http"]["routers"]
    blocked, main = doc["app-prometheus-blocked"], doc["app-prometheus"]
    assert blocked["service"] == "noop@internal" and blocked["priority"] > main["priority"]
    assert blocked["rule"] == f"{main['rule']} && (PathPrefix(`/api/v1/write`))"
    assert blocked["entryPoints"] == main["entryPoints"]


def test_the_edge_never_routes_the_loki_push_paths():
    manifest = Registry.load().get("loki")
    out = render_edge(make_settings(), [AppEdge(manifest, "domain", "sso")], ("10.0.0.1", 8800))
    doc = yaml.safe_load(out.files["dynamic/loki.yml"])["http"]["routers"]
    blocked, main = doc["app-loki-blocked"], doc["app-loki"]
    assert blocked["service"] == "noop@internal" and blocked["priority"] > main["priority"]
    paths = "PathPrefix(`/loki/api/v1/push`) || PathPrefix(`/api/prom/push`) || PathPrefix(`/otlp/v1/logs`)"
    assert blocked["rule"].startswith(f"{main['rule']} && ({paths} || ")  # the operational paths follow
    assert blocked["entryPoints"] == main["entryPoints"]


# ------------------------------------------------------------------------------------------ per-agent quotas


def test_a_bucket_holds_a_minute_and_refills_at_its_rate():
    from stackhull.observe import quota

    now = [0.0]
    b = quota.Buckets(clock=lambda: now[0])
    b.take("a", "lines", 60, 60)  # a full minute's burst
    with pytest.raises(quota.OverQuota) as info:
        b.take("a", "lines", 5, 60)
    assert info.value.retry_after == 5 and info.value.what == "lines"
    b.take("b", "lines", 60, 60)  # another agent has its own bucket
    now[0] = 5.0
    b.take("a", "lines", 5, 60)  # refilled at one a second
    with pytest.raises(quota.OverQuota) as info:
        b.take("a", "lines", 600, 60)  # more than a minute's worth can never fit
    assert info.value.retry_after == quota.MAX_RETRY_S


@pytest.mark.parametrize(("limits", "path"), [
    ({"quota_bytes_per_min": len(_rw_body())}, METRICS), ({"quota_samples_per_min": 2}, METRICS),
    ({"quota_lines_per_min": 1}, LOGS),
])  # fmt: skip
def test_an_agent_over_its_quota_gets_429_with_retry_after(hub, monkeypatch, limits, path):
    """Each quota fits exactly one push: the second is refused, and another agent's own bucket still takes one."""
    monkeypatch.setattr(observe_ingest, "DEFAULT_LIMITS", Limits(**limits))
    assert hub.push(path).status_code == 204
    second = hub.push(path)
    assert second.status_code == 429 and 1 <= int(second.headers["retry-after"]) <= 60
    assert second.json()["code"] == "rate_limited" and observe_ingest._busy == {}
    registry.add(hub.rt.store, {**AGENT, "id": "pve-b"}, actor="operator")
    other = hub.push(path, token=tokens.mint(hub.rt.db, "pve-b").token)
    assert other.status_code == 204  # its own bucket: never drawn down by pve-a's pushes
    assert len(hub.sent["metrics" if path == METRICS else "logs"]) == 2


def test_a_bucket_gives_back_a_refund_but_never_above_full():
    from stackhull.observe import quota

    now = [0.0]
    b = quota.Buckets(clock=lambda: now[0])
    b.take("a", "lines", 60, 60)
    b.give("a", "lines", 60, 60)
    b.take("a", "lines", 60, 60)  # the refund made room for the whole minute again
    b.give("a", "lines", 600, 60)  # never more than a full bucket
    with pytest.raises(quota.OverQuota):
        b.take("a", "lines", 61, 60)


def _fails_once(exc):
    calls = []

    def forward(_rt, _payload):
        calls.append(1)
        if len(calls) == 1:
            raise exc

    return forward


@pytest.mark.parametrize(("path", "measure", "status", "exc"), [
    (METRICS, "samples", 502, sinks.SinkFailed("the store did not answer")),
    (METRICS, "samples", 503, sinks.SinkMissing("no store address")),
    (LOGS, "lines", 429, sinks.SinkBusy("the store answered 429")),
])  # fmt: skip
def test_a_push_the_hub_did_not_take_gives_its_quota_back(hub, monkeypatch, path, measure, status, exc):
    """The quota fits exactly one push: the retry after a hub-side refusal must still fit it."""
    body = _rw_body() if path == METRICS else None
    size = len(body) if body is not None else len(_loki_body())
    limits = {"quota_bytes_per_min": size, f"quota_{measure}_per_min": 2 if measure == "samples" else 1}
    monkeypatch.setattr(observe_ingest, "DEFAULT_LIMITS", Limits(**limits))
    monkeypatch.setattr(sinks, "forward_metrics" if path == METRICS else "forward_logs", _fails_once(exc))
    assert hub.push(path, body=body).status_code == status
    assert hub.push(path, body=body).status_code == 204
    assert hub.push(path, body=body).status_code == 429  # an accepted push is charged


def test_a_push_refused_for_a_busy_hub_gives_its_bytes_back(hub, monkeypatch):
    body = _rw_body()
    monkeypatch.setattr(observe_ingest, "DEFAULT_LIMITS", Limits(quota_bytes_per_min=len(body)))
    slots = observe_ingest._slots
    taken = [slots.acquire(blocking=False) for _ in range(observe_ingest.CONCURRENCY)]
    try:
        assert hub.push(body=body).status_code == 429
    finally:
        for _ in taken:
            slots.release()
    assert hub.push(body=body).status_code == 204


def test_a_push_the_store_refused_keeps_its_charge(hub, monkeypatch):
    body = _rw_body()
    monkeypatch.setattr(observe_ingest, "DEFAULT_LIMITS", Limits(quota_bytes_per_min=len(body)))
    monkeypatch.setattr(sinks, "forward_metrics", _fails_once(sinks.SinkRefused("the store answered 400")))
    assert hub.push(body=body).status_code == 400
    assert hub.push(body=body).status_code == 429  # its data was the problem: no free retry


def test_the_decode_loops_stop_at_their_wall_clock_budget():
    late = Limits(max_decode_s=-1.0)  # already past: the first clock check trips
    raw = b"\x28\x00" * (2 * 4096)
    with pytest.raises(TooSlow, match="took too long"):
        wire.rewrite_write_request(raw, **HUB, limits=late)
    assert wire.rewrite_write_request(b"\x28\x00" * 3000, **HUB, limits=late) == b""  # the clock is read only now and then
    block = varint(1 + 4 * 5000) + b"\x00a" + b"\x01\x01" * 5000
    with pytest.raises(TooSlow, match="took too long"):
        wire.snappy_decode(block, max_s=-1.0)
    assert wire.snappy_decode(block) == b"a" * (1 + 4 * 5000)


def test_the_snappy_and_protobuf_stages_share_one_deadline(monkeypatch):
    """The deadline is set once per request: a protobuf stage after a slow snappy stage has no fresh budget."""
    now = [100.0]
    monkeypatch.setattr(wire.time, "monotonic", lambda: now[0])
    deadline = wire.decode_deadline(Limits(max_decode_s=3.0))
    assert deadline == 103.0
    raw = b"\x28\x00" * (2 * 4096)
    assert wire.snappy_decode(wire.snappy_encode(raw), deadline=deadline) == raw
    now[0] = 103.5  # the snappy stage used up the whole budget
    with pytest.raises(TooSlow):
        wire.rewrite_write_request_counted(raw, **HUB, deadline=deadline)
    now[0] = 100.0
    assert wire.rewrite_write_request_counted(raw, **HUB, deadline=deadline)[1] == 0


@pytest.mark.parametrize(("path", "stage"), [(METRICS, "rewrite_write_request_counted"), (LOGS, "rewrite_loki_push")])
def test_a_decode_out_of_time_answers_503_with_retry_after_not_413(hub, monkeypatch, path, stage):
    """413 makes the agent drop the batch for good; a decode cut off by the clock is a loaded hub: retry it."""

    def slow(*a, **k):
        raise TooSlow("protobuf: the decode took too long")

    monkeypatch.setattr(wire, stage, slow)
    r = hub.push(path)
    assert r.status_code == 503 and r.headers["retry-after"] == observe_ingest.RETRY_AFTER_S
    assert observe_ingest._busy == {} and hub.sent["metrics" if path == METRICS else "logs"] == []


def test_the_field_budget_covers_a_full_batch_at_the_label_cap():
    """Every push the label cap allows fits the field budget: 2,000 series at the full label count decode."""
    from stackhull.observe.limits import ALLOY_BATCH, fields_for

    cap = DEFAULT_LIMITS.max_labels_per_series
    assert DEFAULT_LIMITS.max_fields >= fields_for(ALLOY_BATCH, cap) == 200_000
    own = cap - len(wire.STAMPED_LABELS)  # the agent's own labels; agent and site are stamped on top
    labels = [("__name__", "node_load1")] + [(f"l{i:02d}", f"v{i}") for i in range(own - 1)]
    raw = write_request([time_series(labels, sample(float(n), 1000)) for n in range(ALLOY_BATCH)])
    # a capacity check, not a timing one: no wall-clock deadline, so a loaded test machine cannot fail it
    assert wire.rewrite_write_request_counted(raw, **HUB, deadline=NO_DEADLINE)[1] == ALLOY_BATCH
    with pytest.raises(TooLarge):  # one label more is refused by the label cap, not the field budget
        wire.rewrite_write_request(write_request([time_series(labels + [("extra", "x")], sample(1.0, 1000))]), **HUB)


def test_a_full_alloy_sized_push_fits_the_caps():
    """2,000 series of 30 labels and one sample each (Alloy's default batch) decode within the field budget."""
    labels = [("__name__", "node_cpu_seconds_total")] + [(f"label_{i:02d}", f"value-{i:04d}") for i in range(29)]
    raw = write_request([time_series(labels, sample(float(n), 1000)) for n in range(2000)])
    out, kept = wire.rewrite_write_request_counted(raw, **HUB, deadline=NO_DEADLINE)  # capacity only, no clock
    assert kept == 2000
    assert wire.snappy_decode(wire.snappy_encode(raw), deadline=NO_DEADLINE) == raw


def test_without_a_deadline_argument_the_production_wall_clock_budget_applies(monkeypatch):
    """The capacity tests opt out of the clock; a caller that passes no deadline still gets ``max_decode_s``."""
    calls = [0]

    def clock():  # the first read sets the deadline, every later read is far past it
        calls[0] += 1
        return 0.0 if calls[0] == 1 else DEFAULT_LIMITS.max_decode_s + 1.0

    monkeypatch.setattr(wire.time, "monotonic", clock)
    labels = [("__name__", "node_cpu_seconds_total")] + [(f"label_{i:02d}", f"value-{i:04d}") for i in range(29)]
    raw = write_request([time_series(labels, sample(float(n), 1000)) for n in range(2000)])
    with pytest.raises(TooSlow, match="took too long"):
        wire.rewrite_write_request_counted(raw, **HUB)
    calls[0] = 0
    with pytest.raises(TooSlow, match="took too long"):
        wire.snappy_decode(varint(1 + 4 * 5000) + b"\x00a" + b"\x01\x01" * 5000)  # 5,001 literals and copies


# ------------------------------------------------------------------------------------------ token lookup cache


def test_a_flood_of_random_tokens_reads_the_table_once_per_ttl(hub, monkeypatch):
    reads = []
    real = tokens.live_digests
    monkeypatch.setattr(tokens, "live_digests", lambda db: reads.append(1) or real(db))
    now = [100.0]
    monkeypatch.setattr(tokens, "_clock", lambda: now[0])
    tokens.forget_cached()
    for i in range(20):
        assert _is_401(hub.push(token=f"shk_{i:040d}"))
    assert len(reads) == 1
    now[0] += tokens.LIVE_TTL_S
    assert _is_401(hub.push(token="shk_" + "9" * 40))
    assert len(reads) == 2


def test_revocation_counts_at_once_here_and_within_the_ttl_from_elsewhere(hub, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(tokens, "_clock", lambda: now[0])
    tokens.forget_cached()
    assert hub.push().status_code == 204
    assert tokens.revoke(hub.rt.db, hub.token_id)  # through tokens: the cache is dropped
    assert _is_401(hub.push())
    other = tokens.mint(hub.rt.db, "pve-a")
    assert hub.push(token=other.token).status_code == 204  # a new token authenticates at once
    hub.rt.db.connection().execute("UPDATE observe_agent_tokens SET revoked_at = 'x' WHERE id = ?", (other.id,))
    hub.rt.db.connection().commit()  # another process revokes it straight in the table
    assert hub.push(token=other.token).status_code == 204  # still the cached read ...
    now[0] += tokens.LIVE_TTL_S
    assert _is_401(hub.push(token=other.token))  # ... for at most LIVE_TTL_S
