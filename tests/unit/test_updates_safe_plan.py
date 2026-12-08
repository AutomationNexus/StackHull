"""Phase 4: the "apply all safe" preview and the ``versions_only`` bulk run behind ``--all --safe``."""

from __future__ import annotations

import json

import test_api_updates as base
from test_api_updates_versions import offer, put_row

from stackhull.updates import apply

api = base.api  # the fixture, shared


def params(rt, job_id):
    return json.loads(rt.db.connection().execute(
        "SELECT params_json FROM jobs WHERE id = ?", (job_id,)).fetchone()[0])


def major(rt, container="db"):
    with rt.db.transaction() as conn:
        conn.execute("UPDATE updates SET available_tag = '3.0.0', available_version = '3.0.0', bump = 'major'"
                     " WHERE app_id = 'a' AND container = ?", (container,))  # fmt: skip


def test_the_plan_lists_safe_version_offers_and_leaves_gated_ones(api):
    put_row(api.rt)
    offer(api.rt)
    put_row(api.rt, container="db", image="example.test/db")
    major(api.rt)
    plan = api.client().get("/api/updates/plan").json()
    assert [(e["app"], e["container"], e["current"], e["target"], e["bump"]) for e in plan["entries"]] == [
        ("a", "main", "1", "2.1.0", "minor")]  # fmt: skip
    assert [(g["app"], g["container"], g["reason"]) for g in plan["gated"]] == [("a", "db", "major")]
    assert set(plan) == {"entries", "gated", "health_timeout", "window"}


def test_a_digest_only_move_is_not_a_safe_offer(api):
    put_row(api.rt, available_digest="sha256:" + "22" * 32)
    assert api.client().get("/api/updates/plan").json()["entries"] == []


def test_a_held_offer_the_schedule_never_takes_is_gated_not_safe(api):
    put_row(api.rt)
    offer(api.rt, held_tag="2.1.0")
    plan = api.client().get("/api/updates/plan").json()
    assert plan["entries"] == []
    assert [g["reason"] for g in plan["gated"]] == ["held"]


def test_safe_apply_queues_versions_only_jobs(api):
    put_row(api.rt)
    offer(api.rt)
    r = api.client().post("/api/updates/apply", json={"all": True, "safe": True})
    assert r.status_code == 202 and len(r.json()["job_ids"]) == 1
    assert params(api.rt, r.json()["job_ids"][0])["versions_only"] is True
    assert [j.kind for j in api.rt.runner.list(status="queued")] == [apply.KIND]


def test_safe_needs_all_and_not_one_app(api):
    put_row(api.rt)
    offer(api.rt)
    r = api.client().post("/api/updates/apply", json={"app": "a", "safe": True})
    assert r.status_code == 422


def test_safe_plan_is_read_only(api):
    put_row(api.rt)
    offer(api.rt)
    before = len(api.rt.runner.list())
    api.client().get("/api/updates/plan")
    assert len(api.rt.runner.list()) == before
