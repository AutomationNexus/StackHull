"""A self-update or a rollback that is cut off at any step: run again it ends as an uncut one would."""

from __future__ import annotations

import shutil
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

from stackhull import notify
from stackhull.core import activity
from stackhull.core.db import Database
from stackhull.core.paths import StatePaths, ensure_state_tree
from stackhull.lifecycle import attention
from stackhull.notify import events
from stackhull.updates import self_auto, self_interrupted, selfrollback
from stackhull.updates import selfupdate as su

TS, RTS = "20261023T100000Z", "20261024T100000Z"
OLD, NEW = "1.0.0", "1.1.0"
MIGRATION = 9990  # the one the new version brings


class Cut(BaseException):
    """The finisher's process is gone, as after a kill: no ``except Exception`` sees it."""


def sql(path, text, args=()):
    conn = sqlite3.connect(path)
    try:
        with conn:
            return conn.execute(text, args).fetchall()
    finally:
        conn.close()


def migrated(path) -> bool:
    return bool(sql(path, "SELECT 1 FROM schema_version WHERE version = ?", (MIGRATION,)))


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    path = tmp_path_factory.mktemp("template") / "hull.db"
    db = Database(path)
    db.migrate()
    db.close()
    sql(path, "CREATE TABLE note (text TEXT)")
    sql(path, "INSERT INTO note VALUES ('before the update')")
    return path


class Machine:
    """A host with both venvs: the service opens the database as the real one does, and any step can be the last.

    ``cut`` counts the points right after every step that changes something: between two of them nothing changes.
    """

    def __init__(self, root, template, monkeypatch, bad=()):
        self.root, self.bad = root, set(bad)
        self.opt = root / "opt"
        for v in (OLD, NEW):
            exe = self.opt / f"venv-{v}" / "bin" / "stackhull"
            exe.parent.mkdir(parents=True)
            exe.write_text("#!/bin/sh\n")
            exe.chmod(0o755)
        self.paths = StatePaths(root / "state")
        (root / "state").mkdir()
        ensure_state_tree(root / "state")
        shutil.copyfile(template, self.paths.db)
        self.current, self.running, self.t = OLD, OLD, 0.0
        self.cut, self.steps = None, []
        for name in ("copy_live_db", "_restore_db", "_save", "save_rollback"):
            monkeypatch.setattr(su, name, self.step(name, REAL[name]))
        monkeypatch.setattr(su, "_swap", self.step("_swap", lambda o, name: setattr(self, "current", name[5:])))
        monkeypatch.setattr(su, "installed_version", lambda o: self.current)
        self.systemd = SimpleNamespace(stop=self.step("stop", self.stop), start=self.step("start", self.start),
                                       is_active=lambda unit: self.running is not None)  # fmt: skip

    def step(self, name, real):
        def call(*a, **k):
            if self.cut is not None and len(self.steps) > self.cut:
                raise Cut(name)  # a dead process does nothing more, not even in a ``finally``
            out = real(*a, **k)
            self.point(f"after {name}")
            return out

        return call

    def point(self, name):
        self.steps.append(name)
        if self.cut is not None and len(self.steps) > self.cut:
            raise Cut(name)

    def stop(self, unit):
        self.running = None

    def start(self, unit):
        if self.running is not None:
            return
        if self.current == NEW and not migrated(self.paths.db):
            sql(self.paths.db, "INSERT INTO schema_version VALUES (?, '2026-01-01T00:00:00Z')", (MIGRATION,))
        if self.current == OLD and migrated(self.paths.db):
            return  # it refuses a database of a newer version
        self.running = self.current

    def health(self):
        self.point("health")
        if self.running is None or self.running in self.bad:
            return None
        return {"status": "ok", "version": self.running}

    def sleep(self, s):
        self.t += s

    def finish(self, ts):
        return su.finish(ts, paths=self.paths, opt=self.opt, health=self.health, systemd=self.systemd,
                         sleep=self.sleep, clock=lambda: self.t, wait=6, settle=0)  # fmt: skip

    def plan_update(self):
        REAL["_save"](self.paths, TS, **{"from": OLD, "to": NEW, "state": "pending", "had_db": True, "collected": False})
        return TS

    def plan_rollback(self):
        """The update ended ok and migrated the database; the user changed something since; now the way back."""
        REAL["copy_live_db"](self.paths, TS)
        REAL["_save"](self.paths, TS, **{"from": OLD, "to": NEW, "state": "ok", "had_db": True, "collected": True})
        self.current, self.running = NEW, None
        self.start("x")
        sql(self.paths.db, "INSERT INTO note VALUES ('after the update')")
        db = Database(self.paths.db)
        activity.record(db, actor="operator", action="settings.update", target="after the update")
        db.close()
        REAL["save_rollback"](self.paths, RTS, **{"from": NEW, "to": OLD, "state": "pending", "collected": False,
                                                  "update_ts": TS, "db_restore": True, "job_id": None})  # fmt: skip
        return RTS

    def record(self, ts):
        return next(d for d in su.all_results(self.paths) if d["ts"] == ts)

    def notes(self):
        return [r[0] for r in sql(self.paths.db, "SELECT text FROM note")]


