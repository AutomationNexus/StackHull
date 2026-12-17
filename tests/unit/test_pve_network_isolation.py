"""hull-pve: the pve-exporter holds Proxmox API tokens and takes its target from the request, so only Prometheus reaches it."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from _lifecycle_helpers import StubCtx

from stackhull.apps import linknet
from stackhull.apps.registry import Registry
from stackhull.lifecycle import link_net, redeploy, stack_net

PVE_NET = linknet.docker_name("pve")
OBS_NET = linknet.docker_name("observe")

MANIFEST = """
id: {id}
name: {id}
group: observe
manifest_version: 1
containers:
  main:
    image: example.com/{id}
    tag: "1"
    runs_as: image
    web_port: {port}
    link_networks: {nets}
    on_default_network: false
exposure: {{ default: internal, allowed: [internal] }}
health: {{ http: {{ container: main, port: {port}, path: / }}, timeout: 3 }}
"""


@pytest.fixture(scope="module")
def bundled() -> Registry:
    return Registry.load()


def test_only_prometheus_and_the_pve_exporter_are_on_hull_pve(bundled):
    on_pve = sorted(m.id for m in linknet.members(bundled, "pve"))
    assert on_pve == ["prometheus", "pve-exporter"]
    for m in bundled.all():  # no sidecar either
        for key, spec in m.all_containers.items():
            if "pve" in spec.link_networks:
                assert (m.id, key) in {("prometheus", "main"), ("pve-exporter", "main")}


def test_the_pve_exporter_is_on_hull_pve_alone_never_hull_observe_or_core(bundled):
    m = bundled.get("pve-exporter")
    assert linknet.container_networks(m, "main", "internal") == {"pve"}
    assert m.exposure.allowed == ("internal",)  # never on the core network either


def test_prometheus_joins_both_and_still_shares_a_network_with_every_metrics_provider(bundled):
    assert linknet.container_networks(bundled.get("prometheus"), "main", "internal") == {"observe", "pve"}
    assert linknet.spec("pve", "10.88.7.0/24")["internal"] is False  # the exporter still reaches the Proxmox hosts


@pytest.fixture
def prt(life, tmp_path, monkeypatch):
    for app_id, port, nets in (("prometheus", 9090, "[observe, pve]"), ("pve-exporter", 9221, "[pve]")):
        d = tmp_path / "apps" / app_id
        d.mkdir(parents=True)
        (d / "app.yml").write_text(MANIFEST.format(id=app_id, port=port, nets=nets), encoding="utf-8")
    monkeypatch.setattr(link_net, "_held", lambda: ("network",))
    monkeypatch.setattr(redeploy, "health_gate", lambda c, m, **kw: None)
    monkeypatch.setattr(redeploy, "run_phase", lambda *a, **kw: SimpleNamespace(ok=True, status="ok", message=""))
    return life.build()


def test_ensure_app_creates_hull_pve_as_a_labelled_ipv4_link_network_once(prt):
    ctx = StubCtx(prt)
    assert stack_net.creates_network(prt, "pve-exporter") is True
    assert stack_net.ensure_app(ctx, prt.registry.get("pve-exporter")) == [PVE_NET]
    assert stack_net.ensure_app(ctx, prt.registry.get("pve-exporter")) == []
    assert stack_net.creates_network(prt, "pve-exporter") is False
    net = prt.docker.network_inspect(PVE_NET)
    assert linknet.is_ours(net, "pve") and not linknet.is_ours(net, "observe")
    assert net["Internal"] is False and net["EnableIPv6"] is False


def test_prometheus_ensures_both_of_its_networks(prt):
    made = stack_net.ensure_app(StubCtx(prt), prt.registry.get("prometheus"))
    assert sorted(made) == sorted([OBS_NET, PVE_NET])


def test_an_unmanaged_hull_pve_is_a_conflict_never_adopted(prt):
    prt.docker.network_create(PVE_NET, driver="bridge", enable_ipv6=False, ipam=[{"subnet": "10.88.9.0/24"}], labels={})
    with pytest.raises(link_net.LinkNetworkConflict):
        stack_net.ensure_app(StubCtx(prt), prt.registry.get("pve-exporter"))


def _installed(rt, *app_ids):
    from stackhull.lifecycle import records

    for app_id in app_ids:
        records.upsert_app(rt.db, app_id, options={}, exposure="internal", auth_mode="none")
        records.mark_installed(rt.db, app_id, 1)


def test_ensure_all_creates_hull_pve_once_an_installed_app_declares_it(prt):
    stack_net.ensure_all(prt, lambda *_: None)
    assert prt.docker.network_inspect(PVE_NET) is None  # nothing installed declares it
    _installed(prt, "prometheus")
    out = stack_net.ensure_all(prt, lambda *_: None)
    assert out["pve"] == PVE_NET and linknet.is_ours(prt.docker.network_inspect(PVE_NET), "pve")
    assert stack_net.ensure_all(prt, lambda *_: None)["pve"] == PVE_NET  # idempotent


def test_ensure_all_refuses_an_unmanaged_hull_pve(prt):
    _installed(prt, "pve-exporter")
    prt.docker.network_create(PVE_NET, driver="bridge", enable_ipv6=False, ipam=[{"subnet": "10.88.9.0/24"}], labels={})
    with pytest.raises(link_net.LinkNetworkConflict):
        stack_net.ensure_all(prt, lambda *_: None)
