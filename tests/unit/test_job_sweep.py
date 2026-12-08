"""The restart sweep: stale rows become interrupted; rows a live process owns are left alone."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from _jobs_helpers import no_locks

from stackhull.core import jobs

SRC = str(Path(jobs.__file__).resolve().parents[2])
HOLD = (
    "import sys; sys.path.insert(0, sys.argv[1]);"
    "from stackhull.core.jobs import _take_file_lock;"
    "from pathlib import Path;"
    "fd = _take_file_lock(Path(sys.argv[2])); assert fd is not None;"
    "print('ready', flush=True); sys.stdin.readline()"
)


def insert(rt, job_id, status):
    rt.db.connection().execute(
        "INSERT INTO jobs(id, kind, status, created_at, actor, log_path) "
        "VALUES (?, 'x.y', ?, '2020-01-01T00:00:00Z', 'system', ?)",
        (job_id, status, f"jobs/{job_id}.log"),
    )


def hold_lock(path):
    """Start a child process holding a kernel lock on ``path`` until its stdin closes."""
    child = subprocess.Popen(
        [sys.executable, "-I", "-c", HOLD, SRC, str(path)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    assert child.stdout.readline().strip() == "ready"
    return child


def release(child):
    child.stdin.close()
    child.wait(10)


def test_sweep_marks_stale_rows_interrupted_and_returns_ids(runner, rt):
    insert(rt, 1, "running")
    insert(rt, 2, "queued")
    insert(rt, 3, "succeeded")
    assert runner.sweep() == [1, 2]
    got = {j.id: j.status for j in runner.list()}
    assert got == {1: "interrupted", 2: "interrupted", 3: "succeeded"}
    assert "interrupted: the manager restarted" in runner.read_log(1)[0][0]
    assert runner.sweep() == []


def test_start_returns_the_swept_ids(kinds, rt):
    insert(rt, 7, "running")
    r = jobs.JobRunner(rt)
    try:
        assert r.start() == [7]
    finally:
        r.stop(timeout=2)


def test_sweep_leaves_a_running_job_of_this_process(kinds, runner):
    import threading

    inside, go = threading.Event(), threading.Event()

    def fn(ctx, p):
        inside.set()
        go.wait(10)

    kinds.register_kind("t.live", fn, locks=no_locks)
    t = threading.Thread(target=lambda: runner.run_inline("t.live", {}, actor="system"))
    t.start()
    assert inside.wait(10)
    assert runner.sweep() == []
    go.set()
    t.join(10)
    assert runner.list()[0].status == "succeeded"


@pytest.mark.linux
def test_sweep_leaves_a_running_row_whose_lock_a_child_holds(runner, rt):
    insert(rt, 5, "running")
    child = hold_lock(rt.paths.jobs / "5.lock")
    try:
        assert runner.sweep() == []
        assert runner.get(5).status == "running"
    finally:
        release(child)
    assert runner.sweep() == [5]


def test_stop_of_an_unstarted_runner_leaves_queued_rows(runner, rt):
    insert(rt, 7, "queued")  # the daemon's queue, seen from a CLI runner
    runner.stop(timeout=1)
    assert runner.get(7).status == "queued"


@pytest.mark.linux
def test_sweep_leaves_queued_rows_while_a_child_holds_the_runner_lock(runner, rt):
    insert(rt, 6, "queued")
    child = hold_lock(rt.paths.jobs / "runner.lock")
    try:
        assert runner.sweep() == []
        assert runner.get(6).status == "queued"
    finally:
        release(child)
    assert runner.sweep() == [6]
