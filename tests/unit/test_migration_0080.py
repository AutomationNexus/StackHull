"""0080_lifecycle.sql constraints, and the records module on top of it."""

from __future__ import annotations

import sqlite3

import pytest
from _jobs_helpers import write_app

from stackhull.apps.registry import Registry
from stackhull.core.db import Database, load_migrations
from stackhull.lifecycle import records as rec



def add_app(rt, app_id="web"):
    rec.upsert_app(rt.db, app_id, options={}, exposure="lan", auth_mode="sso")


def deployment(rt, status="pending", app_id="web", rev=None):
    return rec.insert_deployment(
        rt.db, app_id, rev=rev, status=status, image_refs={}, render_hash="h"
    )


def test_migration_is_applied_by_the_packaged_loader(state_dir):
    assert 80 in [m for m, _ in load_migrations()]
    db = Database(state_dir.db)
    assert 80 in db.migrate()
    names = {r[0] for r in db.connection().execute("SELECT name FROM sqlite_master")}
    assert {"apps", "deployments", "jobs"} <= names
    db.close()


def test_deployment_status_check(rt):
    add_app(rt)
    deployment(rt, "pending")
    with pytest.raises(sqlite3.IntegrityError):
        deployment(rt, "bogus")


def test_one_active_per_app_and_unique_rev(rt):
    add_app(rt)
    add_app(rt, "other")
    deployment(rt, "active")
    with pytest.raises(sqlite3.IntegrityError):
        deployment(rt, "active")
    deployment(rt, "active", app_id="other")  # another app may have one
    deployment(rt, "superseded")
    with pytest.raises(sqlite3.IntegrityError):
        deployment(rt, "failed", rev=1)  # (app_id, rev) is unique


def test_jobs_check_constraints_and_autoincrement(rt):
    conn = rt.db.connection()
    sql = (
        "INSERT INTO jobs(kind, status, created_at, actor, log_path) VALUES ('a.b', ?, 'x', ?, '')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql, ("done", "system"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql, ("queued", "root"))
    conn.execute(sql, ("queued", "system"))
    conn.execute("DELETE FROM jobs")
    cur = conn.execute(sql, ("queued", "system"))
    assert cur.lastrowid == 2


def test_apps_flags_are_checked(rt):
    with pytest.raises(sqlite3.IntegrityError):
        rt.db.connection().execute(
            "INSERT INTO apps(id, installed, created_at, updated_at) VALUES ('x', 2, 'a', 'a')"
        )


def test_records_install_cycle(rt):
    assert rec.get_app(rt.db, "web") is None
    rec.upsert_app(rt.db, "web", options={"a": 1}, exposure="lan", auth_mode="sso")
    app = rec.get_app(rt.db, "web")
    assert (app.installed, app.options, app.exposure, app.auto_update) == (False, {"a": 1}, "lan", True)
    d1 = deployment(rt)
    assert rec.next_rev(rt.db, "web") == 2
    rec.activate(rt.db, d1)
    rec.mark_installed(rt.db, "web", 3)
    assert rec.installed_apps(rt.db) == ["web"]
    d2 = deployment(rt)
    rec.activate(rt.db, d2)  # supersedes d1 in the same transaction
    assert rec.active_deployment(rt.db, "web").id == d2
    status = {r[0]: r[1] for r in rt.db.connection().execute("SELECT id, status FROM deployments")}
    assert status == {d1: "superseded", d2: "active"}
    d3 = deployment(rt)
    rec.fail(rt.db, d3)
    assert rec.active_deployment(rt.db, "web").id == d2  # a failure leaves the active one
    rec.upsert_app(rt.db, "web", options={}, exposure="domain", auth_mode="app")
    assert rec.get_app(rt.db, "web").installed is True  # upsert keeps installed
    rec.mark_removed(rt.db, "web")
    app = rec.get_app(rt.db, "web")
    assert (app.installed, app.manifest_version_installed, app.exposure) == (False, None, "domain")
    assert rec.active_deployment(rt.db, "web") is None
    with pytest.raises(KeyError):
        rec.mark_installed(rt.db, "ghost", 1)
    with pytest.raises(KeyError):
        rec.activate(rt.db, 9999)


def test_app_config_dirs_only_puid_apps_that_are_installed(rt, tmp_path):
    write_app(tmp_path, "lsioapp", runs_as="lsio")
    write_app(tmp_path, "uidapp", runs_as="uid")
    write_app(tmp_path, "imgapp", runs_as="image")
    write_app(tmp_path, "notinstalled", runs_as="lsio")
    registry = Registry.load(tmp_path)
    for a in ("lsioapp", "uidapp", "imgapp", "ghost"):
        add_app(rt, a)
        rec.mark_installed(rt.db, a, 1)
    assert rec.app_config_dirs(rt.db, registry) == ["lsioapp", "uidapp"]
