"""A restore of the manager that dies at any point: the start stops, and the command goes on or back."""

from __future__ import annotations

import contextlib
import errno
import json
import os
import shutil
import sqlite3
from types import SimpleNamespace

import pytest
from test_backups import world  # noqa: F401
from test_backups_manager_restore import Host, h  # noqa: F401
from test_dns_machine import HERE, RAN, THERE, Box, _edit
from test_restore_cut_off import Cut, Killed

from stackhull import cli
from stackhull.backups import cut_off, cut_off_manager, keys, restore
from stackhull.core import naming
from stackhull.core.db import Database
from stackhull.core.runtime import BootstrapConfig, BootstrapError, open_runtime
from stackhull.dns import machine, store

LIVE_ONLY = ("secrets/live-only", "stacks/live/compose.yml", "traefik/live.yml", "certs/live.pem")


class Runs:
    """Run the same restore again and again, each time on a fresh copy of the live state dir."""

    def __init__(self, h, tmp_path):  # noqa: F811
        self.h, self.tmp, self.n = h, tmp_path, 0
        self.base = tmp_path / "base"
        shutil.copytree(h.state, self.base)
        self.before = self.files(self.base)

    def fresh(self, healthy=True):
        self.n += 1
        self.state = self.tmp / f"run{self.n}"
        shutil.copytree(self.base, self.state)
        self.calls, self.out, self.cut, self.arm_after = [], [], None, 0
        self.host = restore.ManagerHost(state=self.state, systemctl=self.ctl, healthy=lambda: healthy, docker=None,
                                        lchown=None, is_root=lambda: True)  # fmt: skip

    def ctl(self, action):
        if self.cut is not None:
            if self.cut.dead:
                raise Killed
            if self.calls.count("stop") >= self.arm_after:
                self.cut.arm()
        self.calls.append(action)
        return 0

    def killed(self, monkeypatch, n, fn):
        """Run ``fn``, killed at step ``n``; return whether it was."""
        with monkeypatch.context() as mp:
            self.cut = Cut(mp, n)
            try:
                fn()
            except Killed:
                pass
            dead, self.cut = self.cut.dead, None
        return dead

    def restore(self):
        return restore.restore_manager(str(self.h.setdir), dry_run=False, host=self.host, out=self.out.append)

    def finish(self, go_on):
        return restore.finish_manager(go_on=go_on, host=self.host, out=self.out.append)

    @staticmethod
    def files(state):
        return {p.relative_to(state).as_posix(): p.read_bytes() for p in sorted(state.rglob("*"))
                if p.is_file() and not p.relative_to(state).parts[0].startswith(".")
                and not p.name.endswith(("-wal", "-shm", "manager-restore.json"))}  # fmt: skip

    def actions(self):
        conn = sqlite3.connect(self.state / naming.DB_FILE)
        try:
            return [r[0] for r in conn.execute("SELECT action FROM activity")]
        finally:
            conn.close()

    def is_old(self):
        return self.files(self.state) == self.before

    def is_new(self):
        return ("backup.restore_manager" in self.actions() and "live.marker" not in self.actions()
                and not any((self.state / p).exists() for p in LIVE_ONLY)
                and (self.state / "stacks/alpha/compose.yml").is_file())  # fmt: skip


@pytest.fixture
def runs(h, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cut_off, "_syncfs", lambda folder: 0)  # do not flush the test host's disk
    return Runs(h, tmp_path)


