"""``backup_stale``: one message each time the panel's stale-backup item appears (test clock, no waiting)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from stackhull import notify
from stackhull.core.db import Database
from stackhull.notify import events, stale_backup, sweep

START = datetime(2026, 1, 10, 3, 0, tzinfo=UTC)


class World:
    def __init__(self, state_dir):
        self.db = Database(state_dir.db)
        self.db.migrate()
        self.backups = SimpleNamespace(schedule="daily")
        self.rt = SimpleNamespace(db=self.db, settings=SimpleNamespace(backups=self.backups))
        self.now, self.n = START, 0

    def set(self, status, scope="all"):
        """Record a set that starts now; return its id."""
        self.n += 1
        with self.db.transaction() as c:
            c.execute("INSERT INTO backups(id, ts, scope, path, status) VALUES (?,?,?,?,?)",
                      (f"b{self.n}", self.now.isoformat(), scope, "p", status))  # fmt: skip
        return f"b{self.n}"

    def finish(self, set_id, status):
        with self.db.transaction() as c:
            c.execute("UPDATE backups SET status = ? WHERE id = ?", (status, set_id))

    def hours(self, n):
        """Let ``n`` hours pass with a check in each; return how many messages were sent."""
        sent = 0
        for _ in range(n):
            self.now += timedelta(hours=1)
            sent += stale_backup.check(self.rt, self.now)
        return sent


@pytest.fixture
def w(state_dir):
    world = World(state_dir)
    yield world
    world.db.close()


@pytest.fixture
def sunk(monkeypatch):
    got = []
    monkeypatch.setattr(notify, "SINKS", [lambda event, data: got.append((event, data))])
    return got


def test_no_set_in_48_hours_sends_exactly_one_message(w, sunk):
    w.set("ok")
    assert w.hours(48) == 0 and sunk == []
    assert w.hours(1) == 1
    assert w.hours(24 * 10) == 0  # still stale days later, nothing is kept in memory: a restart changes nothing
    assert [e for e, _ in sunk] == ["backup_stale"]


def test_it_is_sent_again_only_after_a_good_set_and_a_new_occurrence(w, sunk):
    w.set("ok")
    assert w.hours(60) == 1
    w.set("ok", scope="sonarr")  # one app's snapshot is not a backup
    assert w.hours(5) == 0
    w.set("ok")
    assert w.hours(48) == 0
    assert w.hours(30) == 1
    first, second = (data for _, data in sunk)
    assert events.dedup_key("backup_stale", events.payload("backup_stale", first)) != events.dedup_key(
        "backup_stale", events.payload("backup_stale", second))  # fmt: skip


def test_a_new_run_that_fails_again_is_the_same_occurrence(w, sunk):
    w.set("ok")
    w.now += timedelta(hours=1)
    w.set("failed")
    assert w.hours(1) == 1
    again = w.set("incomplete")  # running: the panel hides the item for a while
    assert w.hours(1) == 0
    w.finish(again, "failed")
    assert w.hours(3) == 0 and len(sunk) == 1


def test_no_schedule_or_no_set_yet_sends_nothing(w, sunk):
    assert w.hours(60) == 0  # a new install
    w.set("ok")
    w.backups.schedule = None
    assert w.hours(60) == 0 and sunk == []


def test_the_hourly_job_runs_the_check_and_survives_its_failure(w, monkeypatch):
    monkeypatch.setattr(sweep, "sweep", lambda rt, ctx=None: [])
    calls, lines = [], []

    def broken(rt):
        calls.append(rt)
        raise RuntimeError("no such table")

    monkeypatch.setattr(stale_backup, "check", broken)
    sweep._job(SimpleNamespace(runtime=w.rt, log=lines.append), {})
    assert calls == [w.rt] and len(lines) == 1


def test_the_message_reads_as_a_sentence():
    msg = events.build("backup_stale", {"since": "2026-01-10T03:00:00+00:00"})
    assert msg.title == "Backups need attention" and "48 hours" in msg.body and "2026" not in msg.body
