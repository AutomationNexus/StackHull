"""Queued system jobs survive a manager restart; operator jobs and incomplete rows are interrupted instead."""

from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime, timedelta

from _jobs_helpers import no_locks

from stackhull.core import jobs


def wait_for(cond, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def stamp(age_s: float = 0) -> str:
    return (datetime.now(UTC) - timedelta(seconds=age_s)).isoformat(timespec="seconds").replace("+00:00", "Z")


def row(rt, kind, *, params="{}", age_s=0, status="queued", actor="system", app_id=None):
    """Insert a job row the way a previous manager left it; return its id."""
    with rt.db.transaction() as c:
        cur = c.execute(
            "INSERT INTO jobs(kind, app_id, params_json, status, created_at, started_at, actor, log_path) "
            "VALUES (?,?,?,?,?,?,?,'')",
            (kind, app_id, params, status, stamp(age_s), stamp(age_s) if status == "running" else None, actor),
        )  # fmt: skip
        return int(cur.lastrowid)


def recorder(kinds, *names):
    """Register each kind with a body that records ``(kind, params)``; return the list."""
    ran: list[tuple[str, dict]] = []
    lock = threading.Lock()

    def make(name):
        def fn(ctx, p):
            with lock:
                ran.append((name, p))
        return fn

    for name in names:
        kinds.register_kind(name, make(name), locks=no_locks)
    return ran


def started(rt, **kw):
    r = jobs.JobRunner(rt, **kw)
    r.start()
    return r


def test_queued_system_job_runs_after_a_restart(kinds, rt):
    gate = threading.Event()
    kinds.register_kind("t.gate", lambda ctx, p: gate.wait(10), locks=no_locks)
    ran = recorder(kinds, "edge.apply")
    first = started(rt, workers=1, reserved=0)
    try:
        busy = first.submit("t.gate", {}, actor="operator")
        assert wait_for(lambda: first.get(busy).status == "running")
        job_id = first.submit("edge.apply", {"links": True}, actor="system")
        first.stop(timeout=0.3)  # the only worker is busy: the apply never started
    finally:
        gate.set()
    assert first.get(job_id).status == "queued"
    assert "kept for the next start" in "\n".join(first.read_log(job_id)[0])
    second = started(rt)
    try:
        assert wait_for(lambda: second.get(job_id).status == "succeeded")
        time.sleep(0.2)
    finally:
        second.stop(timeout=5)
    assert ran == [("edge.apply", {"links": True})]  # exactly once, with its params
    assert second.get(job_id).status == "succeeded"
    assert [j.id for j in second.list(kind="edge.apply")] == [job_id]  # replay inserts no row


def test_operator_job_is_not_replayed_after_a_restart(kinds, rt):
    """A replayable kind queued by the operator (a link switch) is interrupted: only the actor rules it out."""
    gate = threading.Event()
    kinds.register_kind("t.gate", lambda ctx, p: gate.wait(10), locks=no_locks)
    ran = recorder(kinds, "links.sync")
    assert "links.sync" in jobs.REQUEUE_KINDS
    first = started(rt, workers=1, reserved=0)
    try:
        busy = first.submit("t.gate", {}, actor="operator")
        assert wait_for(lambda: first.get(busy).status == "running")
        job_id = first.submit("links.sync", {"switch": {"provider": "b"}}, app_id="web", actor="operator")
        first.stop(timeout=0.3)
    finally:
        gate.set()
    assert first.get(job_id).status == "interrupted"
    second = started(rt)
    try:
        time.sleep(0.3)
    finally:
        second.stop(timeout=5)
    assert ran == []
    assert second.get(job_id).status == "interrupted"


def test_stop_interrupts_queued_rows_that_cannot_be_replayed(kinds, rt):
    recorder(kinds, "edge.apply", "edge.reconcile")
    r = started(rt, workers=0, reserved=0)  # the pool owns the queue but runs nothing, so the rows stay queued
    ok = row(rt, "edge.apply")
    masked = row(rt, "edge.apply", params='{"token": "****"}')
    broken = row(rt, "edge.reconcile", params="{not json")
    old = row(rt, "edge.apply", age_s=jobs.REQUEUE_MAX_AGE_S + 60)
    other = row(rt, "app.redeploy", params='{"app": "web"}', actor="operator")
    manual = row(rt, "cert.issue", params='{"force": true}', actor="operator")
    r.stop(timeout=0.1)
    got = {i: r.get(i).status for i in (ok, masked, broken, old, other, manual)}
    assert got == {ok: "queued", masked: "interrupted", broken: "interrupted", old: "interrupted",
                   other: "interrupted", manual: "interrupted"}  # fmt: skip


def test_start_interrupts_rows_that_cannot_be_replayed(kinds, rt):
    ran = recorder(kinds, "edge.apply", "edge.reconcile")
    ok = row(rt, "edge.apply", params='{"links": false}')
    masked = row(rt, "edge.apply", params='{"password": "****"}')
    broken = row(rt, "edge.reconcile", params="{not json")
    old = row(rt, "edge.reconcile", age_s=jobs.REQUEUE_MAX_AGE_S + 60)
    running = row(rt, "edge.reconcile", status="running")  # it may have half-applied
    r = started(rt)
    try:
        assert wait_for(lambda: r.get(ok).status == "succeeded")
        time.sleep(0.2)
    finally:
        r.stop(timeout=5)
    assert ran == [("edge.apply", {"links": False})]
    assert {i: r.get(i).status for i in (masked, broken, old, running)} == dict.fromkeys(
        (masked, broken, old, running), "interrupted")


def test_running_row_is_never_replayed(kinds, rt):
    ran = recorder(kinds, "edge.apply")
    job_id = row(rt, "edge.apply", status="running")
    r = started(rt)
    try:
        time.sleep(0.3)
    finally:
        r.stop(timeout=5)
    assert ran == []
    assert r.get(job_id).status == "interrupted"


def test_unregistered_kind_is_interrupted_at_start(kinds, rt):
    job_id = row(rt, "edge.apply")  # this process registers no kinds at all
    r = started(rt)
    r.stop(timeout=2)
    assert r.get(job_id).status == "interrupted"


def test_only_system_rows_are_replayed_into_the_low_lane(kinds, rt):
    recorder(kinds, "edge.apply", "update.check")
    low_s = row(rt, "edge.apply", actor="scheduler")
    low_y = row(rt, "edge.apply", actor="system")
    operator = row(rt, "update.check", actor="operator")  # a replayable kind, but an operator's decision
    r = jobs.JobRunner(rt, workers=0, reserved=0)  # no workers: the lanes stay as start() built them
    r.start()
    try:
        assert list(r._high) == [] and list(r._low) == [low_s, low_y]
        assert operator not in r._pending
        assert r.get(operator).status == "interrupted"
    finally:
        r.stop(timeout=1)


def test_replayed_rows_run_oldest_first(kinds, rt):
    ran = recorder(kinds, "edge.apply")
    ids = [row(rt, "edge.apply", params=json.dumps({"n": n}), age_s=60 - n) for n in range(3)]
    r = started(rt, workers=1, reserved=0)
    try:
        assert wait_for(lambda: all(r.get(i).status == "succeeded" for i in ids))
    finally:
        r.stop(timeout=5)
    assert [p["n"] for _, p in ran] == [0, 1, 2]


def test_sweep_by_a_process_without_the_pool_leaves_replayable_rows(kinds, runner, rt):
    keep = row(rt, "edge.apply")
    drop = row(rt, "app.redeploy", params='{"app": "web"}', actor="operator")
    stale = row(rt, "edge.apply", age_s=jobs.REQUEUE_MAX_AGE_S + 60)
    switch = row(rt, "links.sync", params='{"switch": {"provider": "b"}}', actor="operator")
    assert runner._runner_fd is None  # the CLI's inline runner, and the daemon before its pool starts
    assert runner.sweep() == [drop, stale, switch]
    assert runner.get(keep).status == "queued"


def test_replayable_checks_kind_actor_mask_json_and_age():
    now = datetime.now(UTC)

    def r(kind="edge.apply", params="{}", age_s=0.0, created=None, actor="system"):
        return {"kind": kind, "actor": actor, "params_json": params,
                "created_at": created or (now - timedelta(seconds=age_s)).isoformat()}  # fmt: skip

    assert jobs._replayable(r(), now)
    assert jobs._replayable(r(actor="scheduler"), now)
    assert jobs._replayable(r(params='{"links": true}'), now)
    assert not jobs._replayable(r(actor="operator"), now)
    assert not jobs._replayable(r(kind="links.sync", params='{"unlink": true}', actor="operator"), now)
    assert not jobs._replayable(r(kind="health.sweep"), now)  # its counts restart empty; the schedule runs it
    assert not jobs._replayable(r(kind="app.redeploy"), now)
    assert not jobs._replayable(r(params='{"key": "****"}'), now)
    assert not jobs._replayable(r(params="{bad"), now)
    assert not jobs._replayable(r(params="[]"), now)
    assert not jobs._replayable(r(params=None), now)
    assert not jobs._replayable(r(age_s=jobs.REQUEUE_MAX_AGE_S), now)
    assert not jobs._replayable(r(created="not a time"), now)
    assert not jobs._replayable(r(age_s=-120), now)  # a row from the future (a clock step) is not trusted