@pytest.mark.parametrize("healthy", [True, False], ids=["healthy", "unhealthy"])
def test_a_cut_at_any_step_stops_the_start_and_both_ways_out_work(runs, monkeypatch, healthy):
    n, stopped = 0, 0
    while True:
        n += 1
        assert n < 200
        runs.fresh(healthy)
        runs.arm_after = 0 if healthy else 1  # unhealthy: the cuts are in the way back after the failed check
        if not runs.killed(monkeypatch, n, runs.restore):
            break
        why = cut_off_manager.refusal(runs.state)
        if why is None:
            assert runs.is_old() or runs.is_new(), n
            continue
        stopped += 1
        (old,) = [p for p in runs.state.iterdir() if p.name.startswith(".pre-restore-")]
        assert str(old) in why and "hull backup finish-restore --go-back" in why, n
        seen = sorted(p.name for p in runs.state.iterdir())
        with pytest.raises(BootstrapError, match="was cut off"):
            open_runtime(bootstrap=BootstrapConfig(state_dir=runs.state))
        assert sorted(p.name for p in runs.state.iterdir()) == seen, n  # no database, no folder was made
        assert runs.restore() == 1 and "was cut off" in runs.out[-1], n  # nor a second restore on top
        half = runs.tmp / f"half{n}"
        shutil.copytree(runs.state, half)

        runs.calls.clear()
        assert runs.finish(go_on=False) == (0 if healthy else 1), (n, runs.out)
        assert runs.is_old() and cut_off_manager.refusal(runs.state) is None, n
        assert runs.calls == ["stop", "start"], n

        shutil.rmtree(runs.state)
        shutil.copytree(half, runs.state)
        if "--go-on" not in why:  # the set's parts are not complete, or it was going back already
            assert runs.finish(go_on=True) == 1 and cut_off_manager.refusal(runs.state) == why, n
        elif healthy:
            assert runs.finish(go_on=True) == 0, (n, runs.out)
            assert runs.is_new() and cut_off_manager.refusal(runs.state) is None, n
    assert stopped > 3
    assert runs.is_new() if healthy else runs.is_old()
    assert not (runs.state / cut_off_manager.RECORD).exists()


@pytest.mark.parametrize("go_on", [True, False], ids=["on", "back"])
def test_the_way_out_can_be_cut_off_too(runs, monkeypatch, go_on):
    for m in range(1, 60, 2):
        runs.fresh()
        assert runs.killed(monkeypatch, 6, runs.restore)
        assert cut_off_manager.refusal(runs.state)
        if not runs.killed(monkeypatch, m, lambda: runs.finish(go_on)):
            break
        if cut_off_manager.refusal(runs.state) is not None:
            assert runs.finish(go_on=False) == 0, (m, runs.out)
            assert runs.is_old(), m
        else:
            assert runs.is_new() if go_on else runs.is_old(), m
    else:
        pytest.fail("the way out never ended")


def test_a_part_that_cannot_go_back_keeps_the_service_stopped(runs, monkeypatch):
    runs.fresh(healthy=False)
    real = restore.os.rename

    def rename(src, dst, **k):
        if ".pre-restore-" in str(src) and str(src).endswith("certs"):
            raise PermissionError("synthetic")
        return real(src, dst, **k)

    with monkeypatch.context() as mp:
        mp.setattr(restore.os, "rename", rename)
        assert runs.restore() == 1
    assert "could not put back certs" in runs.out[-1] and "finish-restore --go-back" in runs.out[-1]
    assert runs.calls == ["stop", "start", "stop"] and cut_off_manager.refusal(runs.state)
    assert runs.finish(go_on=False) == 1  # /api/health still fails here, the parts are back
    assert runs.is_old() and cut_off_manager.refusal(runs.state) is None


def test_ctrl_c_puts_the_previous_state_back(runs, monkeypatch):
    runs.fresh()

    def stop(*a):
        raise KeyboardInterrupt

    monkeypatch.setattr(restore, "_regenerate", stop)
    with pytest.raises(KeyboardInterrupt):
        runs.restore()
    assert runs.is_old() and runs.calls == ["stop", "start"] and cut_off_manager.refusal(runs.state) is None


def test_a_normal_start_and_an_earlier_leftover_change_nothing(runs):
    runs.fresh()
    old = runs.state / ".pre-restore-20260101T000000Z"
    old.mkdir()
    shutil.copy2(runs.state / naming.DB_FILE, old / naming.DB_FILE)
    rt = open_runtime(bootstrap=BootstrapConfig(state_dir=runs.state))
    rt.db.close()
    assert "live.marker" in runs.actions() and (old / naming.DB_FILE).is_file()


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"schema": 2}', "not json"])
def test_a_record_of_another_form_does_not_stop_the_start(runs, text):
    runs.fresh()
    f = runs.state / cut_off_manager.RECORD
    f.write_text(text, encoding="utf-8")
    rt = open_runtime(bootstrap=BootstrapConfig(state_dir=runs.state))
    rt.db.close()
    assert f.read_text(encoding="utf-8") == text and "live.marker" in runs.actions()


