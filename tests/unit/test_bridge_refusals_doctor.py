"""The bridge listener records a refused panel request; the doctor names the peer as a panel proxy to trust."""

from __future__ import annotations

import ipaddress
import time
from types import SimpleNamespace

import pytest
from _api_helpers import BRIDGE, make_api

from stackhull.api import auth as api_auth
from stackhull.core import bridge_refusals, runtime_state
from stackhull.core.checks import run_checks
from stackhull.core.db import Database

LAN_PROXY = "192.168.1.100"  # the host's own LAN address after Docker's MASQUERADE
PANEL = {"Host": "panel.example.net"}


@pytest.fixture(autouse=True)
def _clean():
    bridge_refusals.reset()
    yield
    bridge_refusals.reset()
    api_auth.set_peer_source(None)


def doctor(rt):
    return run_checks(rt.check_context, phase="doctor", ids=[bridge_refusals.CHECK_ID])


def panel_api(cli):
    api = make_api(cli)
    api_auth.set_peer_source(lambda: frozenset({"172.30.0.7"}))
    api.rt.store.update("edge", {"panel_hosts": ["panel.example.net"]}, actor="operator")
    return api


def test_a_refused_panel_request_is_stored_and_the_doctor_names_the_command(cli):
    api = panel_api(cli)
    proxy = api.client(base=BRIDGE, peer=(LAN_PROXY, 40000), token=False)
    for _ in range(3):
        assert proxy.get("/", headers=PANEL).status_code == 403
    bridge_refusals.join()
    assert set(runtime_state.get(api.rt.db, bridge_refusals.KEY)) == {LAN_PROXY}
    [res] = doctor(api.rt)
    assert res.status == "warn" and LAN_PROXY in res.summary
    assert f"`hull edge panel-proxy add {LAN_PROXY}`" in res.hint
    assert res.data == {"addresses": [LAN_PROXY]}
    api.rt.store.update("edge", {"panel_proxies": [LAN_PROXY]}, actor="operator")
    [res] = doctor(api.rt)
    assert res.status == "ok"  # trusted now: nothing to suggest (the trust itself: test_api_bridge_allowlist)


def test_a_refusal_for_a_non_panel_host_is_not_recorded(cli):
    api = panel_api(cli)
    peer = api.client(base=BRIDGE, peer=(LAN_PROXY, 40000), token=False)
    assert peer.get("/api/system/info").status_code in (400, 403)  # the listener's own address as Host
    assert peer.get("/api/system/info", headers={"Host": "other.example.net"}).status_code in (400, 403)
    bridge_refusals.join()
    assert bridge_refusals._pending == {}
    assert runtime_state.get(api.rt.db, bridge_refusals.KEY) is None


def test_no_panel_host_means_no_report(cli):
    api = make_api(cli)
    runtime_state.put(api.rt.db, bridge_refusals.KEY, {LAN_PROXY: {"count": 4, "last": time.time()}})
    assert doctor(api.rt) == []


def test_a_stack_network_peer_is_never_suggested(cli):
    api = panel_api(cli)
    api.rt.db.connection().execute(
        "INSERT INTO stack_networks (stack, network, v4_subnet, v4_gateway, created_at) VALUES (?,?,?,?,?)",
        ("media", "stackhull-media", "172.20.5.0/24", "172.20.5.1", "2026-12-20T00:00:00Z"))
    now = time.time()
    runtime_state.put(api.rt.db, bridge_refusals.KEY, {
        "172.20.5.9": {"count": 9, "last": now},  # an app container on a stack network
        "172.20.5.1": {"count": 9, "last": now},  # that network's gateway
        "192.168.1.50": {"count": 9, "last": now - 2 * bridge_refusals.RECENT_SECONDS},  # too old
        "192.168.1.51": "garbage", "not-an-ip": {"count": 9, "last": now}})
    [res] = doctor(api.rt)
    assert res.status == "ok", res.summary


def test_gateways_and_core_addresses_are_never_suggested():
    settings = SimpleNamespace(edge=SimpleNamespace(panel_proxies=[]))
    subnets = [ipaddress.ip_network("10.89.0.0/24")]
    now = time.time()
    record = {"10.89.0.1": {"count": 2, "last": now}, "10.89.0.9": {"count": 5, "last": now},
              "172.16.4.2": {"count": 1, "last": now}}
    assert bridge_refusals.refused_proxies(settings, record, subnets, now=now) == [("172.16.4.2", 1)]


def test_a_corrupt_stored_record_is_reset_on_the_next_write(cli):
    api = make_api(cli)
    runtime_state.put(api.rt.db, bridge_refusals.KEY, ["not", "a", "mapping"])
    assert bridge_refusals.note(LAN_PROXY) is True
    assert bridge_refusals.flush(api.rt.db) is True
    assert set(runtime_state.get(api.rt.db, bridge_refusals.KEY)) == {LAN_PROXY}


def test_note_is_bounded_and_ignores_unusable_peers():
    assert bridge_refusals.note("not-an-ip") is False
    assert bridge_refusals.note("127.0.0.1") is False
    assert bridge_refusals.note("169.254.1.1") is False
    for i in range(bridge_refusals.MAX_PEERS + 10):
        bridge_refusals.note(f"172.16.{i}.1")
    assert len(bridge_refusals._pending) == bridge_refusals.MAX_PEERS


