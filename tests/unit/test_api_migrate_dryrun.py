"""WP-16 part b2: the ``/api/migrate`` routes and the ``migrate.dryrun`` job."""

from __future__ import annotations

import builtins
import io
import json
import os
from dataclasses import replace
from pathlib import Path

import pytest
from _api_helpers import make_api
from _auth_helpers import Browser, setup_admin
from v1_fixture import build_v1

from stackhull.docker.fake import FakeDocker
from stackhull.migrate import jobs as migrate_jobs

ROUTES = [("POST", "/api/migrate/dry-run"), ("GET", "/api/migrate/dry-run/latest"),
          ("GET", "/api/migrate/dry-run/some-id"), ("GET", "/api/migrate/v1")]  # fmt: skip


@pytest.fixture
def api(cli, cheap_hash):
    return make_api(cli)


@pytest.fixture
def v1(api, tmp_path, monkeypatch):
    fx = build_v1(tmp_path, extras=True)
    api.rt.docker = fx.docker
    monkeypatch.setattr(migrate_jobs, "make_host_env", lambda: fx.env)
    return fx


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_no_session_is_401(api, method, path):
    r = api.client(token=False).request(method, path)
    assert r.status_code == 401 and r.json()["code"] == "unauthorized"


def test_a_post_without_csrf_is_403(api):
    setup_admin(api)
    b = Browser(api)
    assert b.login().status_code == 200
    r = b.request("POST", "/api/migrate/dry-run", csrf=False)
    assert r.status_code == 403 and r.json()["code"] == "csrf_failed"
    assert b.post("/api/migrate/dry-run").status_code == 202


def test_post_returns_202_and_a_second_while_queued_is_409(api, v1):
    c = api.client()
    first = c.post("/api/migrate/dry-run")
    assert first.status_code == 202 and first.json()["job_id"] > 0
    assert first.headers["location"] == f"/api/jobs/{first.json()['job_id']}"
    again = c.post("/api/migrate/dry-run")
    assert again.status_code == 409 and again.json()["code"] == "dryrun_running"
    assert [j.kind for j in api.rt.runner.list(status="queued")] == ["migrate.dryrun"]


def test_latest_and_get_are_404_before_any_report(api):
    c = api.client()
    for path in ("/api/migrate/dry-run/latest", "/api/migrate/dry-run/nope"):
        r = c.get(path)
        assert r.status_code == 404 and r.json()["code"] == "not_found"


def test_the_job_stores_a_report_the_routes_return(api, v1):
    job = api.rt.runner.run_inline("migrate.dryrun", {}, actor="operator")
    assert job.status == "succeeded"
    c = api.client()
    latest = c.get("/api/migrate/dry-run/latest")
    assert latest.status_code == 200
    body = latest.json()
    assert body["stored"] is True and len(body["sections"]) == 10 and body["plan_hash"]
    assert c.get(f"/api/migrate/dry-run/{body['id']}").json() == body
    row = api.rt.db.connection().execute("SELECT source, blocker_count FROM migrate_reports").fetchone()
    assert (row["source"], row["blocker_count"]) == ("job", len(body["blockers"]))
    # a finished job frees the slot
    assert c.post("/api/migrate/dry-run").status_code == 202


def test_the_job_log_holds_names_and_counts_only(api, v1):
    job = api.rt.runner.run_inline("migrate.dryrun", {}, actor="operator")
    lines, _ = api.rt.runner.read_log(job.id)
    text = "\n".join(lines)
    assert "section 1 " in text and "blockers" in text
    for canary in v1.canaries.all:
        assert canary not in text


def test_no_v1_install_fails_the_job_and_stores_nothing(api, tmp_path, monkeypatch):
    fx = build_v1(tmp_path, containers=False)
    fx.state_path.unlink()
    api.rt.docker = fx.docker
    monkeypatch.setattr(migrate_jobs, "make_host_env", lambda: fx.env)
    job = api.rt.runner.run_inline("migrate.dryrun", {}, actor="operator")
    assert job.status == "failed" and "no v1 install found" in job.error
    assert api.client().get("/api/migrate/dry-run/latest").status_code == 404


def test_the_detector_route(api, v1):
    body = api.client().get("/api/migrate/v1").json()
    assert body["detected"] is True and isinstance(body["units"], list)
    assert set(body) == {"detected", "retired", "version", "units", "install_layout"}
    assert body["retired"] is False


