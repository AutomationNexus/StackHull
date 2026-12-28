"""The daily list sync of Mycelium: off by default, one request a day, and a clear reason when it does not work."""

from __future__ import annotations

import json
from urllib.parse import urlsplit

import pytest
from _links_helpers import LinkCtx
from fakes.mycelium import FakeMycelium

from stackhull.core import activity
from stackhull.core.checks import CheckContext
from stackhull.core.jobs import JobConflict
from stackhull.core.scheduler import Daily
from stackhull.lifecycle import hookctx, list_sync, records

SYNC = "/ui/api/mdblist/sync"
MDB_KEY = "fake-mdblist-key-1"


@pytest.fixture
def box(pilot, monkeypatch):
    """Mycelium with its account, an MDBList key, two lists and the setting on; today is a day that can be moved."""
    env = pilot("mycelium")
    env.app = FakeMycelium(env.dir("mycelium"))
    env.app.set_user("admin", env.key("mycelium", "admin_password"))
    env.app.set_lists(MDB_KEY, "11,12")
    env.day, env.logs, env.down, env.timeouts = "2027-01-01", [], False, {}

    def transport(method, url, headers, body, timeout):
        if env.down:
            raise ConnectionRefusedError("connection refused")
        path = urlsplit(url).path
        env.timeouts[path] = timeout
        return env.app.handle(method, path, headers, body)

    monkeypatch.setattr(hookctx, "_transport", transport)
    monkeypatch.setattr(list_sync, "_today", lambda: env.day)
    records.set_desired_state(env.rt.db, "mycelium", "running")
    switch(env, True)
    return env


def switch(env, on):
    rec = records.get_app(env.rt.db, "mycelium")
    records.upsert_app(env.rt.db, "mycelium", options={"settings": {} if on is None else {"list_sync": on}},
                       exposure=rec.exposure, auth_mode=rec.auth_mode)  # fmt: skip


def run(env):
    """Run the job once; return the error it ended with, or None."""
    ctx = LinkCtx(env.rt)
    try:
        list_sync._job(ctx, {})
    except RuntimeError as exc:
        return str(exc)
    finally:
        env.logs += ctx.lines
    return None


def syncs(env):
    return env.app.posts().count(SYNC)


def rows(env):
    return [r.detail for r in activity.list_recent(env.rt.db, 50, action="app.list_sync", target="mycelium")]


def doctor(env):
    rt = env.rt
    return list_sync.check_list_sync(CheckContext(rt.settings, rt.docker, rt.paths, 8080, None, db=rt.db))


def everything_written(env):
    log = [(r.action, r.detail) for r in activity.list_recent(env.rt.db, 200)]
    return f"{env.logs} {log} {doctor(env)} {(env.rt.paths.root / list_sync.STATE).read_text('utf-8')}"


class Runner:
    def __init__(self, live=False):
        self.sent, self.live = [], live

    def submit(self, kind, params, **kw):
        if self.live:
            raise JobConflict("still running")
        self.sent.append((kind, params, kw))
        return 7


@pytest.mark.parametrize("setting", [None, False, "true"])
def test_nothing_is_asked_and_no_job_is_queued_while_the_setting_is_off(box, setting):
    switch(box, setting)
    box.rt.runner = Runner()
    assert list_sync._tick(box.rt) is None and box.rt.runner.sent == []
    assert run(box) is None
    assert box.app.calls == [] and rows(box) == [] and doctor(box) is None
    assert not (box.rt.paths.root / list_sync.STATE).exists()


def test_a_removed_app_has_no_list_sync(box):
    records.mark_removed(box.rt.db, "mycelium")
    box.rt.runner = Runner()
    assert list_sync._tick(box.rt) is None and doctor(box) is None


def test_the_schedule_queues_one_job_a_day(box):
    entries = []

    class Scheduler:
        def register(self, *args):
            entries.append(args)

    list_sync.register_schedule(Scheduler())
    ((name, when, action),) = entries
    assert name == "app.list_sync" and isinstance(when, Daily)
    box.rt.runner = Runner()
    assert action(box.rt) == 7
    assert box.rt.runner.sent == [("app.list_sync", {}, {"app_id": "mycelium", "actor": "scheduler"})]
    box.rt.runner = Runner(live=True)
    assert action(box.rt) is None


def test_the_sync_is_asked_once_and_the_number_is_reported(box):
    assert "runs at about 06:10" in doctor(box).summary
    assert run(box) is None
    assert box.app.posts() == ["/login", SYNC]
    assert rows(box) == [{"ok": True, "added": 3}]
    assert doctor(box).status == "ok" and "added 3 new titles" in doctor(box).summary
    assert box.timeouts[SYNC] > 100  # Mycelium reads every list before it answers


def test_a_second_run_on_the_same_day_asks_nothing(box):
    run(box)
    box.app.calls.clear()
    assert run(box) is None  # a restart, or "run now": the day is on disk, nothing is kept in memory
    assert box.app.calls == [] and "already started today" in str(box.logs)
    box.day = "2027-01-02"
    run(box)
    assert syncs(box) == 1


def test_a_run_cut_off_halfway_is_not_repeated_that_day(box, monkeypatch):
    def killed(*_a, **_k):
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(list_sync, "run_phase", killed)
        with pytest.raises(KeyboardInterrupt):
            run(box)
    assert "did not finish" in doctor(box).summary
    assert "did not finish" in run(box) and syncs(box) == 0


