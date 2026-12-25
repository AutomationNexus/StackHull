"""An installed app whose definition a release retired (the 1.x pve-exporter) can still be removed."""

from __future__ import annotations

import shutil
from types import SimpleNamespace

import pytest
from _lifecycle_helpers import StubCtx, serve

from stackhull.api.routers import apps as apps_router
from stackhull.apps.registry import Registry
from stackhull.core import runtime_state
from stackhull.docker.controller import MANAGED_LABEL
from stackhull.lifecycle import drift, records, rotate
from stackhull.lifecycle.install import install_app
from stackhull.lifecycle.remove import remove_app, remove_preview

APP = "pve-exporter"


@pytest.fixture
def rt(life, tmp_path):
    srv, port = serve()
    runtime = life.build(**{APP: {"port": port}})
    install_app(StubCtx(runtime), APP)
    runtime.secrets.set(f"{APP}.api_token", "t" * 32, kind="token", owner_app=APP)  # its Proxmox API token
    runtime.docker.network_create("hull-pve", driver="bridge", enable_ipv6=False, ipam=[],
                                  labels={MANAGED_LABEL: "true"})  # fmt: skip
    shutil.rmtree(tmp_path / "apps" / APP)  # the release that retired it no longer ships it
    runtime.registry = Registry.load(tmp_path / "apps")
    yield runtime
    srv.shutdown()


def _doctor(rt):
    return drift.check_apps_definition_missing(SimpleNamespace(db=rt.db, registry=rt.registry))


def test_a_retired_app_is_removed_with_its_secrets_and_the_retired_network(rt):
    found = _doctor(rt)
    assert (found.status, found.data["retired"]) == ("warn", [APP])  # retired for good: removing it is the advice
    assert "hull remove pve-exporter" in found.hint and "pack" not in found.hint
    assert [m.name for m in rt.secrets.list() if m.owner_app == APP]
    apps_router._removable(rt, APP)  # the API accepts it (no 404) and nothing blocks it
    assert apps_router._blockers(rt, APP) == []
    assert any("no definition" in line for line in remove_preview(rt, APP))
    remove_app(StubCtx(rt), APP)
    assert APP not in records.installed_apps(rt.db)
    assert not (rt.paths.stacks / APP).exists()
    assert not rt.docker.list_containers({"com.docker.compose.project": f"hull-{APP}"})
    assert [m.name for m in rt.secrets.list() if m.owner_app == APP] == []
    assert "hull-pve" not in rt.docker.networks
    assert _doctor(rt) is None


def test_removing_a_retired_app_forgets_its_rotation_marks_and_no_other_apps(rt):
    rotate._mark(StubCtx(rt), APP, "api_token")
    rotate._mark(StubCtx(rt), f"{APP}-two", "api_token")  # its id starts with the removed app's
    remove_app(StubCtx(rt), APP)
    assert runtime_state.keys(rt.db, rotate.MARK) == [f"{rotate.MARK}{APP}-two:api_token"]


def test_an_unknown_app_that_was_never_installed_is_still_a_404(rt):
    with pytest.raises(Exception, match="unknown app"):
        apps_router._removable(rt, "never-was")


def test_any_other_app_with_no_definition_still_fails(monkeypatch):
    monkeypatch.setattr(drift.records, "installed_apps", lambda _db: [APP, "custom"])
    found = drift.check_apps_definition_missing(SimpleNamespace(db=object(), registry=SimpleNamespace(all=list)))
    assert found.status == "fail" and found.data["apps"] == [APP, "custom"] and "pack" in found.hint
