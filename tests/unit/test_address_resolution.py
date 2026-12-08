"""WP-289: runtime readers see the network an app is actually on (health address, hook context, extra_hosts peers)."""

from __future__ import annotations

import pytest
import test_stack_net_lifecycle as base
from test_stack_net_lifecycle import CORE, link, put, segment

from stackhull.lifecycle import health, hookctx, stack_net


base_srt = base.srt  # the shared stack-net fixture (the same fake runtime and manifests)


@pytest.fixture
def srt(base_srt):
    return base_srt


def _info(project, nets):
    return {"HostConfig": {"NetworkMode": "bridge"}, "Config": {"Labels": {health.PROJECT_LABEL: project}},
            "NetworkSettings": {"Networks": {n: {"IPAddress": ip} for n, ip in nets.items()}}}  # fmt: skip


def _setup(rt):
    stack_net.allocate_all(rt)
    stack_net.ensure_all(rt)
    for a, s in (("plex", "media"), ("sonarr", "arr")):
        segment(rt, a, s)
        put(rt, a, [f"cs-{s}"])


def test_a_segmented_container_resolves_on_its_own_stack_net_first(srt):
    _setup(srt)
    nets = {"cs-observe": "10.1.0.2", "cs-arr": "10.2.0.9", CORE: "172.20.0.9"}
    assert health._address(srt, "cs-sonarr", _info("cs-sonarr", nets)) == "10.2.0.9"
    nets = {CORE: "172.20.0.9", "cs-observe": "10.1.0.2"}  # not on home: other cs-* before core
    assert health._address(srt, "cs-sonarr", _info("cs-sonarr", nets)) == "10.1.0.2"
    assert health._address(srt, "cs-sonarr", _info("cs-sonarr", {CORE: "172.20.0.9"})) == "172.20.0.9"
    nets = {"cs-arr": "10.2.0.9", "cs-sonarr-vpn": "172.30.0.5"}  # the sidecar net is never a "cs-*" candidate
    assert health._address(srt, "cs-sonarr", _info("cs-sonarr", nets)) == "10.2.0.9"
    assert health._address(srt, "cs-sonarr", _info("cs-sonarr", {"cs-sonarr-vpn": "172.30.0.5"})) == "172.30.0.5"


def test_host_mode_is_loopback_and_a_legacy_app_still_prefers_core(srt):
    info = _info("cs-plex", {CORE: "172.20.0.9", "cs-observe": "10.1.0.2"})
    assert health._address(srt, "cs-plex", info) == "172.20.0.9"
    info["HostConfig"]["NetworkMode"] = "host"
    assert health._address(srt, "cs-plex", info) == "127.0.0.1"


def test_hook_settings_carry_the_stack_net_when_segmented_and_core_when_legacy(srt):
    stack_net.allocate_all(srt)
    legacy = hookctx._own_network(srt, srt.registry.get("sonarr"))
    assert legacy[0] == CORE and legacy[1] is srt.settings.network
    segment(srt, "sonarr", "arr")
    name, view = hookctx._own_network(srt, srt.registry.get("sonarr"))
    row = stack_net.get(srt.db, "arr")
    assert name == "cs-arr" == row["network"]
    assert hookctx._subnets(view) == tuple(s for s in (row["v4_subnet"], row["v6_subnet"]) if s)
    assert hookctx._subnets(view) != hookctx._subnets(srt.settings.network)
    core = hookctx._subnets(srt.settings.network)
    assert hookctx._trusted(view, srt.settings.network) == (*hookctx._subnets(view), *core)  # Traefik via either
    assert hookctx._trusted(srt.settings.network, srt.settings.network) == core  # legacy: unchanged, no duplicates


def _static(rt, app_id, net, addr):
    with rt.db.transaction() as conn:
        conn.execute("INSERT INTO addresses(app_id, container, network, family, address, created_at)"
                     " VALUES (?,?,?,?,?,'2026-01-01')", (app_id, "main", net, "v4", addr))  # fmt: skip


def test_peer_addresses_only_pass_a_target_on_a_shared_network(srt):
    _setup(srt)
    _static(srt, "sonarr", "cs-arr", "10.2.0.20")
    plex = srt.registry.get("plex")
    assert stack_net.peer_addresses(srt, plex, ["sonarr"]) == {}  # different stacks, no live join
    link(srt, "plex", "sonarr")
    got = stack_net.peer_addresses(srt, plex, ["sonarr", "ghost"])
    assert {k: str(v.v4) for k, v in got.items()} == {"sonarr": "10.2.0.20"}
    assert stack_net.peer_addresses(srt, srt.registry.get("sonarr"), []) == {}


def test_peer_addresses_on_a_legacy_host_share_the_core_net(srt):
    _static(srt, "sonarr", CORE, "172.30.0.20")
    got = stack_net.peer_addresses(srt, srt.registry.get("plex"), ["sonarr"])
    assert str(got["sonarr"].v4) == "172.30.0.20"


def test_the_home_resolver_the_other_readers_share_follows_the_ledger(srt):
    _setup(srt)
    assert stack_net.home(srt.db, srt.registry.get("sonarr"), CORE) == "cs-arr"
    assert stack_net.home(srt.db, srt.registry.get("loki"), CORE) == CORE  # no row for it: legacy
