"""Prometheus's scrape link to a bundled app a release retired (the 1.x pve-exporter) is cleaned up, not stranded."""

from __future__ import annotations

import json
import shutil
from types import SimpleNamespace

import pytest
from _lifecycle_helpers import StubCtx, serve, write_app

from stackhull.apps.registry import Registry
from stackhull.lifecycle import observe_sync, records
from stackhull.lifecycle.install import install_app
from stackhull.lifecycle.remove import _remove_locks, remove_app
from stackhull.links import reconcile

APP, PROM = "pve-exporter", "prometheus"
REFS = [{"kind": "scrape", "id": APP, "name": "http://pve-exporter:9221/pve"}]


@pytest.fixture
def rt(life, tmp_path):
    srv, port = serve()
    runtime = life.build(**{APP: {"port": port}})
    install_app(StubCtx(runtime), APP)
    write_app(tmp_path / "apps", PROM)  # in the catalog; not installed, so nothing restarts it here
    shutil.rmtree(tmp_path / "apps" / APP)  # the release that retired it no longer ships it
    runtime.registry = Registry.load(tmp_path / "apps")
    yield runtime
    srv.shutdown()


def _link(rt, consumer=PROM, capability="metrics", status="ok"):
    with rt.db.transaction() as conn:
        conn.execute("INSERT INTO links (consumer, capability, provider, mode, status, managed_refs_json)"
                     " VALUES (?, ?, ?, 'auto', ?, ?)", (consumer, capability, APP, status, json.dumps(REFS)))  # fmt: skip
    return conn.execute("SELECT * FROM links WHERE consumer = ? AND provider = ?", (consumer, APP)).fetchone()


def _scrape(rt):
    root = rt.paths.stacks / PROM / "files"
    files = [root / rel for rel in observe_sync.scrape_files(APP)]
    for path in files:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
    (rt.paths.stacks / PROM / ".hook-files").write_text("scrape/other.yml\nscrape/pve-exporter.cred\n"
                                                        "scrape/pve-exporter.yml\n", encoding="utf-8")  # fmt: skip
    return files


def _rows(rt):
    return rt.db.connection().execute("SELECT consumer, provider, status FROM links").fetchall()


def test_removing_the_retired_app_clears_its_scrape_link_and_files(rt):
    _link(rt)
    files = _scrape(rt)
    ctx = StubCtx(rt)
    with ctx.locked(*_remove_locks({"app": APP}, rt)):  # the remove job's locks: Prometheus is a consumer of it
        remove_app(ctx, APP)
    assert APP not in records.installed_apps(rt.db)
    assert _rows(rt) == []  # not kept as an error that no unlink can clear
    assert not any(p.exists() for p in files)
    assert (rt.paths.stacks / PROM / ".hook-files").read_text(encoding="utf-8") == "scrape/other.yml\n"


def test_a_row_already_stranded_unlinks_once_the_app_is_gone(rt):
    remove_app(StubCtx(rt), APP)  # an earlier removal with no row yet; the row below is what 2.0.1 left behind
    row = _link(rt, status="error")
    files = _scrape(rt)
    assert reconcile.unlink(StubCtx(rt), row) is None  # no longer "the app left the catalog"
    assert not any(p.exists() for p in files)


def test_a_sync_drops_the_stranded_row_of_a_provider_that_is_not_installed(rt):
    remove_app(StubCtx(rt), APP)
    _link(rt, status="error")
    ctx = StubCtx(rt)
    reconcile._prune(ctx, [])
    assert _rows(rt) == []
    assert any("left the catalog and is not installed" in line for line in ctx.lines)


def test_any_other_link_of_an_app_that_left_the_catalog_still_needs_its_hook(rt, tmp_path):
    write_app(tmp_path / "apps", "grafana")  # a different consumer
    rt.registry = Registry.load(tmp_path / "apps")
    row = _link(rt, consumer="grafana")
    assert not reconcile.retired_scrape(rt, row)
    assert reconcile.unlink(StubCtx(rt), row) == reconcile.CATALOG_GONE


def test_a_retired_id_back_in_the_catalog_runs_its_own_hook(rt, tmp_path):
    write_app(tmp_path / "apps", APP)  # a pack ships it again
    rt.registry = Registry.load(tmp_path / "apps")
    assert not reconcile.retired_scrape(rt, _link(rt))


def _bare(tmp_path, installed):
    root = tmp_path / PROM / "files" / "scrape"
    root.mkdir(parents=True)
    for name in ("pve-exporter.yml", "pve-exporter.cred", "radarr.yml", "observe_old.yml"):
        (root / name).write_text("x", encoding="utf-8")
    return SimpleNamespace(paths=SimpleNamespace(stacks=tmp_path), db=SimpleNamespace(installed=installed))


@pytest.fixture
def installed(monkeypatch):
    monkeypatch.setattr(records, "installed_apps", lambda db: list(db.installed))


def test_the_observe_sync_counts_a_retired_apps_files_as_stale_only_once_it_is_gone(tmp_path, installed):
    gone = _bare(tmp_path / "a", [PROM])
    assert observe_sync._legacy_files(gone) == ["scrape/observe_old.yml", "scrape/pve-exporter.cred",
                                                "scrape/pve-exporter.yml"]  # fmt: skip
    still = _bare(tmp_path / "b", [PROM, APP])  # installed (its removal is still to come): its files stay
    assert observe_sync._legacy_files(still) == ["scrape/observe_old.yml"]


def test_dropping_the_files_restarts_an_installed_prometheus_once(tmp_path, installed, monkeypatch):
    asked = []
    monkeypatch.setattr(observe_sync, "request_retry", lambda: asked.append(1))
    rt = _bare(tmp_path, [PROM])
    assert observe_sync.drop_retired_scrape(rt, APP) is True
    assert asked == [1] and observe_sync._restart_pending(rt) is True
    assert observe_sync.drop_retired_scrape(rt, APP) is False  # nothing left: no second restart asked
    assert asked == [1]
    assert (tmp_path / PROM / "files" / "scrape" / "radarr.yml").exists()


def test_a_symlinked_scrape_file_is_never_followed(tmp_path, installed):
    rt = _bare(tmp_path, [])
    target = tmp_path / "elsewhere.yml"
    target.write_text("keep", encoding="utf-8")
    link = tmp_path / PROM / "files" / "scrape" / "pve-exporter.yml"
    link.unlink()
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("this host cannot create symlinks")
    observe_sync.drop_retired_scrape(rt, APP)
    assert link.is_symlink() and target.read_text(encoding="utf-8") == "keep"


@pytest.mark.parametrize("bad", ["", "../x", "a/b", "A", "x.yml", "-a", "a" * 65])
def test_a_provider_that_is_not_an_app_id_names_no_file(bad):
    with pytest.raises(ValueError):
        observe_sync.scrape_files(bad)
