"""The install API's take_over_route / import options, the preview's route_takeovers and the undo route."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime, timedelta

import pytest
from _api_helpers import make_api

from stackhull.lifecycle import app_import, external_routes, records

URL = "https://192.0.2.1:8443"


@pytest.fixture
def api(cli, cheap_hash):
    return make_api(cli, apps={"web": {}})


def add_route(api, host="web"):
    external_routes.create_route(api.rt, host, URL, trigger=False)


def test_preview_lists_the_stored_routes_the_app_could_take(api):
    c = api.client()
    assert c.post("/api/apps/web/install/preview").json()["route_takeovers"] == []
    add_route(api)
    assert c.post("/api/apps/web/install/preview").json()["route_takeovers"] == ["web"]


def test_take_over_route_must_be_a_stored_route_the_app_serves(api):
    c = api.client()
    r = c.post("/api/apps/web/install", json={"take_over_route": "web"})
    assert r.status_code == 422 and r.json()["detail"]["errors"][0]["loc"][-1] == "take_over_route"
    add_route(api, "other")
    assert c.post("/api/apps/web/install", json={"take_over_route": "other"}).status_code == 422


def test_take_over_route_is_queued_with_the_job_params(api):
    add_route(api)
    r = api.client().post("/api/apps/web/install", json={"take_over_route": "web"})
    assert r.status_code == 202


def test_import_must_name_a_tar_in_the_imports_dir(api):
    c = api.client()
    r = c.post("/api/apps/web/install", json={"import": "../x.tar"})
    assert r.status_code == 422 and r.json()["detail"]["errors"][0]["loc"][-1] == "import"
    (app_import.imports_dir(api.rt.paths.root) / "a.tar").write_bytes(b"x")
    assert c.post("/api/apps/web/install", json={"import": "a.tar"}).status_code == 202


def test_undo_without_a_takeover_is_409(api):
    r = api.client().post("/api/apps/web/takeover/undo")
    assert r.status_code == 409 and "no route takeover" in r.json()["message"]


@pytest.mark.parametrize("bad", ["a\x00.tar", "a\nb.tar", "a\x7f.tar", "a\x85.tar"])
def test_a_control_character_in_import_is_422(api, bad):
    r = api.client().post("/api/apps/web/install", json={"import": bad})
    assert r.status_code == 422 and r.json()["detail"]["errors"][0]["loc"][-1] == "import"


def test_import_needs_recent_reauth_but_a_plain_install_does_not(api, monkeypatch):
    from stackhull.api import errors
    from stackhull.api.routers import apps

    def refuse(request):
        raise errors.ApiError(errors.ErrorCode.REAUTH_REQUIRED, "password confirmation required")

    monkeypatch.setattr(apps, "require_recent_reauth", refuse)
    (app_import.imports_dir(api.rt.paths.root) / "a.tar").write_bytes(b"x")
    c = api.client()
    r = c.post("/api/apps/web/install", json={"import": "a.tar"})
    assert r.status_code == 403 and r.json()["code"] == "reauth_required"
    assert c.post("/api/apps/web/install", json={}).status_code == 202


def test_take_over_route_accepts_the_full_name_routes_list_prints(api, monkeypatch):
    """``hull routes list`` shows ``<label>.<edge.domain>``; that form names the same route."""
    from stackhull.lifecycle import route_takeover

    monkeypatch.setattr(route_takeover, "_domain", lambda rt: "example.com")
    add_route(api)
    c = api.client()
    assert c.post("/api/apps/web/install", json={"take_over_route": "Web.example.com."}).status_code == 202


def test_normalize_host_strips_only_the_edge_domain(monkeypatch):
    from stackhull.lifecycle import route_takeover

    monkeypatch.setattr(route_takeover, "_domain", lambda rt: "example.com")
    assert route_takeover.normalize_host(None, "ccflare.example.com") == "ccflare"
    assert route_takeover.normalize_host(None, "ccflare") == "ccflare"
    assert route_takeover.normalize_host(None, "a.b.example.com") == "a.b.example.com"
    assert route_takeover.normalize_host(None, "ccflare.example.org") == "ccflare.example.org"
    monkeypatch.setattr(route_takeover, "_domain", lambda rt: "")
    assert route_takeover.normalize_host(None, "ccflare.example.com") == "ccflare.example.com"


# -- what the panel can say before it offers the undo ------------------------------------------------------------


def take(api, *, days=0, installed=True, auth="sso"):
    """Store an open takeover of ``web`` taken ``days`` ago, as a finished install leaves it."""
    external_routes.create_route(api.rt, "web", URL, auth=auth, trigger=False)
    row = json.dumps(asdict(external_routes.get_route(api.rt.db, "web")))
    external_routes.delete_route(api.rt, "web", trigger=False)
    at = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds").replace("+00:00", "Z")
    with api.rt.db.transaction() as conn:
        conn.execute("INSERT INTO external_route_takeovers (app, host, row_json, taken_at) VALUES ('web', 'web', ?, ?)",
                     (row, at))
    if installed:
        records.upsert_app(api.rt.db, "web", options={}, exposure="lan", auth_mode="none")
        records.mark_installed(api.rt.db, "web", 1)
    return at


def count(api):
    return api.rt.db.connection().execute("SELECT COUNT(*) FROM external_route_takeovers").fetchone()[0]


def state(api, app="web"):
    r = api.client().get(f"/api/apps/{app}/takeover")
    assert r.status_code == 200
    return r.json()


def test_takeover_state_needs_a_session_and_a_known_app(api):
    assert api.client(token=False).get("/api/apps/web/takeover").status_code == 401
    assert api.client().get("/api/apps/nope/takeover").status_code == 404


def test_takeover_state_without_one(api):
    assert state(api) == {"app": "web", "available": False, "host": None, "taken_at": None, "undo_until": None,
                          "refused_reason": None, "public": False}


def test_takeover_state_names_the_host_and_the_deadline_but_never_the_backend(api):
    at = take(api)
    r = api.client().get("/api/apps/web/takeover")
    got = r.json()
    assert (got["available"], got["host"], got["taken_at"], got["refused_reason"]) == (True, "web", at, None)
    assert datetime.fromisoformat(got["undo_until"]) - datetime.fromisoformat(at) == timedelta(days=7)
    assert "192.0.2.1" not in r.text
    assert api.client().post("/api/apps/web/takeover/undo").status_code == 202  # the undo agrees


def test_an_expired_takeover_is_not_offered_and_a_read_deletes_nothing(api):
    take(api, days=8)
    assert state(api)["available"] is False and state(api)["host"] is None
    assert count(api) == 1  # only a write prunes
    assert api.client().post("/api/apps/web/takeover/undo").status_code == 409


def test_an_open_takeover_of_an_app_that_never_got_installed_has_no_deadline(api):
    take(api, days=8, installed=False)  # the row holds the only copy of the route
    got = state(api)
    assert got["available"] is True and got["undo_until"] is None


def test_takeover_state_says_why_an_undo_would_be_refused(api, monkeypatch):
    from stackhull.lifecycle import route_takeover

    take(api)
    with api.rt.db.transaction() as conn:  # a route with the same host again (create_route would refuse it)
        conn.execute("INSERT INTO external_routes (host, backend_url, tls_verify, auth, enabled, source, created_at,"
                     " updated_at) VALUES ('web', 'http://192.0.2.99', 1, 'sso', 1, 'operator', 'x', 'x')")
    got = state(api)
    assert got["available"] is False and got["host"] == "web" and "now held by" in got["refused_reason"]
    assert api.client().post("/api/apps/web/takeover/undo").status_code == 409
    external_routes.delete_route(api.rt, "web", trigger=False)
    monkeypatch.setattr(route_takeover, "removal_blockers", lambda *a: ["other"])
    got = state(api)
    assert got["available"] is False and "required by: other" in got["refused_reason"]


def refused(api, words):
    """The state and the undo agree: not possible, for the same reason."""
    got = state(api)
    assert got["available"] is False and got["host"] == "web" and words in (got["refused_reason"] or "")
    r = api.client().post("/api/apps/web/takeover/undo")
    assert r.status_code == 409 and r.json()["message"] == got["refused_reason"]


def add_job(api, kind, *, app_id="web", status="queued", params=None):
    with api.rt.db.transaction() as conn:
        conn.execute("INSERT INTO jobs (kind, app_id, status, params_json, actor, created_at, log_path)"
                     " VALUES (?, ?, ?, ?, 'system', '2026-01-01T00:00:00Z', 'x')",
                     (kind, app_id, status, json.dumps(params or {})))


def test_a_host_a_group_holds_is_refused_before_the_app_is_removed(api, monkeypatch):
    take(api)
    monkeypatch.setattr(external_routes, "_held_by_group", lambda rt, host: "the group media")
    refused(api, "held by the group media")


@pytest.mark.parametrize(("auth", "status"), [("none", 403), ("sso", 202)])
def test_an_undo_that_makes_a_route_public_again_needs_recent_reauth(api, monkeypatch, auth, status):
    from stackhull.api import errors
    from stackhull.api.routers import apps

    def refuse(request):
        raise errors.ApiError(errors.ErrorCode.REAUTH_REQUIRED, "password confirmation required")

    monkeypatch.setattr(apps, "require_recent_reauth", refuse)
    take(api, auth=auth)
    assert state(api)["public"] is (auth == "none")  # the panel says so before it asks
    r = api.client().post("/api/apps/web/takeover/undo")
    assert r.status_code == status
    queued = api.rt.db.connection().execute("SELECT COUNT(*) FROM jobs WHERE kind = 'app.takeover_undo'").fetchone()[0]
    assert queued == (status == 202)
    if status == 403:
        assert r.json()["code"] == "reauth_required"


def test_the_undo_job_is_told_whether_the_app_was_installed(api):
    take(api, installed=False)
    assert api.client().post("/api/apps/web/takeover/undo").status_code == 202
    params = api.rt.db.connection().execute("SELECT params_json FROM jobs WHERE kind = 'app.takeover_undo'").fetchone()[0]
    assert json.loads(params) == {"app": "web", "installed": False}


def test_a_saved_route_that_is_no_longer_valid_is_refused(api, caplog):
    take(api)
    with api.rt.db.transaction() as conn:
        row = json.loads(conn.execute("SELECT row_json FROM external_route_takeovers").fetchone()[0])
        conn.execute("UPDATE external_route_takeovers SET row_json = ?", (json.dumps({**row, "auth": "bogus"}),))
    assert state(api)["refused_reason"] == "the saved route of the host 'web' is not valid any more"
    assert "not valid" not in caplog.text  # the panel reads the state often
    refused(api, "the saved route of the host 'web' is not valid any more")
    assert caplog.text.count("the saved external route web is not valid") == 1  # the undo logs the detail


def test_another_installed_app_on_the_host_is_seen_behind_the_leaving_one(cli, cheap_hash, monkeypatch):
    api = make_api(cli, apps={"web": {}, "zeta": {}})
    take(api)
    records.upsert_app(api.rt.db, "zeta", options={}, exposure="lan", auth_mode="none")
    records.mark_installed(api.rt.db, "zeta", 1)
    monkeypatch.setattr(external_routes, "manifest_hosts", lambda m: ["web"])
    refused(api, "zeta")


def test_an_app_others_need_is_refused_by_the_undo_too(api, monkeypatch):
    from stackhull.lifecycle import route_takeover

    take(api)
    monkeypatch.setattr(route_takeover, "removal_blockers", lambda *a: ["other"])
    refused(api, "required by: other")


def test_an_undo_is_refused_while_the_app_is_being_installed(api):
    """It would wait for the install and then remove the app that was just installed."""
    take(api, installed=False)
    assert api.client().post("/api/apps/web/install", json={}).status_code == 202
    refused(api, "an install or undo")


def test_an_install_that_may_bring_the_app_in_as_a_requirement_refuses_it(api):
    take(api, installed=False)
    add_job(api, "app.install", app_id="other", status="running")
    refused(api, "an install or undo")


def test_a_second_undo_is_refused_while_the_first_is_queued(api):
    take(api)
    assert api.client().post("/api/apps/web/takeover/undo").status_code == 202
    refused(api, "an install or undo")


@pytest.mark.parametrize("job", [
    {"kind": "app.update", "status": "running"},
    {"kind": "app.switch", "app_id": "other", "params": {"from": "web", "to": "other"}},
])  # fmt: skip
def test_any_job_that_changes_the_app_refuses_the_undo(api, job):
    take(api)
    add_job(api, **job)
    refused(api, job["kind"])


@pytest.mark.parametrize("job", [
    {"kind": "links.sync"}, {"kind": "app.install", "status": "failed"}, {"kind": "app.install", "app_id": "other"},
])  # fmt: skip
def test_a_link_sync_a_finished_job_or_another_apps_job_does_not_refuse_it(api, job):
    take(api)
    add_job(api, **job)
    assert state(api)["available"] is True
    assert api.client().post("/api/apps/web/takeover/undo").status_code == 202


def test_a_running_migration_is_the_reason_in_the_state_and_the_undo(api, monkeypatch):
    monkeypatch.setattr("stackhull.migrate.ledger.is_running", lambda *a, **k: True)
    assert state(api)["refused_reason"] is None  # nothing to undo stays nothing to undo
    take(api)
    refused(api, "a migration is running")


def test_a_waiting_job_with_unreadable_params_does_not_break_the_undo_state(api):
    take(api)
    add_job(api, "secret.rotate", app_id="other")
    with api.rt.db.transaction() as conn:
        conn.execute("UPDATE jobs SET params_json = '{\"secret\": ****}'")
    assert state(api)["available"] is True
    add_job(api, "app.redeploy")  # its own app_id still counts
    with api.rt.db.transaction() as conn:
        conn.execute("UPDATE jobs SET params_json = '{\"secret\": ****}'")
    refused(api, "a job of web (app.redeploy)")