REAL = {n: getattr(su, n) for n in ("copy_live_db", "_restore_db", "_save", "save_rollback")}


def every_cut(tmp_path, template, monkeypatch, kind, bad):
    """Yield ``(point, machine, ts)`` for a finisher cut off at each of its points, in order."""
    n = 0
    while True:
        m = Machine(tmp_path / str(n), template, monkeypatch, bad)
        ts = m.plan_update() if kind == "update" else m.plan_rollback()
        m.cut = n
        try:
            m.finish(ts)
        except Cut as cut:
            m.cut, m.steps = None, []
            yield str(cut), m, ts
            n += 1
        else:
            assert n > 8, "the finisher ended before it was cut often enough to prove anything"
            return


@pytest.mark.parametrize("kind, bad, state, runs", [
    ("update", (), "ok", NEW), ("update", (NEW,), "rolled_back", OLD),
    ("rollback", (), "ok", OLD), ("rollback", (OLD,), "rolled_back", NEW),
])  # fmt: skip
def test_a_finisher_that_is_started_again_ends_as_an_uncut_one(tmp_path, template, monkeypatch, kind, bad, state, runs):
    for point, m, ts in every_cut(tmp_path, template, monkeypatch, kind, bad):
        assert m.finish(ts) == state, point
        assert m.record(ts)["state"] == state, point
        assert (m.running, m.current) == (runs, runs), point
        assert migrated(m.paths.db) == (runs == NEW), point
        assert not migrated(su.db_backup(m.paths, TS)), point  # never copied again once the new version ran
        if kind == "rollback":
            kept = ["before the update"] if state == "ok" else ["before the update", "after the update"]
            assert m.notes() == kept, point
            assert migrated(su.db_backup(m.paths, RTS)), point  # the copy of the live database, not of the restored one


def test_an_update_nobody_cuts_takes_each_step_once(tmp_path, template, monkeypatch):
    """The normal way is the one it always was: stop, copy, switch, start."""
    m = Machine(tmp_path, template, monkeypatch)
    assert m.finish(m.plan_update()) == "ok"
    done = [s[6:] for s in m.steps if s.startswith("after ") and "save" not in s]
    assert done == ["stop", "copy_live_db", "_swap", "start"]
    assert "undoing" not in m.record(TS)


@pytest.mark.parametrize("state", su.TERMINAL)
def test_a_final_record_is_left_alone(tmp_path, template, monkeypatch, state):
    m = Machine(tmp_path, template, monkeypatch)
    ts = m.plan_update()
    REAL["_save"](m.paths, ts, state=state)
    before = su.result_file(m.paths, ts).read_bytes()
    assert m.finish(ts) == state and m.steps == [] and su.result_file(m.paths, ts).read_bytes() == before