def test_no_request_is_sent_when_the_day_cannot_be_written_down(box, monkeypatch):
    def full(*_a, **_k):
        raise OSError("no space left on device")

    monkeypatch.setattr(list_sync, "atomic_write", full)
    with pytest.raises(OSError, match="no space"):
        run(box)
    assert box.app.calls == []


@pytest.mark.parametrize("damaged", [b"", b'{"day": "2027-', b"[]", b"\xff\xfe"])
def test_a_damaged_record_never_allows_a_second_request_that_day(box, damaged):
    run(box)
    (box.rt.paths.root / list_sync.STATE).write_bytes(damaged)
    assert doctor(box).status == "warn" and "damaged" in doctor(box).summary
    assert "damaged" in run(box) and "damaged" in run(box) and syncs(box) == 1
    box.day = "2027-01-02"
    assert run(box) is None and syncs(box) == 2 and doctor(box).status == "ok"


def test_an_unreadable_record_stops_the_run_and_doctor_names_the_file(box, monkeypatch):
    def denied(*_a):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(list_sync, "_load", denied)
    with pytest.raises(PermissionError):
        run(box)
    assert box.app.calls == [] and list_sync.STATE in doctor(box).summary


@pytest.mark.parametrize("record", [{}, {"problem": "x"}, {"at": "2027-01-01"}])
def test_doctor_reads_a_record_with_missing_fields(box, record):
    (box.rt.paths.root / list_sync.STATE).write_text(json.dumps(record), "utf-8")
    assert doctor(box).status in ("ok", "warn")


@pytest.mark.parametrize(("answer", "why"), [
    ((500, b"boom"), f"Mycelium answered 500 on {SYNC}"),
    ((200, b"<h1>hello</h1>"), "is not the expected one"),
    ((200, b'{"ok": true}'), "is not the expected one"),
    (TimeoutError("timed out"), "gave no answer to the list sync"),
])  # fmt: skip
def test_a_failed_request_is_said_and_waits_for_the_next_day(box, answer, why):
    box.app.sync_answer = answer
    assert why in run(box)
    assert why in run(box) and syncs(box) == 1  # a run that succeeds would hide the failure
    ((detail),) = rows(box)
    assert detail["ok"] is False and why in detail["error"]
    assert doctor(box).status == "warn" and why in doctor(box).summary
    box.day, box.app.sync_answer = "2027-01-02", (200, b'{"ok": true, "added": 0}')
    assert run(box) is None
    assert doctor(box).status == "ok" and "refuses also gives 0" in doctor(box).hint


def test_a_refused_sign_in_is_said_and_tried_once_a_day(box):
    box.app.set_user("admin", "changed-in-mycelium")
    box.app.set_lists(MDB_KEY, "11")
    assert "refuses the password under Credentials" in run(box)
    run(box)
    assert box.app.posts() == ["/login"]
    assert "refuses the password" in doctor(box).summary


def stopped(env):
    records.set_desired_state(env.rt.db, "mycelium", "stopped")


def unreachable(env):
    env.down = True


@pytest.mark.parametrize(("spoil", "why"), [
    (stopped, "Mycelium is stopped"),
    (unreachable, "Mycelium does not answer"),
    (lambda env: env.app.set_lists("", "11"), "no MDBList key is set"),
    (lambda env: env.app.set_lists(MDB_KEY, ""), "no list is chosen"),
    (lambda env: env.app.db.unlink(), "missing or unreadable"),
])  # fmt: skip
def test_a_run_that_could_not_ask_says_why_once_and_leaves_the_day_free(box, monkeypatch, spoil, why):
    monkeypatch.setattr(hookctx.time, "sleep", lambda s: None)
    real = hookctx.Http.wait_ready
    monkeypatch.setattr(hookctx.Http, "wait_ready", lambda self, path="/", wait=0: real(self, path, 0))
    spoil(box)
    assert run(box) is None  # nothing broke: the job does not fail
    assert box.app.posts() == []
    run(box)
    ((detail),) = rows(box)  # once, not at every try
    assert detail["ok"] is False and why in detail["error"]
    assert doctor(box).status == "warn" and why in doctor(box).summary


def test_a_list_chosen_later_the_same_day_can_still_be_synced(box):
    box.app.set_lists("", "")
    run(box)
    box.app.set_lists(MDB_KEY, "11")
    assert run(box) is None and syncs(box) == 1


@pytest.mark.parametrize("answer", [(200, b'{"ok": true, "added": 3}'), (500, b"boom"), TimeoutError("timed out")])
def test_no_secret_is_written_anywhere(box, answer):
    box.app.sync_answer = answer
    error = run(box)
    text = f"{error} {everything_written(box)}"
    secrets = [MDB_KEY, box.key("mycelium", "admin_password"), *box.app.sessions, *(s["token"] for s in box.app.sessions.values())]
    assert len(secrets) > 4 and [s for s in secrets if s in text] == []


def test_the_record_holds_only_the_day_and_the_result(box):
    run(box)
    state = json.loads((box.rt.paths.root / list_sync.STATE).read_bytes())
    assert set(state) == {"day", "tried", "at", "added", "problem"} and state["day"] == "2027-01-01"