def test_a_failing_write_keeps_the_counts_and_the_403(cli, monkeypatch):
    api = panel_api(cli)
    attempts = []

    def broken(db, key, value):
        attempts.append(key)
        raise RuntimeError("database is locked")

    monkeypatch.setattr(runtime_state, "put", broken)
    proxy = api.client(base=BRIDGE, peer=(LAN_PROXY, 40000), token=False)
    assert proxy.get("/", headers=PANEL).status_code == 403
    bridge_refusals.join()
    assert attempts == [bridge_refusals.KEY]  # the write was tried, failed, and was swallowed
    assert bridge_refusals._pending == {LAN_PROXY: 1}  # kept for the next window
    assert proxy.get("/", headers=PANEL).status_code == 403  # inside the window: no second write yet
    bridge_refusals.join()
    assert attempts == [bridge_refusals.KEY] and bridge_refusals._pending == {LAN_PROXY: 2}


def test_a_docker_only_subnet_peer_is_never_suggested(cli, monkeypatch):
    from stackhull.docker.controller import DockerUnavailable

    api = panel_api(cli)
    now = time.time()
    runtime_state.put(api.rt.db, bridge_refusals.KEY, {"172.17.0.5": {"count": 3, "last": now}})  # docker0
    monkeypatch.setattr(api.rt.docker, "network_subnets", lambda: ["172.17.0.0/16", "fd00:1::/64", "junk"])
    [res] = doctor(api.rt)
    assert res.status == "ok", res.summary

    def down():
        raise DockerUnavailable("no daemon")

    monkeypatch.setattr(api.rt.docker, "network_subnets", down)
    [res] = doctor(api.rt)  # no daemon: only the stored subnets count, and the check still answers
    assert res.status == "warn" and "172.17.0.5" in res.summary


def test_the_listeners_own_address_is_not_recorded(cli):
    api = panel_api(cli)
    own = api.client(base=BRIDGE, peer=("172.30.0.1", 40000), token=False)  # BRIDGE's own address
    assert own.get("/", headers=PANEL).status_code == 403
    bridge_refusals.join()
    assert bridge_refusals._pending == {}


def _scope(runtime):
    from stackhull.api.hosts import HostPolicy

    policy = HostPolicy()
    policy.panel_hosts = frozenset({"panel.example.net"})
    app = SimpleNamespace(state=SimpleNamespace(host_policy=policy, runtime=runtime))
    return {"type": "http", "headers": [(b"host", b"panel.example.net")], "server": ("172.30.0.1", 8800),
            "app": app}


def test_no_runtime_means_nothing_is_noted():
    from starlette.requests import HTTPConnection

    from stackhull.api.bridge import BridgeAllowlist

    scope = _scope(None)
    BridgeAllowlist._note_refusal(scope, HTTPConnection(scope), LAN_PROXY)
    assert bridge_refusals._pending == {}


def test_a_schedule_that_cannot_start_a_thread_is_retried(monkeypatch):
    from starlette.requests import HTTPConnection

    from stackhull.api.bridge import BridgeAllowlist

    def no_thread(db):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(bridge_refusals, "schedule", no_thread)
    scope = _scope(SimpleNamespace(db=object()))
    BridgeAllowlist._note_refusal(scope, HTTPConnection(scope), LAN_PROXY)
    assert bridge_refusals._pending == {LAN_PROXY: 1} and bridge_refusals._flushing is False
    assert bridge_refusals.note(LAN_PROXY) is True  # the next request asks for the write again


@pytest.fixture
def steps(monkeypatch):
    """Slow the write down and note the order; checked after ``cli``, which is set up later, has closed its database."""
    order: list[str] = []
    real_put, real_close = runtime_state.put, Database.close

    def slow_put(db, key, value):
        time.sleep(0.3)
        real_put(db, key, value)
        order.append("written")

    def close(db):
        order.append("closed")
        real_close(db)

    monkeypatch.setattr(runtime_state, "put", slow_put)
    monkeypatch.setattr(Database, "close", close)
    yield order
    assert order == ["written", "closed"]


def test_the_shared_setup_closes_the_database_after_a_pending_write(steps, cli):
    proxy = panel_api(cli).client(base=BRIDGE, peer=(LAN_PROXY, 40000), token=False)
    assert proxy.get("/", headers=PANEL).status_code == 403
    assert steps == []  # still being written when the test ends


def test_the_403_does_not_wait_for_a_blocked_write(cli, monkeypatch):
    import threading

    api = panel_api(cli)
    release, started = threading.Event(), threading.Event()
    real_put = runtime_state.put

    def slow_put(db, key, value):
        started.set()
        assert release.wait(10)
        real_put(db, key, value)

    monkeypatch.setattr(runtime_state, "put", slow_put)
    proxy = api.client(base=BRIDGE, peer=(LAN_PROXY, 40000), token=False)
    assert proxy.get("/", headers=PANEL).status_code == 403  # answered while the write is still blocked
    assert started.wait(5) and runtime_state.get(api.rt.db, bridge_refusals.KEY) is None
    release.set()
    bridge_refusals.join()
    assert set(runtime_state.get(api.rt.db, bridge_refusals.KEY)) == {LAN_PROXY}
