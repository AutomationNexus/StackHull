"""Phase 5 recovery: ``POST /api/jobs/{id}/retry`` queues a fresh attempt of a failed retriable job."""

from __future__ import annotations

import json

import pytest
from _api_helpers import make_api
from _jobs_helpers import no_locks

from stackhull.core import jobs

KINDS = ("t.retry", "t.once", "t.single")


def _noop(ctx, params):
    """A handler that records what it was told to do, so the retry's params are visible."""
    ctx.log(f"ran {sorted(params.items())}")


@pytest.fixture
def api(cli, monkeypatch):
    jobs.register_kind("t.retry", _noop, locks=no_locks)
    jobs.register_kind("t.once", _noop, locks=no_locks)  # a one-shot stand-in: never in the allowlist
    jobs.register_kind("t.single", _noop, locks=no_locks, single_flight=True)
    monkeypatch.setattr(jobs, "RETRIABLE", jobs.RETRIABLE | {"t.retry", "t.single"})
    api = make_api(cli)
    yield api
    for k in KINDS:
        jobs._KINDS.pop(k, None)


def _finished(api, kind, status, params=None, app=None):
    job_id, _ = api.rt.runner._insert(kind, params or {}, app, "operator", "running")
    api.rt.runner._set_status(job_id, status, error="boom" if status == "failed" else None)
    return job_id


def test_retry_queues_a_fresh_operator_job_with_the_same_params(api):
    old = _finished(api, "t.retry", "failed", {"n": 1}, app="app-a")
    r = api.client().post(f"/api/jobs/{old}/retry")
    assert r.status_code == 202, r.text
    new = r.json()
    assert new["id"] != old and new["kind"] == "t.retry" and new["app_id"] == "app-a"
    assert new["actor"] == "operator" and new["error"] is None
    assert r.headers["Location"] == f"/api/jobs/{new['id']}"
    # the original stays exactly as it was: a retry adds history, it never rewrites it
    assert api.rt.runner.get(old).status == "failed"
    # queued for the pool with the stored params (no worker runs inside these tests)
    assert api.rt.runner.get(new["id"]).status == "queued"
    row = api.rt.db.connection().execute("SELECT params_json FROM jobs WHERE id = ?", (new["id"],)).fetchone()
    assert json.loads(row["params_json"]) == {"n": 1}


@pytest.mark.parametrize("status", ["succeeded", "queued", "running"])
def test_only_a_job_that_did_not_succeed_retries(api, status):
    job_id, _ = api.rt.runner._insert("t.retry", {}, None, "operator", status if status != "running" else "queued")
    if status == "running":
        api.rt.runner._set_status(job_id, "running")
    r = api.client().post(f"/api/jobs/{job_id}/retry")  # mid-flight or succeeded: nothing to retry
    assert r.status_code == 409 and r.json()["code"] == "not_retriable"


def test_a_one_shot_kind_never_retries(api):
    old = _finished(api, "t.once", "failed")
    r = api.client().post(f"/api/jobs/{old}/retry")
    assert r.status_code == 409 and r.json()["code"] == "not_retriable"
    assert "t.once" in r.json()["message"]


def test_a_single_flight_twin_queued_now_refuses(api):
    old = _finished(api, "t.single", "failed")
    api.rt.runner._insert("t.single", {}, None, "operator", "queued")
    r = api.client().post(f"/api/jobs/{old}/retry")
    assert r.status_code == 409 and r.json()["code"] == "job_conflict"


def test_unknown_job_is_404(api):
    r = api.client().post("/api/jobs/999999/retry")
    assert r.status_code == 404 and r.json()["code"] == "not_found"


def test_every_retriable_kind_is_a_registered_job_kind():
    """A typo in the recovery allowlist would be a dead entry nothing ever matches."""
    assert jobs.RETRIABLE <= set(jobs._KINDS)


@pytest.mark.parametrize("stored", ['{"a": "****"}', '{"secret": ****}', "{broken", "[1]"])
def test_masked_or_unreadable_params_refuse_and_queue_nothing(api, stored):
    old = _finished(api, "t.retry", "failed")
    with api.rt.db.transaction() as conn:
        conn.execute("UPDATE jobs SET params_json = ? WHERE id = ?", (stored, old))
    r = api.client().post(f"/api/jobs/{old}/retry")
    assert r.status_code == 409 and r.json()["code"] == "not_retriable"
    assert "repeat the action" in r.json()["message"]
    assert api.rt.db.connection().execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
    assert api.client().get("/api/jobs").status_code == 200
