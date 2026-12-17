"""``net.stack_networks`` on a segmented host also checks ``hull-pve``, the link network with no stack row of its own."""

from __future__ import annotations

import pytest
from test_doctor_stack_nets import deployed, migrated, stack_doctor
from test_stack_net_lifecycle import APP

from stackhull.apps import linknet
from stackhull.lifecycle import link_net, options, records, stack_net

PVE_NET = linknet.docker_name("pve")
APPS = {"sonarr": ("arr", 8989, ""),
        "pve-exporter": ("observe", 9221, "    link_networks: [pve]\n    on_default_network: false\n")}  # fmt: skip


@pytest.fixture
def prt(life, tmp_path, monkeypatch):
    for app_id, (group, port, extra) in APPS.items():
        d = tmp_path / "apps" / app_id
        d.mkdir(parents=True)
        (d / "app.yml").write_text(APP.format(id=app_id, group=group, port=port, extra=extra), encoding="utf-8")
    monkeypatch.setattr(link_net, "_held", lambda: ("network",))
    rt = life.build()
    migrated(rt)
    deployed(rt, "sonarr", "arr")
    return rt


def install(rt, *networks, ensure=True):
    """Install the pve-exporter, let the reconcile create what it declares, and run its main on ``networks``."""
    records.upsert_app(rt.db, "pve-exporter", options={}, exposure="internal", auth_mode="none")
    records.mark_installed(rt.db, "pve-exporter", 1)
    if ensure:
        stack_net.ensure_all(rt, None)  # an installed app declares hull-pve: the reconcile creates it
    rt.docker.add_container("hull-pve-exporter", project="hull-pve-exporter", service="main", networks=list(networks))


def exporter(rt):
    """The pve-exporter as its render leaves it: on hull-pve only."""
    install(rt, PVE_NET)


def test_a_clean_hull_pve_is_reported_with_what_it_carries(prt):
    exporter(prt)
    res = stack_doctor(prt)
    assert res.status == "ok", res.summary
    assert f"{PVE_NET} carries only hull-pve-exporter" in res.summary


def test_a_stranger_on_hull_pve_fails(prt):
    exporter(prt)
    prt.docker.add_container("intruder", networks=[PVE_NET])
    res = stack_doctor(prt)
    assert res.status == "fail" and f"{PVE_NET} carries containers that are no member's: intruder" in res.summary
    assert res.hint == f"Disconnect them: docker network disconnect {PVE_NET} <container>"


def test_a_missing_hull_pve_fails_and_warns_while_its_members_await_a_redeploy(prt, monkeypatch):
    install(prt, ensure=False)  # installed, its network never made
    res = stack_doctor(prt)
    assert res.status == "fail" and f"{PVE_NET} is missing (pve-exporter need it)" in res.summary
    monkeypatch.setattr(options, "has_pending", lambda ctx, m: m.id == "pve-exporter")
    res = stack_doctor(prt)
    assert res.status == "warn" and "not redeployed since the update" in res.summary


def test_an_unmanaged_hull_pve_fails(prt):
    prt.docker.network_create(PVE_NET, driver="bridge", enable_ipv6=False, ipam=[{"subnet": "10.88.9.0/24"}], labels={})
    install(prt, PVE_NET, ensure=False)
    res = stack_doctor(prt)
    assert res.status == "fail" and f"a network named {PVE_NET} exists and is not managed" in res.summary


def test_a_member_off_hull_pve_fails(prt):
    install(prt)  # it runs, on no network at all
    res = stack_doctor(prt)
    assert res.status == "fail" and f"hull-pve-exporter is not on {PVE_NET}" in res.summary