def test_a_second_run_that_finds_the_lock_taken_does_not_close_the_record(tmp_path, template, monkeypatch):
    m = Machine(tmp_path, template, monkeypatch)
    ts = m.plan_update()

    def busy(*a, **k):
        raise su.LockBusy(su.LOCK)

    monkeypatch.setattr(su, "acquire", busy)
    REAL["_save"](m.paths, ts, state="running")
    assert m.finish(ts) == "running" and m.record(ts)["state"] == "running"
    REAL["_save"](m.paths, ts, state="pending")  # the first run: nothing was touched yet
    assert m.finish(ts) == "failed" and m.record(ts)["reason"] == "busy"


def test_a_rollback_started_again_after_something_changed_starts_the_service(tmp_path, template, monkeypatch):
    m = Machine(tmp_path, template, monkeypatch)
    ts = m.plan_rollback()
    REAL["save_rollback"](m.paths, ts, state="running")
    m.running = None  # the first run had stopped it
    monkeypatch.setattr(selfrollback, "finisher_refusal", lambda *a: ("busy", "busy: a job is queued or running"))
    assert m.finish(ts) == "failed" and m.running == NEW


# --- the server restarted: no finisher is left, the service comes up by itself ------------------------------------


class Units:
    """``systemctl show`` for the finisher's unit."""

    def __init__(self, state="inactive"):
        self.state, self.asked = state, []

    def show(self, unit, *props):
        self.asked.append(unit)
        if isinstance(self.state, Exception):
            raise self.state
        return {"ActiveState": self.state}


@pytest.fixture
def seen(monkeypatch):
    got = []
    monkeypatch.setattr(notify, "SINKS", [lambda name, data: got.append(name)])
    return got


@pytest.mark.parametrize("kind, bad", [("update", ()), ("update", (NEW,)), ("rollback", ()), ("rollback", (OLD,))])
def test_a_server_restart_at_any_step_leaves_a_running_service_and_a_closed_record(
        tmp_path, template, monkeypatch, seen, kind, bad):  # fmt: skip
    for point, m, ts in every_cut(tmp_path, template, monkeypatch, kind, bad):
        m.running = None
        m.start("boot")
        assert m.running == m.current, point  # the version the link names can open the database it finds
        to = m.record(ts)["to"]
        was_final, reported = m.record(ts)["state"] in su.TERMINAL, m.record(ts).get("collected")
        rt = SimpleNamespace(paths=m.paths, db=Database(m.paths.db))
        with monkeypatch.context() as mp:
            mp.setattr(su, "FINISHER_WAIT", 0)  # a plan that never got the lock is closed after five minutes
            assert self_interrupted.close_interrupted(rt, Units(), running=m.running) == (0 if was_final else 1), point
            su.collect_results(rt)
        rt.db.close()
        doc = m.record(ts)
        if not was_final:
            assert (doc["state"], doc["reason"]) == ("ok" if m.running == to else "failed", "interrupted"), point
            lost = kind == "rollback" and "after the update" not in m.notes() and m.running == NEW
            assert bool(doc.get("changes_in")) == lost == bool(doc.get("message")), point
        assert doc["collected"] and len(seen) == (0 if reported or (kind, doc["state"]) == ("rollback", "ok") else 1), point
        seen.clear()
        if kind == "update" and doc["state"] == "ok":
            assert not migrated(su.db_backup(m.paths, TS)), point  # the way back has the database of before


def running_record(m, **more):
    """A record as 2.5.0 writes it: it knows neither ``undoing`` nor ``live_saved``."""
    ts = m.plan_update()
    REAL["_save"](m.paths, ts, **{"state": "running", "auto": False, "finisher": 1.0, "swapped": True, **more})
    REAL["copy_live_db"](m.paths, ts)
    return ts