def test_a_record_without_a_move_is_removed_by_the_start(runs):
    runs.fresh()
    doc = {"schema": 1, "set": "s", "stage": ".restore-20260101T000000Z", "old": ".pre-restore-20260101T000000Z",
           "parts": [naming.DB_FILE, "certs"], "had": [naming.DB_FILE, "certs"], "new": [naming.DB_FILE],
           "phase": "move"}  # fmt: skip
    f = runs.state / cut_off_manager.RECORD
    f.write_text(json.dumps(doc), encoding="utf-8")
    assert cut_off_manager.refusal(runs.state) is None
    cut_off_manager.forget_settled(runs.state)
    assert not f.exists() and runs.is_old()


def test_the_command_needs_no_service(runs, monkeypatch):
    got = []
    monkeypatch.setattr(restore, "finish_manager", lambda **k: got.append(k["go_on"]) or 0)
    monkeypatch.setattr("stackhull.cli.commands._common.load_bootstrap_config",
                        lambda: SimpleNamespace(state_dir=runs.base, port=1))  # fmt: skip

    def never(*a, **k):
        raise AssertionError("this command must not need the service or the database")

    for way, go_on in (("--go-back", False), ("--go-on", True)):
        assert cli.main(["backup", "finish-restore", way], runtime_factory=never, client_factory=never) == 0
        assert got.pop() is go_on


def test_without_a_record_the_command_changes_nothing(runs):
    runs.fresh()
    assert runs.finish(go_on=False) == 1 and "nothing was changed" in runs.out[-1]
    assert runs.calls == [] and runs.is_old()


def half(runs, monkeypatch):
    """Cut a restore off before its first part is in place, so every part of the set is still in the stage."""
    runs.fresh()
    assert runs.killed(monkeypatch, 6, runs.restore)
    (stage,) = [p for p in runs.state.iterdir() if p.name.startswith(".restore-")]
    assert "--go-on" in cut_off_manager.refusal(runs.state) and (stage / naming.DB_FILE).is_file()
    runs.calls.clear()
    return stage


def _empty(db):
    db.write_bytes(b"")


def _garbage(db):
    db.write_bytes(b"\0" * db.stat().st_size)


def _no_tables(db):
    db.unlink()
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE other (x)")
    conn.commit()
    conn.close()


@pytest.mark.parametrize("damage", [_empty, _garbage, _no_tables])
def test_going_on_refuses_a_set_whose_database_did_not_reach_the_disk(runs, monkeypatch, damage):
    stage = half(runs, monkeypatch)
    damage(stage / naming.DB_FILE)
    seen = sorted(p.relative_to(runs.state).as_posix() for p in runs.state.rglob("*"))
    assert runs.finish(go_on=True) == 1
    assert "nothing was changed" in runs.out[-1] and "finish-restore --go-back" in runs.out[-1]
    assert sorted(p.relative_to(runs.state).as_posix() for p in runs.state.rglob("*")) == seen and runs.calls == []
    if damage is _empty:
        assert "--go-on" not in cut_off_manager.refusal(runs.state)
    assert runs.finish(go_on=False) == 0 and runs.is_old()


@pytest.mark.parametrize("closed", [BrokenPipeError(), ValueError("I/O operation on closed file")], ids=["pipe", "file"])
def test_going_back_starts_the_service_when_nobody_reads_the_output(runs, monkeypatch, closed):
    half(runs, monkeypatch)

    def out(line):
        raise closed

    with contextlib.suppress(OSError, ValueError):  # what is said to nobody is not the point
        restore.finish_manager(go_on=False, host=runs.host, out=out)
    assert runs.is_old() and cut_off_manager.refusal(runs.state) is None
    assert runs.calls == ["stop", "start"]


def _sqlite_full(*a, **k):
    exc = sqlite3.OperationalError("database or disk is full")
    exc.sqlite_errorcode = sqlite3.SQLITE_FULL
    raise exc


