"""The ``/api/packs`` routes: the loaded set, removal with REAUTH, and the 404/409 refusals."""

from __future__ import annotations

import os

import pytest
from _auth_helpers import Browser, freeze, setup_admin
from _lifecycle_helpers import write_app

from stackhull.apps import packs
from stackhull.lifecycle import records

BASE = "/api/packs"
PACK = "mypack"
APP = "papp"


@pytest.fixture(autouse=True)
def clean_modes(monkeypatch):
    """Windows reports every file group/other-writable, which the POSIX-only ownership walk refuses."""
    if os.name != "posix":
        monkeypatch.setattr(packs, "_chain", lambda *a, **k: None)
        monkeypatch.setattr(packs, "_tree", lambda *a, **k: None)


def make_pack(tmp_path):
    """Write a minimal pack directory under ``tmp_path``."""
    root = tmp_path / "src" / PACK
    write_app(root / "apps", APP)
    (root / "pack.yml").write_text(
        f"id: {PACK}\nname: My apps\nversion: 0.1.0\ndescription: Test pack.\napps: [{APP}]\n",
        encoding="utf-8",
    )
    return root


def install_pack(api, tmp_path):
    """Install and load the test pack into the runtime behind ``api``; return the loaded state."""
    root = api.rt.paths.packs
    root.mkdir(parents=True, exist_ok=True)
    reserved = {m.id for m in api.rt.registry.all() if api.rt.registry.source_of(m.id) != "pack"}
    packs.install(make_pack(tmp_path), root, reserved_ids=reserved)
    state = packs.load_packs(root, bundled_ids=reserved)
    api.rt.registry.set_packs(state.manifests, state.dirs)
    api.rt.packs = state
    return state


def activity(rt, action):
    return [dict(r) for r in rt.db.connection().execute("SELECT * FROM activity WHERE action = ?", (action,))]


def test_get_lists_the_loaded_packs(papi, tmp_path):
    state = install_pack(papi, tmp_path)
    r = papi.client().get(BASE)
    assert r.status_code == 200
    doc = r.json()
    assert doc["problems"] == []
    [info] = state.packs
    assert doc["packs"] == [{
        "id": PACK, "name": "My apps", "version": "0.1.0", "description": "Test pack.",
        "apps": [APP], "sha256": info.sha256, "path": str(info.path),
        "min_manager": None, "trusted": True,
    }]


def test_the_app_list_carries_a_pack_app_with_source_pack(papi, tmp_path):
    """A loaded pack must not break GET /api/apps: the 2026-12-07 gate answered it with a 500."""
    install_pack(papi, tmp_path)
    r = papi.client().get("/api/apps")
    assert r.status_code == 200
    [row] = [a for a in r.json()["apps"] if a["id"] == APP]
    assert row["source"] == "pack"


def test_delete_of_an_unknown_pack_is_404(papi):
    r = papi.client().delete(f"{BASE}/nope")
    assert (r.status_code, r.json()["code"]) == (404, "not_found")


def test_delete_is_409_while_an_app_from_the_pack_is_installed(papi, tmp_path):
    install_pack(papi, tmp_path)
    records.upsert_app(papi.rt.db, APP, options={}, exposure="lan", auth_mode="sso")
    records.mark_installed(papi.rt.db, APP, 1)
    r = papi.client().delete(f"{BASE}/{PACK}")
    assert (r.status_code, r.json()["code"]) == (409, "conflict")
    assert APP in r.json()["message"]
    assert (papi.rt.paths.packs / PACK).is_dir()
    assert [p.id for p in papi.rt.packs.packs] == [PACK]


