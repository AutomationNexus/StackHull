"""``backup_stale``: one delivered message each time the panel's stale-backup item appears (test clock, no waiting)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from stackhull import notify
from stackhull.core.db import Database
from stackhull.core.secrets import SecretStore
from stackhull.notify import channels, dispatch, events, stale_backup, sweep
from stackhull.notify.transport import SendResult

START = datetime(2026, 1, 10, 3, 0, tzinfo=UTC)
TRIES = 1 + len(dispatch.RETRY_DELAYS)  # of one message that keeps failing


class World:
    """The real dispatcher on a test clock, with a stub sender: a channel in ``down`` answers with an error."""

    def __init__(self, state_dir, monkeypatch):
        self.db = Database(state_dir.db)
        self.db.migrate()
        self.monkeypatch, self.down = monkeypatch, set()
        self.tries, self.arrived = [], []  # channel ids, one per try and one per delivery
        self.backups = SimpleNamespace(schedule="daily")
        self.rt = SimpleNamespace(db=self.db, secrets=SecretStore(state_dir, self.db), settings=SimpleNamespace(
            backups=self.backups, edge=SimpleNamespace(domain="", panel_host="panel")))  # fmt: skip
        self.now, self.n = START, 0
        monkeypatch.setattr(dispatch, "SENDERS", {"ntfy": self})
        self.start()

    def start(self):
        """A manager start: queued messages and pending retries are gone."""
        self.d = dispatch.Dispatcher(self.rt, clock=lambda: self.now.timestamp(), threaded=False)
        self.monkeypatch.setattr(dispatch, "_current", self.d)
        self.monkeypatch.setattr(notify, "SINKS", [self.d.sink])

    def channel(self, cid="n1", subscribed=("backup_stale",)):
        channels.save(self.db, self.rt.secrets, cid, "ntfy", {"server": "https://ntfy.example.com"},
                      list(subscribed), secret_values={"topic": "hull-alerts"})  # fmt: skip

    def send(self, channel, secrets, message):
        self.tries.append(channel.id)
        if channel.id in self.down:
            return SendResult(False, "http", 500)
        self.arrived.append(channel.id)
        return SendResult(True)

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
        """Let ``n`` hours pass with a check in each; return how many messages arrived."""
        before = len(self.arrived)
        for _ in range(n):
            self.now += timedelta(hours=1)
            stale_backup.check(self.rt, self.now)
            self.d.step()
            for _ in range(11):
                self.now += timedelta(minutes=5)
                self.d.step()
            self.now -= timedelta(minutes=55)
        return len(self.arrived) - before


@pytest.fixture
def quiet(state_dir, monkeypatch):
    """A world without any channel."""
    world = World(state_dir, monkeypatch)
    yield world
    world.db.close()


@pytest.fixture
def w(quiet):
    quiet.channel()
    return quiet


def test_no_set_in_48_hours_sends_exactly_one_message(w):
    w.set("ok")
    assert w.hours(48) == 0
    assert w.hours(1) == 1
    w.start()  # delivered: a restart does not repeat it
    assert w.hours(24 * 30) == 0 and w.tries == ["n1"]


def test_it_is_sent_again_only_after_a_good_set_and_a_new_occurrence(w):
    w.set("ok")
    assert w.hours(60) == 1
    w.set("ok", scope="sonarr")  # one app's snapshot is not a backup
    assert w.hours(5) == 0
    w.set("ok")
    assert w.hours(48) == 0
    assert w.hours(30) == 1


def test_a_new_run_that_fails_again_is_the_same_occurrence(w):
    w.set("ok")
    w.now += timedelta(hours=1)
    w.set("failed")
    assert w.hours(1) == 1
    again = w.set("incomplete")  # running: the panel hides the item for a while
    assert w.hours(1) == 0
    w.finish(again, "failed")
    assert w.hours(30) == 0 and len(w.tries) == 1


def test_no_schedule_or_no_set_yet_sends_nothing(w):
    assert w.hours(60) == 0  # a new install
    w.set("ok")
    w.backups.schedule = None
    assert w.hours(60) == 0 and w.tries == []


def test_sets_that_never_finish_send_one_message(w):
    w.set("incomplete")
    assert w.hours(48) == 0
    w.set("incomplete")
    assert w.hours(24 * 5) == 1


def test_a_message_that_failed_for_good_arrives_after_the_channel_is_repaired(w):
    w.down.add("n1")
    w.set("ok")
    assert w.hours(48 + 12) == 0 and len(w.tries) == TRIES  # no second attempt on the same day
    w.down.clear()
    assert w.hours(24) == 1
    assert w.hours(24 * 30) == 0


def test_a_restart_during_the_tries_does_not_lose_the_message(w):
    w.down.add("n1")
    w.set("ok")
    assert w.hours(49) == 0 and 1 < len(w.tries) < TRIES
    w.start()
    w.down.clear()
    assert w.hours(25) == 1
    assert w.hours(24 * 30) == 0


def test_a_message_dropped_by_the_rate_limit_is_sent_a_day_later(w):
    w.set("ok")
    w.hours(48)
    flood = (w.now + timedelta(hours=1)).timestamp()
    w.d._sent["n1"] = dispatch.deque([flood] * dispatch.RATE_MAX)
    assert w.hours(20) == 0 and w.tries == []
    assert w.hours(10) == 1


def test_a_channel_that_gets_the_event_later_receives_the_message(quiet):
    w = quiet
    w.set("ok")
    assert w.hours(24 * 40) == 0  # far more checks than the limit of attempts
    w.channel("n1", ["cert_failed"])
    assert w.hours(5) == 0
    w.channel("n1", ["cert_failed", "backup_stale"])
    assert w.hours(1) == 1
    assert w.hours(24 * 5) == 0


def test_one_channel_that_delivers_is_enough(w):
    w.channel("n2")
    w.down.add("n1")
    w.set("ok")
    assert w.hours(24 * 10) == 1 and w.arrived == ["n2"]
    assert w.tries.count("n1") == TRIES


def test_a_dead_channel_gets_one_attempt_a_day_and_a_limited_number(w):
    w.down.add("n1")
    w.set("ok")
    w.hours(48 + 24 * 3)
    assert len(w.tries) == 3 * TRIES
    w.hours(24 * 60)
    assert len(w.tries) == stale_backup.MAX_SENDS * TRIES
    w.down.clear()
    w.set("ok")  # a new occurrence starts its own count
    assert w.hours(60) == 1


def test_a_late_delivery_for_an_earlier_occurrence_does_not_settle_the_new_one(w):
    w.down.add("n1")
    w.set("ok")
    w.hours(49)
    w.set("ok")
    w.now += timedelta(minutes=1)
    stale_backup.check(w.rt, w.now)  # solved
    w.set("failed")
    w.now += timedelta(minutes=1)
    assert stale_backup.check(w.rt, w.now)  # a new one
    stale_backup._outcome(w.rt, {"since": START.isoformat()}, "delivered")
    assert not stale_backup._load(w.rt)["delivered"]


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
