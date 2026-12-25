"""A self-update or a rollback that is cut off at any step: run again it ends as an uncut one would."""

from __future__ import annotations

import shutil
import sqlite3
from types import SimpleNamespace

import pytest

from stackhull.core.db import Database
from stackhull.core.paths import StatePaths, ensure_state_tree
from stackhull.updates import selfrollback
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