def _os_full(code):
    def fail(*a, **k):
        raise OSError(code, os.strerror(code))

    return fail


@pytest.mark.parametrize(("module", "name", "fail"), [
    (shutil, "copyfile", _os_full(errno.ENOSPC)), (shutil, "copyfile", _os_full(errno.EDQUOT)),
    (sqlite3, "connect", _sqlite_full)], ids=["disk", "quota", "sqlite"])  # fmt: skip
def test_a_full_disk_during_the_check_is_not_taken_for_a_damaged_set(runs, monkeypatch, module, name, fail):
    half(runs, monkeypatch)
    before = cut_off_manager.refusal(runs.state)
    with monkeypatch.context() as mp:
        mp.setattr(module, name, fail)
        assert runs.finish(go_on=True) == 1
    said = runs.out[-1]
    assert "not enough free space" in said and str(runs.state) in said and "cannot be read" not in said
    assert "nothing was changed" in said and "finish-restore --go-on" in said and "finish-restore --go-back" in said
    assert runs.calls == [] and cut_off_manager.refusal(runs.state) == before
    assert runs.finish(go_on=True) == 0 and runs.is_new()  # once there is space


def test_going_on_refuses_a_set_whose_key_is_empty(runs, monkeypatch):
    stage = half(runs, monkeypatch)
    (stage / "secrets" / keys.NAME).write_bytes(b"")
    assert runs.finish(go_on=True) == 1 and "secrets of the set" in runs.out[-1] and runs.calls == []
    assert runs.finish(go_on=False) == 0 and runs.is_old()


def test_the_parts_are_on_the_disk_before_the_record_and_the_record_goes_for_good(runs, monkeypatch):
    runs.fresh()
    seen = []
    write_record, sync_dir = cut_off_manager.atomic_write, cut_off_manager.sync_dir
    record = runs.state / cut_off_manager.RECORD
    monkeypatch.setattr(cut_off, "_syncfs", lambda folder: seen.append("sync") or 0)
    monkeypatch.setattr(os, "sync", lambda: seen.append("every file system"), raising=False)
    monkeypatch.setattr(cut_off_manager, "atomic_write", lambda *a, **k: (seen.append("record"), write_record(*a, **k)))
    monkeypatch.setattr(cut_off_manager, "sync_dir",
                        lambda p: (seen.append(("folder", record.exists())), sync_dir(p)))  # fmt: skip
    assert runs.restore() == 0
    assert seen == ["sync", "record", "sync", ("folder", False)]


@pytest.mark.parametrize("at", [1, 2], ids=["before-the-moves", "after-them"])
@pytest.mark.parametrize("again", [False, True], ids=["once", "every-time"])
def test_a_write_error_of_the_disk_puts_the_previous_state_back(runs, monkeypatch, at, again):
    runs.fresh()
    synced = []

    def flush(folder):
        synced.append(folder)
        return errno.EIO if len(synced) == at or (again and len(synced) > at) else 0

    monkeypatch.setattr(cut_off, "_syncfs", flush)
    assert runs.restore() == 1 and "the previous manager state was put back" in " ".join(runs.out)
    assert runs.is_old() and runs.calls == ["stop", "start"] and cut_off_manager.refusal(runs.state) is None


# -- the hold on DNS changes -----------------------------------------------------------------------------------------


@pytest.fixture
def dns_runs(world, tmp_path, monkeypatch):  # noqa: F811
    """Return runs over a machine that manages the zone, with a set that has the DNS state ``in_set``."""
    monkeypatch.setattr(cut_off, "_syncfs", lambda folder: 0)
    monkeypatch.setattr(machine, "SystemHostProbe", Box)

    def make(in_set, *, same_install=False, old=False, mode=None):
        _edit(world.rt.db.path, {**RAN, **in_set}, "2026-01-01T00:00:00Z", old, mode)
        h = Host(tmp_path, world)  # noqa: F811
        _edit(h.db, {machine.MARK: HERE}, "2026-01-01T00:00:00Z" if same_install else "2026-02-02T00:00:00Z")
        return Runs(h, tmp_path)

    return make


