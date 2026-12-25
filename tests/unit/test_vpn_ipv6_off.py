"""An IPv6 address in the VPN settings on a host with IPv6 off: refused on save, named before a redeploy."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from _lifecycle_helpers import StubCtx
from test_shared_vpn import TUNNEL, member
from test_shared_vpn import srt as _srt

from stackhull.apps import vpn
from stackhull.lifecycle import records, shared_vpn
from stackhull.lifecycle.redeploy import LifecycleError
from stackhull.net import preflight

srt = _srt  # the shared-VPN runtime fixture of test_shared_vpn

V4 = ["10.64.0.2/32"]
BOTH = [*V4, "2001:db8:64::2/128"]  # documentation range
MOVED = ["10.64.0.3/32", BOTH[1]]


def v6(rt, mode):
    network = rt.settings.network.model_copy(update={"v6_mode": mode})
    rt.settings = rt.settings.model_copy(update={"network": network})


def store(rt, addresses, dirty=False):
    records.upsert_app(rt.db, "vpn", options={"vpn": {**TUNNEL, "wireguard_addresses": addresses}, "dirty": dirty},
                       exposure="internal", auth_mode="none")  # fmt: skip


@pytest.mark.parametrize(("mode", "addresses", "refused"),
                         [("off", V4, False), ("off", BOTH, True), ("nat66", BOTH, False), ("nat66", V4, False)])
def test_an_ipv6_address_is_refused_on_save_only_where_ipv6_is_off(srt, mode, addresses, refused):
    v6(srt, mode)
    errs = shared_vpn.validate(srt, {"wireguard_addresses": addresses})
    assert errs == ({"vpn.wireguard_addresses": [vpn.IPV6_OFF]} if refused else {})


def test_settings_saved_before_ipv6_went_off_stay_readable_and_a_first_tunnel_says_what_to_remove(srt):
    store(srt, BOTH)
    v6(srt, "off")
    member(srt, "a")
    assert shared_vpn.group(srt)["wireguard_addresses"] == BOTH
    with pytest.raises(LifecycleError, match="Remove the IPv6 address"):
        shared_vpn.reconcile(StubCtx(srt), "a")
    assert srt.docker.inspect_container(vpn.SHARED_CONTAINER) is None
    store(srt, V4)
    assert shared_vpn.reconcile(StubCtx(srt), "a") is not None  # removed: the tunnel starts


def test_a_running_tunnel_keeps_its_joins_and_refuses_only_new_settings(srt, monkeypatch):
    monkeypatch.setattr(shared_vpn, "_precheck_ipv6", lambda ctx, had: None)
    store(srt, BOTH)
    member(srt, "a")
    assert shared_vpn.reconcile(StubCtx(srt), "a") is not None
    v6(srt, "off")
    member(srt, "b")
    assert shared_vpn.reconcile(StubCtx(srt), "b") is not None  # it worked before the update: a join still does
    row = records.get_app(srt.db, "vpn").options
    records.upsert_app(srt.db, "vpn", options={**row, "vpn": {**row["vpn"], "wireguard_addresses": MOVED}, "dirty": True},
                       exposure="internal", auth_mode="none")  # fmt: skip
    with pytest.raises(LifecycleError, match="Remove the IPv6 address"):
        shared_vpn.reconcile(StubCtx(srt), None)
    assert srt.docker.inspect_container(vpn.SHARED_CONTAINER)["State"]["Running"]


def test_the_doctor_names_saved_settings_with_an_ipv6_address(srt, monkeypatch):
    monkeypatch.setattr(shared_vpn, "_precheck_ipv6", lambda ctx, had: None)
    store(srt, BOTH)
    member(srt, "a")
    shared_vpn.reconcile(StubCtx(srt), "a")
    v6(srt, "off")
    got = preflight.check_vpn_ipv6(SimpleNamespace(db=srt.db, docker=srt.docker, settings=srt.settings))
    assert (got.id, got.status, got.data) == ("vpn.ipv6", "warn", {"ipv6_off": True})
    assert vpn.IPV6_OFF in got.hint
