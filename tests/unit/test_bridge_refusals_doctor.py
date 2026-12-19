"""The bridge listener records a refused private peer; the doctor names it as a panel proxy to trust."""

from __future__ import annotations

import time

import pytest
from _api_helpers import BRIDGE, make_api

from stackhull.api import auth as api_auth
from stackhull.core import bridge_refusals, runtime_state
from stackhull.core.checks import run_checks

LAN_PROXY = "10.10.10.100"  # the host's own LAN address after Docker's MASQUERADE


@pytest.fixture(autouse=True)
def _clean():
    bridge_refusals.reset()
    yield
    bridge_refusals.reset()
    api_auth.set_peer_source(None)


def doctor(rt):
    return [r for r in run_checks(rt.check_context, phase="doctor", ids=[bridge_refusals.CHECK_ID])]


def test_a_refused_panel_request_is_stored_and_the_doctor_names_the_command(cli):
    api = make_api(cli)
    api_auth.set_peer_source(lambda: frozenset({"172.30.0.7"}))
    api.rt.store.update("edge", {"panel_hosts": ["panel.example.net"]}, actor="operator")
    proxy = api.client(base=BRIDGE, peer=(LAN_PROXY, 40000), token=False)
    for _ in range(3):
        assert proxy.get("/", headers={"Host": "panel.example.net"}).status_code == 403
    stored = runtime_state.get(api.rt.db, bridge_refusals.KEY)
    assert set(stored) == {LAN_PROXY}  # the first refusal is written; the rest wait for the next window
    [res] = doctor(api.rt)
    assert res.status == "warn" and LAN_PROXY in res.summary
    assert f"`hull edge panel-proxy add {LAN_PROXY}`" in res.hint
    assert res.data == {"addresses": [LAN_PROXY]}
    api.rt.store.update("edge", {"panel_proxies": [LAN_PROXY]}, actor="operator")
    [res] = doctor(api.rt)
    assert res.status == "ok"  # trusted now: nothing to suggest (the trust itself: test_api_bridge_allowlist)


def test_no_panel_host_means_no_report(cli):
    api = make_api(cli)
    runtime_state.put(api.rt.db, bridge_refusals.KEY, {LAN_PROXY: {"count": 4, "last": time.time()}})
    assert doctor(api.rt) == []


def test_old_malformed_and_container_peers_are_not_suggested(cli):
    api = make_api(cli)
    api.rt.store.update("edge", {"panel_hosts": ["panel.example.net"]}, actor="operator")
    net = api.rt.settings.network
    now = time.time()
    record = {"10.10.10.50": {"count": 9, "last": now - 2 * bridge_refusals.RECENT_SECONDS},  # too old
              "not-an-ip": {"count": 9, "last": now}, "10.10.10.51": "garbage"}
    if net.v4_subnet is not None:
        hosts = list(net.v4_subnet.hosts())
        record[str(hosts[5])] = {"count": 9, "last": now}  # an app container on the core bridge
    runtime_state.put(api.rt.db, bridge_refusals.KEY, record)
    [res] = doctor(api.rt)
    assert res.status == "ok"


def test_the_core_gateway_is_still_suggested():
    from types import SimpleNamespace

    import ipaddress

    settings = SimpleNamespace(
        edge=SimpleNamespace(panel_proxies=[]),
        network=SimpleNamespace(v4_subnet=ipaddress.ip_network("10.89.0.0/24"), v4_gateway=None, extra_networks=[]))
    now = time.time()
    record = {"10.89.0.1": {"count": 2, "last": now}, "10.89.0.9": {"count": 5, "last": now}}
    assert bridge_refusals.refused_proxies(settings, record, now=now) == [("10.89.0.1", 2)]


def test_note_is_bounded_and_ignores_unusable_peers():
    assert bridge_refusals.note("not-an-ip") is False
    assert bridge_refusals.note("127.0.0.1") is False
    assert bridge_refusals.note("169.254.1.1") is False
    for i in range(bridge_refusals.MAX_PEERS + 10):
        bridge_refusals.note(f"10.0.{i}.1")
    assert len(bridge_refusals._pending) == bridge_refusals.MAX_PEERS


def test_a_failing_write_does_not_raise():
    class Broken:
        def connection(self):
            raise RuntimeError("database is locked")

    assert bridge_refusals.note(LAN_PROXY) is True
    bridge_refusals.flush(Broken())  # logged, never raised