def dns_state(runs):
    """Return the mark and why DNS is held, as the next start sees them."""
    db = Database(runs.state / naming.DB_FILE)
    try:
        return store.get_state(db, machine.MARK), machine.held(SimpleNamespace(db=db, host=Box()))
    finally:
        db.close()


@pytest.mark.parametrize(("in_set", "same", "mode", "mark", "why"), [
    ({machine.MARK: THERE}, False, None, THERE, "other"), ({}, False, None, None, "restored"),
    ({machine.MARK: THERE}, True, None, THERE, "other"), ({}, True, None, HERE, None),
    ({machine.MARK: HERE}, True, "auto", None, "restored")],
    ids=["another-machine", "no-mark", "same-install-another-mark", "same-install", "same-install-more-active"])  # fmt: skip
def test_a_cut_off_restore_judges_dns_when_it_goes_on_and_not_when_it_goes_back(
        dns_runs, monkeypatch, in_set, same, mode, mark, why):  # fmt: skip
    runs = dns_runs(in_set, same_install=same, mode=mode)
    after, n, stopped = (mark, why and machine.WHY[why]), 0, 0
    while True:
        n += 1
        assert n < 200
        runs.fresh()
        if not runs.killed(monkeypatch, n, runs.restore):
            break
        said = cut_off_manager.refusal(runs.state)
        if said is None:  # nothing was moved, or the restore was through
            assert dns_state(runs) == ((HERE, None) if runs.is_old() else after), n
            continue
        stopped += 1
        half = runs.tmp / f"half{n}"
        shutil.copytree(runs.state, half)
        assert runs.finish(go_on=False) == 0 and runs.is_old() and dns_state(runs) == (HERE, None), n
        assert "DNS" not in " ".join(runs.out), n
        if "--go-on" in said:
            shutil.rmtree(runs.state)
            shutil.copytree(half, runs.state)
            runs.out.clear()
            assert runs.finish(go_on=True) == 0 and dns_state(runs) == after, (n, runs.out)
            assert ("DNS is on hold" in " ".join(runs.out)) == (why is not None), n
    assert stopped > 5 and dns_state(runs) == after  # the run that was not cut off
    assert ("DNS is on hold" in " ".join(runs.out)) == (why is not None)


@pytest.mark.parametrize("same", [True, False], ids=["same-machine", "another-machine"])
@pytest.mark.parametrize("migrated", [False, True], ids=["before-the-migration", "after-it"])
def test_going_on_with_a_set_from_before_the_last_migration_holds_only_another_machine(
        dns_runs, monkeypatch, same, migrated):  # fmt: skip
    runs = dns_runs({}, same_install=same, old=True)
    if migrated:  # cut where the record would go: the database of the set was migrated in the first run
        real = cut_off_manager.ManagerRecord.drop
        runs.fresh()
        with monkeypatch.context() as mp:
            cut = Cut(mp, 1)

            def drop(rec):
                cut.arm()
                real(rec)

            mp.setattr(cut_off_manager.ManagerRecord, "drop", drop)
            with pytest.raises(Killed):
                runs.restore()
    else:
        half(runs, monkeypatch)
    monkeypatch.setattr("stackhull.core.db.now_iso", lambda: "2099-01-01T00:00:00Z")  # long after the cut
    assert cut_off_manager.refusal(runs.state) and runs.finish(go_on=True) == 0, runs.out
    assert dns_state(runs) == ((HERE, None) if same else (None, machine.WHY["restored"]))
    assert ("DNS is on hold" in " ".join(runs.out)) is not same


@pytest.mark.parametrize("finish", [False, True], ids=["restore", "go-on"])
def test_dns_is_judged_while_the_record_still_stands(dns_runs, monkeypatch, finish):
    """A cut right after the record went must not leave a copy that takes the zone over."""
    runs = dns_runs({})
    if finish:
        half(runs, monkeypatch)
    else:
        runs.fresh()
    real, there = machine.after_restore, []

    def judge(*a):
        there.append((runs.state / cut_off_manager.RECORD).is_file())
        return real(*a)

    monkeypatch.setattr(machine, "after_restore", judge)
    assert (runs.finish(go_on=True) if finish else runs.restore()) == 0 and there == [True]