def test_delete_is_409_while_a_cs_pack_change_holds_the_packs_lock(papi, tmp_path, monkeypatch):
    import threading

    from stackhull.api.routers import packs as router
    from stackhull.core import locks

    install_pack(papi, tmp_path)
    monkeypatch.setattr(router, "LOCK_WAIT_S", 0.2)
    held, release = threading.Event(), threading.Event()

    def holder():  # another thread stands in for the ``hull pack add --replace`` process
        with locks.acquire(packs.LOCK, timeout=1, owner="cli.pack_replace", paths=papi.rt.paths):
            held.set()
            release.wait(5)

    t = threading.Thread(target=holder)
    t.start()
    assert held.wait(2)
    try:
        r = papi.client().delete(f"{BASE}/{PACK}")
    finally:
        release.set()
        t.join()
    assert (r.status_code, r.json()["code"]) == (409, "conflict") and "pack change" in r.json()["message"]
    assert (papi.rt.paths.packs / PACK).is_dir()


def test_delete_removes_the_pack_from_disk_and_the_live_registry(papi, tmp_path):
    install_pack(papi, tmp_path)
    assert APP in {m.id for m in papi.rt.registry.all()}
    r = papi.client().delete(f"{BASE}/{PACK}")
    assert r.status_code == 204
    assert not (papi.rt.paths.packs / PACK).exists()
    assert [p.id for p in papi.rt.packs.packs] == []
    assert APP not in {m.id for m in papi.rt.registry.all()}
    [row] = activity(papi.rt, "app.pack_removed")
    assert row["target"] == PACK and row["actor"] == "operator"


@pytest.mark.usefixtures("cheap_hash")
def test_delete_needs_a_fresh_reauth(papi, tmp_path, monkeypatch):
    install_pack(papi, tmp_path)
    setup_admin(papi)
    clock = freeze(monkeypatch)
    b = Browser(papi)
    assert b.login().status_code == 200
    clock.advance(seconds=400)
    r = b.request("DELETE", f"{BASE}/{PACK}")
    assert (r.status_code, r.json()["code"]) == (403, "reauth_required")
    assert (papi.rt.paths.packs / PACK).is_dir()


def test_get_needs_a_session(papi):
    r = papi.client(token=False).get(BASE)
    assert r.status_code == 401


def test_delete_is_409_while_an_app_lock_is_held(papi, tmp_path, monkeypatch):
    import threading

    from stackhull.api.routers import packs as router
    from stackhull.core import locks

    install_pack(papi, tmp_path)
    monkeypatch.setattr(router, "LOCK_WAIT_S", 0.2)
    held, release = threading.Event(), threading.Event()

    def holder():  # an install job for an app of the pack holds ``app:<id>``
        with locks.acquire(f"app:{APP}", timeout=1, owner="job", paths=papi.rt.paths):
            held.set()
            release.wait(5)

    t = threading.Thread(target=holder)
    t.start()
    assert held.wait(2)
    try:
        r = papi.client().delete(f"{BASE}/{PACK}")
    finally:
        release.set()
        t.join()
    assert (r.status_code, r.json()["code"]) == (409, "conflict") and "try again" in r.json()["message"]
    assert (papi.rt.paths.packs / PACK).is_dir()


def test_the_registry_reload_runs_under_the_pack_and_app_locks(papi, tmp_path, monkeypatch):
    from stackhull.core import locks

    install_pack(papi, tmp_path)
    seen = []
    real = papi.rt.registry.set_packs

    def spy(manifests, dirs):
        seen.append(list(locks._held.names))
        return real(manifests, dirs)

    monkeypatch.setattr(papi.rt.registry, "set_packs", spy)
    assert papi.client().delete(f"{BASE}/{PACK}").status_code == 204
    assert seen == [["packs", f"app:{APP}"]]


def test_a_refused_reload_is_its_own_409(papi, tmp_path, monkeypatch):
    install_pack(papi, tmp_path)

    def refuse(*a, **k):
        raise packs.PackError("boom")

    monkeypatch.setattr(packs, "load_packs", refuse)
    r = papi.client().delete(f"{BASE}/{PACK}")
    assert (r.status_code, r.json()["code"]) == (409, "conflict")
    assert "was removed from disk but the live registry refused it (boom)" in r.json()["message"]
    assert not (papi.rt.paths.packs / PACK).exists()