@pytest.mark.parametrize("state", ["active", "activating", "deactivating", "reloading", "", OSError("no systemd")])
def test_a_normal_update_is_left_alone_while_its_finisher_may_be_alive(tmp_path, template, monkeypatch, seen, state):
    m = Machine(tmp_path, template, monkeypatch)
    ts = running_record(m)
    units, before = Units(state), su.result_file(m.paths, ts).read_bytes()
    assert self_interrupted.close_interrupted(SimpleNamespace(paths=m.paths), units, running=NEW) == 0
    assert units.asked == [f"hull-selfupdate-{ts}.service"] and seen == []
    assert su.result_file(m.paths, ts).read_bytes() == before


def test_a_normal_update_is_left_alone_while_its_lock_is_held(tmp_path, template, monkeypatch):
    m = Machine(tmp_path, template, monkeypatch)
    ts = running_record(m)
    got = []

    def other():  # another thread, as another process would be
        got.append(self_interrupted.close_interrupted(SimpleNamespace(paths=m.paths), Units(), running=NEW))

    with su.acquire(su.LOCK, timeout=1, owner="finisher", paths=m.paths):
        t = threading.Thread(target=other)
        t.start()
        t.join(20)
    assert got == [0] and m.record(ts)["state"] == "running"
    other()  # the same call once the lock is free
    assert got == [0, 1]


def test_a_plan_that_just_began_and_a_finished_one_are_left_alone(tmp_path, template, monkeypatch):
    m = Machine(tmp_path, template, monkeypatch)
    ts = m.plan_update()
    rt, units = SimpleNamespace(paths=m.paths), Units()
    assert self_interrupted.close_interrupted(rt, units, running=OLD) == 0
    REAL["_save"](m.paths, ts, finisher=time.time())  # it waits for the lock the job still holds
    assert self_interrupted.close_interrupted(rt, units, running=OLD) == 0
    REAL["_save"](m.paths, ts, state="ok")
    assert self_interrupted.close_interrupted(rt, units, running=NEW) == 0 and units.asked == []


def test_an_update_cut_off_before_the_switch_does_not_count_against_the_release(tmp_path, template, monkeypatch):
    m = Machine(tmp_path, template, monkeypatch)
    ts = running_record(m)
    rt = SimpleNamespace(paths=m.paths)
    assert self_interrupted.close_interrupted(rt, Units(), running=OLD) == 1
    assert m.record(ts)["state"] == "failed" and self_auto.failed_before(m.paths, NEW) is None
    REAL["_save"](m.paths, ts, state="running", swapped=True, undoing="timeout")  # it ran and was given up
    assert self_interrupted.close_interrupted(rt, Units(), running=OLD) == 1
    assert "after its swap" in self_auto.failed_before(m.paths, NEW)


def test_a_rollback_cut_off_after_the_database_was_put_back_says_where_the_changes_are(tmp_path, template, monkeypatch):
    got = []
    monkeypatch.setattr(notify, "SINKS", [lambda name, data: got.append((name, data))])
    for point, m, ts in every_cut(tmp_path, template, monkeypatch, "rollback", ()):
        if point != "after _restore_db":
            continue
        m.running = None
        m.start("boot")
        for i in range(5):  # older copies: enough of them for the clean-up to remove some
            (m.paths.selfupdate / f"2026100{i + 1}T100000Z").mkdir()
        rt = SimpleNamespace(paths=m.paths, db=Database(m.paths.db))
        assert self_interrupted.close_interrupted(rt, Units(), running=NEW) == 1
        su.collect_results(rt)
        rows = activity.list_recent(rt.db, action="system.self_rollback")
        rt.db.close()
        where = f"selfupdate/{ts}/hull.db"
        assert where in rows[0].detail["message"] and "before the update" in rows[0].detail["message"]
        assert [name for name, _ in got] == ["job_failed"] and where in events.build(*got[0]).body
        assert attention._selfupdate_failed(SimpleNamespace(rt=rt))[0].detail == m.record(ts)["message"]
        assert not (m.paths.selfupdate / "20261001T100000Z").exists()  # the clean-up ran, and kept the only copy:
        assert sql(m.paths.selfupdate / ts / "hull.db", "SELECT text FROM note")[-1] == ("after the update",)
        return
    pytest.fail("the finisher was never cut off after the database was put back")