def test_the_detector_route_on_a_clean_host(api, tmp_path, monkeypatch):
    fx = build_v1(tmp_path, containers=False)
    clean = replace(fx.env, run=lambda *a, **k: None, home=tmp_path / "nohome")
    api.rt.docker = FakeDocker()
    monkeypatch.setattr(migrate_jobs, "make_host_env", lambda: clean)
    body = api.client().get("/api/migrate/v1").json()
    assert body["detected"] is False and body["units"] == []
    assert body["retired"] is False


@pytest.fixture
def retired(api, tmp_path, monkeypatch):
    """Only the leftover state file of a finished migration: no containers, no update unit, a finalized ledger."""
    fx = build_v1(tmp_path, containers=False)
    fx.outputs.clear()
    fx.outputs["systemctl cat cognitivesystems-update.service"] = (1, "")
    run = api.rt.paths.root / "migration" / "20260101T000000Z-aaaa"
    run.mkdir(parents=True)
    ledger = {"version": 1, "run_id": run.name, "state": "finalized",
              "facts": {"finalize": {"state_root": str(fx.state_path.parent)}}}  # fmt: skip
    (run / "ledger.json").write_text(json.dumps(ledger), encoding="utf-8")
    api.rt.docker = fx.docker
    monkeypatch.setattr(migrate_jobs, "make_host_env", lambda: fx.env)
    return fx


def _forbid_state_file(monkeypatch, state_path):
    target = os.path.normcase(os.path.abspath(state_path))

    def hits(p):
        try:
            return os.path.normcase(os.path.abspath(os.fspath(p))) == target
        except TypeError:
            return False

    def wrap(real):
        def guarded(p, *a, **k):
            if hits(p):
                raise AssertionError("the v1 state file was opened")
            return real(p, *a, **k)

        return guarded

    def wrap_method(real):
        def guarded(self, *a, **k):
            if hits(self):
                raise AssertionError("the v1 state file was read")
            return real(self, *a, **k)

        return guarded

    for mod, name in ((builtins, "open"), (io, "open"), (os, "open")):
        monkeypatch.setattr(mod, name, wrap(getattr(mod, name)))
    for name in ("read_text", "read_bytes", "open"):
        monkeypatch.setattr(Path, name, wrap_method(getattr(Path, name)))


def test_a_retired_v1_is_not_detected_and_the_state_file_is_not_read(api, retired, monkeypatch):
    client = api.client()
    _forbid_state_file(monkeypatch, retired.state_path)
    body = client.get("/api/migrate/v1").json()
    assert body == {"detected": False, "retired": True, "version": None, "units": [], "install_layout": {}}
    assert str(retired.state_path.parent) not in json.dumps(body)


def test_the_dry_run_job_refuses_a_retired_v1_without_reading_the_state_file(api, retired, monkeypatch):
    _forbid_state_file(monkeypatch, retired.state_path)
    job = api.rt.runner.run_inline("migrate.dryrun", {}, actor="operator")
    assert job.status == "failed" and "already migrated" in job.error
    assert api.client().get("/api/migrate/dry-run/latest").status_code == 404


def test_apply_refuses_a_new_run_on_a_retired_v1_with_409(api, retired, monkeypatch):
    from datetime import UTC, datetime

    from stackhull.migrate.reports import store_report
    from stackhull.migrate.steps.s00_preconditions import PHRASE

    rep = {"id": "fresh", "generated_at": datetime.now(UTC).isoformat(), "v1_version": "0.9.0", "plan_hash": "h",
           "blockers": [], "plan": {}, "sections": []}  # fmt: skip
    store_report(api.rt.db, rep, "cli")
    _forbid_state_file(monkeypatch, retired.state_path)
    r = api.client().post("/api/migrate/apply", json={"confirm": PHRASE})
    assert r.status_code == 409 and "already migrated" in r.json()["message"]
    assert not api.rt.runner.list(status="queued")


def test_run_apply_refuses_a_new_run_on_a_retired_v1_without_reading_the_state_file(api, retired, monkeypatch):
    from stackhull.migrate import apply as migrate_apply

    _forbid_state_file(monkeypatch, retired.state_path)
    with pytest.raises(migrate_apply.ApplyRefused) as exc:
        migrate_apply.run_apply(api.rt, None, {"id": "fresh"}, host=retired.env)
    assert exc.value.code == "already_migrated"