def test_the_only_copy_of_the_changes_survives_a_clock_that_was_set_back(tmp_path, template, monkeypatch):
    """Three folders look newer than the rollback's, and one record too. Later starts clean up again."""
    got = []
    monkeypatch.setattr(notify, "SINKS", [lambda name, data: got.append((name, data))])
    for point, m, ts in every_cut(tmp_path, template, monkeypatch, "rollback", ()):
        if point != "after _restore_db":
            continue
        m.running = None
        m.start("boot")
        for i in range(3):
            (m.paths.selfupdate / f"2027010{i + 1}T100000Z").mkdir()
        REAL["_save"](m.paths, "20270103T100000Z", **{"from": "0.9.0", "to": OLD, "state": "failed", "collected": True})
        rt = SimpleNamespace(paths=m.paths, db=Database(m.paths.db))
        assert self_interrupted.close_interrupted(rt, Units(), running=NEW) == 1
        assert [su.collect_results(rt) for _ in range(3)] == [1, 0, 0]
        rt.db.close()
        assert sql(m.paths.selfupdate / ts / "hull.db", "SELECT text FROM note")[-1] == ("after the update",)
        assert f"selfupdate/{ts}/hull.db" in events.build(*got[0]).body
        return
    pytest.fail("the finisher was never cut off after the database was put back")


@pytest.mark.parametrize("second", ["running", "ok"])
def test_only_the_newest_record_is_judged_by_the_version_that_runs(tmp_path, template, monkeypatch, seen, second):
    """The first try was cut off before its switch and its old version could not close it; the second one worked."""
    m = Machine(tmp_path, template, monkeypatch)
    first = running_record(m)
    REAL["_save"](m.paths, RTS, **{"from": OLD, "to": NEW, "state": second, "had_db": False, "finisher": 1.0})
    rt = SimpleNamespace(paths=m.paths, db=Database(m.paths.db))
    assert self_interrupted.close_interrupted(rt, Units(), running=NEW) == (2 if second == "running" else 1)
    su.collect_results(rt)
    rt.db.close()
    assert (m.record(first)["state"], m.record(first)["reason"]) == ("failed", "interrupted")
    assert m.record(RTS)["state"] == "ok" and su.last_ok_update(m.paths)["ts"] == RTS
    assert sorted(seen) == ["job_failed", "self_update"]  # one update is reported as done, not two
    assert self_auto.failed_before(m.paths, NEW) is None


def test_the_start_hook_waits_before_it_closes_a_record(tmp_path, template, monkeypatch, seen):
    """A version that crashes at every start never gets as far as calling the update good."""
    m = Machine(tmp_path, template, monkeypatch)
    ts = running_record(m)
    order = []
    monkeypatch.setattr(su.time, "sleep", lambda s: order.append((s, m.record(ts)["state"])))
    monkeypatch.setattr(self_interrupted, "Systemd", Units)
    monkeypatch.setattr(self_interrupted, "__version__", NEW)
    monkeypatch.setattr(su, "threading", SimpleNamespace(
        Thread=lambda target, **k: SimpleNamespace(start=target)))  # fmt: skip
    rt = SimpleNamespace(paths=m.paths, db=Database(m.paths.db))
    su.start_collector(rt)
    rows = activity.list_recent(rt.db, action="system.self_update")
    rt.db.close()
    assert order == [(5, "running")] and m.record(ts)["state"] == "ok" and seen == ["self_update"]
    assert [r.detail["reason"] for r in rows] == ["interrupted"]
