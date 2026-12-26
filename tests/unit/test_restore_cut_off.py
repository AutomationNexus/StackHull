"""An app restore that dies at any point, and what the next start makes of it."""

from __future__ import annotations

import ctypes
import errno
import json
import os
import shutil
import sqlite3
import sys
import threading
import time
from types import SimpleNamespace

import pytest
from test_backups import world  # noqa: F401
from test_backups_restore import calls, live, make_set, restore_job  # noqa: F401

from stackhull.backups import cut_off, restore
from stackhull.core import jobs
from stackhull.lifecycle import attention, redeploy
from stackhull.lifecycle.health import HealthGateFailed

BEFORE = {"config.txt": "changed\n", "extra.txt": "only live\n", "sub/deep.txt": "deep\n"}
OLD = ".hull-pre-restore-Alpha-20260101T000000Z"
STAGE = ".hull-restore-Alpha-set"


SYNCFS = cut_off._syncfs
HELD: dict[str, int] = {}  # the job locks this process took, by file name


@pytest.fixture(autouse=True)
def _a_process_that_can_die(monkeypatch):
    """Know the job locks, so ``start`` can free those of a dead process; and do not flush the whole test host."""
    real = jobs._take_file_lock

    def take(path):
        if (fd := real(path)) is not None:
            HELD[path.name] = fd
        return fd

    HELD.clear()
    monkeypatch.setattr(jobs, "_take_file_lock", take)
    monkeypatch.setattr(cut_off, "_syncfs", lambda folder: 0)


class Killed(BaseException):
    """The process is gone: nothing after it reaches the disk."""


class Cut:
    """Freeze the disk at the ``n``-th rename or delete after ``arm()``; everything later raises as well."""

    OPS = ("rename", "replace", "unlink", "rmdir")

    def __init__(self, monkeypatch, n):
        self.left, self.armed, self.dead = n, False, False
        for op in self.OPS:
            monkeypatch.setattr(os, op, self._wrap(getattr(os, op)))

    def arm(self):
        self.armed = True

    def _wrap(self, real):
        def op(*a, **k):
            if self.armed:
                self.left -= 1
                self.dead = self.dead or self.left <= 0
            if self.dead:
                raise Killed
            return real(*a, **k)

        return op


def tree(root):
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(root.rglob("*")) if p.is_file() and not p.relative_to(root).parts[0].startswith(".hull-")}  # fmt: skip


def write(root, files):
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def reset(world):  # noqa: F811
    for p in world.cfg.iterdir():
        if p.name == "Alpha" or p.name.startswith(".hull-"):
            shutil.rmtree(p)
    shutil.rmtree(world.rt.paths.root / cut_off.DIR, ignore_errors=True)
    write(live(world), BEFORE)


def start(world):  # noqa: F811
    """Do what the start does, and wait for the deletions it leaves to the background."""
    for r in world.rt.db.connection().execute("SELECT id FROM jobs WHERE status = 'running'").fetchall():
        jobs._unlock(HELD.pop(f"{r['id']}.lock"))  # the kernel does this when a process dies
        world.rt.runner._set_status(r["id"], "interrupted")
    cut_off.recover(world.rt)
    for t in threading.enumerate():
        if t.name == "restore-tidy":
            t.join(20)


def hidden(world, mount=False):  # noqa: F811
    d = live(world) if mount else world.cfg
    return sorted(p.name for p in d.iterdir() if p.name.startswith(".hull-"))


def records(world):  # noqa: F811
    d = world.rt.paths.root / cut_off.DIR
    return sorted(p.name for p in d.iterdir() if p.suffix == ".json") if d.is_dir() else []


def as_mount(world, monkeypatch):  # noqa: F811
    real = os.path.ismount
    monkeypatch.setattr(os.path, "ismount", lambda p: str(p) == str(live(world)) or real(p))


def items(world):  # noqa: F811
    ctx = SimpleNamespace(rt=world.rt)
    return attention._restore_interrupted(ctx)


@pytest.mark.parametrize("mount", [False, True], ids=["folder", "mount-point"])
@pytest.mark.parametrize("healthy", [True, False], ids=["healthy", "unhealthy"])
def test_a_restore_cut_off_at_any_step_keeps_the_old_data(world, calls, monkeypatch, mount, healthy):  # noqa: F811
    d = make_set(world)
    restored = tree(live(world))
    if mount:
        as_mount(world, monkeypatch)
    gates = []

    def gate(ctx, m, **k):
        gates.append(1)
        if not healthy and len(gates) == 1:
            raise HealthGateFailed("synthetic: unhealthy")

    monkeypatch.setattr(redeploy, "health_gate", gate)
    begin, seen, n = cut_off.begin, set(), 0
    while True:
        n += 1
        assert n < 200
        reset(world)
        gates.clear()
        with monkeypatch.context() as mp:
            cut = Cut(mp, n)
            mp.setattr(cut_off, "begin", lambda *a, _cut=cut, **k: (_cut.arm(), begin(*a, **k))[1])
            try:
                restore_job(world, d.name)
            except Killed:
                pass
            done, cut.armed = not cut.dead, False
        if done:
            break
        if not live(world).exists():
            why = cut_off.refusal(world.rt, "alpha")
            assert why and hidden(world)[0] in why, n
        noted = records(world) != []
        start(world)
        now = tree(live(world))
        assert cut_off.refusal(world.rt, "alpha") is None, n
        if now == BEFORE:
            seen.add("back")
            if not noted and hidden(world, mount):  # it died before the record: nothing had moved
                (stage,) = hidden(world, mount)
                assert stage == f".hull-restore-Alpha-{d.name}" and items(world) == [], n
                continue
            assert hidden(world, mount) == [] and records(world) == [] and items(world) == [], n
            continue
        assert now == restored, n
        if hidden(world, mount):  # not checked yet when it died: both are kept, and the old one is named
            seen.add("kept")
            (old,) = hidden(world, mount)
            where = live(world) if mount else world.cfg
            assert tree(where / old) == BEFORE, n
            (item,) = items(world)
            assert str(where / old) in item.detail and item.app_id == "alpha", n
        else:
            seen.add("finished")
            assert healthy and records(world) == [] and items(world) == [], n
    assert seen == ({"back", "kept", "finished"} if healthy else {"back", "kept"})
    assert hidden(world, mount) == [] and records(world) == []  # the run that was not cut off
    assert tree(live(world)) == (restored if healthy else BEFORE)


def record(world, phase="swap", **changes):  # noqa: F811
    doc = {"schema": 1, "app": "alpha", "job": 1, "live": str(live(world)), "stage": STAGE, "old": OLD, "mount": False,
           "had": [], "new": [], "phase": phase, "at": 4102444800.0, **changes}  # fmt: skip
    f = world.rt.paths.root / cut_off.DIR / "alpha.20260101T000000Z.json"
    f.parent.mkdir(exist_ok=True)
    f.write_text(json.dumps(doc), encoding="utf-8")
    return f


def test_an_empty_folder_made_in_place_of_the_moved_one_does_not_win(world):  # noqa: F811
    reset(world)
    os.rename(live(world), world.cfg / OLD)
    write(world.cfg / STAGE, {"config.txt": "from the set\n"})
    (live(world) / "sub").mkdir(parents=True)  # as Docker does for a missing mount source
    record(world)
    start(world)
    assert tree(live(world)) == BEFORE and hidden(world) == [] and records(world) == []


def test_data_written_after_the_cut_is_never_replaced(world):  # noqa: F811
    reset(world)
    os.rename(live(world), world.cfg / OLD)
    write(world.cfg / STAGE, {"config.txt": "from the set\n"})
    write(live(world), {"new.txt": "written since\n"})
    record(world)
    start(world)
    assert tree(live(world)) == {"new.txt": "written since\n"} and tree(world.cfg / OLD) == BEFORE
    (item,) = items(world)
    assert str(world.cfg / OLD) in item.detail


@pytest.mark.parametrize("changes", [{"schema": 2}, {"phase": "other"}, {"old": "../Alpha"}, {"live": "Alpha"},
                                     {"new": ["a/b"]}, {"at": None}, {"mount": "no"}])  # fmt: skip
def test_a_record_of_another_form_moves_nothing(world, changes):  # noqa: F811
    reset(world)
    os.rename(live(world), world.cfg / OLD)
    f = record(world, **changes)
    start(world)
    assert f.exists() and hidden(world) == [OLD] and not live(world).exists()
    assert str(world.cfg / OLD) in cut_off.refusal(world.rt, "alpha")  # still named, from the folder alone


def test_a_leftover_of_an_earlier_version_changes_nothing_beside_a_present_folder(world, calls):  # noqa: F811
    d = make_set(world)
    reset(world)
    write(world.cfg / OLD, {"config.txt": "old leftover\n"})
    start(world)
    assert tree(live(world)) == BEFORE and hidden(world) == [OLD]
    assert cut_off.refusal(world.rt, "alpha") is None and items(world) == []
    assert restore_job(world, d.name).status == "succeeded"
    assert hidden(world) == [OLD]


def test_a_normal_start_touches_nothing(world):  # noqa: F811
    reset(world)
    start(world)
    assert tree(live(world)) == BEFORE and hidden(world) == [] and items(world) == []


def test_a_missing_folder_beside_an_old_one_refuses_every_way_to_run_the_app(world, calls):  # noqa: F811
    d = make_set(world)
    reset(world)
    os.rename(live(world), world.cfg / OLD)  # as an earlier version left it: no record
    start(world)
    assert not live(world).exists()
    ctx = SimpleNamespace(runtime=world.rt)
    for run in (redeploy.start_app, redeploy.restart_app):
        with pytest.raises(redeploy.LifecycleError, match="is missing") as exc:
            run(ctx, "alpha")
        assert str(world.cfg / OLD) in str(exc.value) and "mv " in str(exc.value)
    with pytest.raises(redeploy.LifecycleError, match="is missing"):
        redeploy.refuse_interrupted(world.rt, "alpha")
    redeploy.refuse_interrupted(world.rt, "alpha", installing=True)  # a fresh install starts from nothing anyway
    rec = restore_job(world, d.name)
    assert rec.status == "failed" and str(world.cfg / OLD) in rec.error and calls == []
    (item,) = items(world)
    assert item.app_id == "alpha" and str(world.cfg / OLD) in item.detail
    os.rename(world.cfg / OLD, live(world))  # the way out the sentence names
    assert restore_job(world, d.name).status == "succeeded" and items(world) == []


def test_a_mount_point_that_is_not_mounted_is_left_alone(world):  # noqa: F811
    reset(world)
    shutil.rmtree(live(world))
    live(world).mkdir()
    f = record(world, mount=True, had=["config.txt"], new=["config.txt"])
    start(world)
    assert f.exists() and list(live(world).iterdir()) == []


def test_the_restore_module_writes_its_record_before_the_first_move(world, calls, monkeypatch):  # noqa: F811
    d = make_set(world)
    at_swap = []
    real = restore.swap
    monkeypatch.setattr(restore, "swap", lambda *a: (at_swap.extend(records(world)), real(*a))[1])
    assert restore_job(world, d.name).status == "succeeded"
    assert len(at_swap) == 1 and records(world) == []


def test_the_data_is_on_the_disk_before_the_record_says_so_and_before_the_old_copy_goes(world, calls, monkeypatch):  # noqa: F811
    d = make_set(world)
    seen = []
    write_record, rmtree = cut_off.atomic_write, shutil.rmtree

    def noted(path, data, *a, **k):
        seen.append(json.loads(data)["phase"])
        return write_record(path, data, *a, **k)

    def deleted(path, *a, **k):
        if "-pre-restore-" in str(path):
            seen.append("delete")
        return rmtree(path, *a, **k)

    monkeypatch.setattr(cut_off, "_syncfs", lambda folder: seen.append("sync") or 0)
    monkeypatch.setattr(os, "sync", lambda: seen.append("every file system"), raising=False)
    monkeypatch.setattr(cut_off, "atomic_write", noted)
    monkeypatch.setattr(shutil, "rmtree", deleted)
    assert restore_job(world, d.name).status == "succeeded"
    assert seen[0] == "sync"  # the restored files, while the app still runs
    assert seen[1:] == ["sync", "swap", "sync", "swapped", "sync", "done", "delete"]


def test_the_start_flushes_too_before_it_finishes_the_deletion(world, monkeypatch):  # noqa: F811
    reset(world)
    write(world.cfg / OLD, {"config.txt": "old\n"})
    record(world, phase="done")
    seen, delete = [], cut_off._delete
    monkeypatch.setattr(cut_off, "_syncfs", lambda folder: seen.append("sync") or 0)
    monkeypatch.setattr(os, "sync", lambda: seen.append("every file system"), raising=False)
    monkeypatch.setattr(cut_off, "_delete", lambda *a: (seen.append("delete"), delete(*a)))
    start(world)
    assert seen[:2] == ["sync", "delete"] and hidden(world) == [] and tree(live(world)) == BEFORE


@pytest.mark.parametrize("at", [1, 2, 3, 4], ids=["extracted", "before-the-swap", "swapped", "healthy"])
def test_a_write_error_of_the_disk_never_costs_the_old_data(world, calls, monkeypatch, at):  # noqa: F811
    """The disk tells a write error once: at that call the restore has to act on it."""
    d = make_set(world)
    restored = tree(live(world))
    reset(world)
    synced = []
    monkeypatch.setattr(cut_off, "_syncfs", lambda f: synced.append(f) or (errno.EIO if len(synced) == at else 0))
    job = restore_job(world, d.name)
    if at < 4:  # the restored files cannot be trusted: the app keeps, or gets back, what it had
        assert job.status == "failed" and tree(live(world)) == BEFORE
        assert hidden(world) == [] and records(world) == [] and items(world) == []
        assert at > 1 or (calls == [] and "nothing was changed" in job.error)
        return
    assert job.status == "succeeded" and tree(live(world)) == restored
    for _ in range(2):  # and after the next start
        (old,) = hidden(world)
        assert tree(world.cfg / old) == BEFORE
        (item,) = items(world)
        assert str(world.cfg / old) in item.detail and "does not delete it" in item.detail
        start(world)


def test_a_write_error_at_the_start_keeps_and_names_the_old_folder(world, monkeypatch):  # noqa: F811
    reset(world)
    write(world.cfg / OLD, {"config.txt": "old\n"})
    record(world, phase="done")
    monkeypatch.setattr(cut_off, "_syncfs", lambda f: errno.ENOSPC)
    start(world)
    monkeypatch.setattr(cut_off, "_syncfs", lambda f: 0)  # told once only
    start(world)
    assert tree(world.cfg / OLD) == {"config.txt": "old\n"} and tree(live(world)) == BEFORE
    (item,) = items(world)
    assert str(world.cfg / OLD) in item.detail


def test_without_syncfs_everything_is_flushed(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(cut_off, "_syncfs", SYNCFS)
    monkeypatch.setattr(ctypes, "CDLL", lambda *a, **k: SimpleNamespace())
    monkeypatch.setattr(os, "sync", lambda: seen.append("sync"), raising=False)
    cut_off.sync_all(tmp_path, tmp_path / "missing")
    assert seen == ["sync"]


def test_syncfs_is_asked_for_the_folder_and_its_error_is_told(tmp_path, monkeypatch):
    """Windows has no such call; everywhere else the answer is that of the C library."""
    posix = os.name == "posix"
    if sys.platform in ("linux", "win32"):
        assert SYNCFS(tmp_path) == (0 if posix else None)

    def failing(fd):
        assert os.path.samestat(os.fstat(fd), os.stat(tmp_path))
        ctypes.set_errno(errno.EDQUOT)
        return -1

    monkeypatch.setattr(ctypes, "CDLL", lambda *a, **k: SimpleNamespace(syncfs=failing))
    assert SYNCFS(tmp_path) == (errno.EDQUOT if posix else None)


def test_what_only_the_restored_app_made_does_not_stay_beside_the_old_data(world, monkeypatch):  # noqa: F811
    """A mount point, cut off on the way back: a side file of the restored database would damage the old one."""
    reset(world)
    as_mount(world, monkeypatch)
    old = live(world) / OLD
    old.mkdir()
    for name in sorted(p.name for p in live(world).iterdir() if p.name != OLD):
        os.rename(live(world) / name, old / name)
    write(live(world), {"config.txt": "from the set\n", "config.txt-wal": "of the restored app\n", "made/x": "new\n"})
    kept = live(world) / ".hull-before-rollback-7"
    write(kept, {"config.txt": "kept by hand\n"})
    record(world, phase="back", mount=True, had=["config.txt", "extra.txt", "sub"], new=["config.txt", "sub"])
    start(world)
    assert tree(live(world)) == BEFORE and records(world) == [] and items(world) == []
    assert hidden(world, mount=True) == [kept.name] and (kept / "config.txt").is_file()


def test_a_database_written_to_since_the_cut_stays_whole_at_a_mount_point(world, monkeypatch):  # noqa: F811
    """Someone starts the container after the moves: SQLite writes the side file only, the main file looks unused."""
    reset(world)
    as_mount(world, monkeypatch)
    old, db = live(world) / OLD, live(world) / "app.sqlite"

    def rows(path):
        conn = sqlite3.connect(path)
        try:
            return [r[0] for r in conn.execute("SELECT x FROM t")]
        finally:
            conn.close()

    def make(path, text):
        conn = sqlite3.connect(path)
        conn.execute("PRAGMA journal_mode = wal")
        conn.execute("CREATE TABLE t (x)")
        conn.execute("INSERT INTO t VALUES (?)", (text,))
        conn.commit()
        conn.close()

    make(db, "before the restore")
    old.mkdir()
    had = sorted(p.name for p in live(world).iterdir() if p.name != OLD)
    for name in had:
        os.rename(live(world) / name, old / name)
    make(db, "from the set")
    os.utime(db, (1_000_000_000, 1_000_000_000))
    signs = {db.name: [db.stat().st_size, db.stat().st_mtime_ns]}
    side = db.with_name("app.sqlite-wal")
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO t VALUES ('since the cut')")
    conn.commit()
    left = side.read_bytes()  # what a killed container leaves; closing the connection here would tidy it away
    main = db.read_bytes()
    conn.close()
    db.write_bytes(main)
    os.utime(db, (1_000_000_000, 1_000_000_000))
    side.write_bytes(left)
    record(world, mount=True, had=had, new=[db.name], signs=signs, at=time.time() - 60)
    start(world)
    assert rows(db) == ["from the set", "since the cut"] and rows(old / db.name) == ["before the restore"]
    assert hidden(world, mount=True) == [OLD]
    (item,) = items(world)
    assert str(old) in item.detail and records(world) != []


def test_a_name_made_since_the_cut_that_still_waits_in_the_stage_is_not_mixed_in(world, monkeypatch):  # noqa: F811
    reset(world)
    as_mount(world, monkeypatch)
    old = live(world) / OLD
    old.mkdir()
    os.rename(live(world) / "config.txt", old / "config.txt")
    write(live(world) / STAGE, {"config.txt": "from the set\n", "made.txt": "from the set\n"})
    write(live(world), {"made.txt": "written since\n"})
    now = tree(live(world))
    record(world, mount=True, had=["config.txt", "extra.txt", "sub"], new=["config.txt", "made.txt"],
           at=time.time() - 60)  # fmt: skip
    start(world)
    assert tree(live(world)) == now and hidden(world, mount=True) == [OLD, STAGE]
    assert (old / "config.txt").read_text(encoding="utf-8") == BEFORE["config.txt"]
    (item,) = items(world)
    assert str(old) in item.detail


def test_a_folder_put_back_by_hand_with_its_old_times_is_not_deleted(world):  # noqa: F811
    reset(world)
    write(world.cfg / OLD, {"config.txt": "old\n"})
    for p in live(world).rglob("*"):  # as `cp -a` does: written now, with the times of the source
        if p.is_file():
            os.utime(p, (1_000_000_000, 1_000_000_000))
    record(world, at=time.time() - 60)
    start(world)
    assert tree(live(world)) == BEFORE and hidden(world) == [OLD]
    (item,) = items(world)
    assert str(world.cfg / OLD) in item.detail


@pytest.mark.parametrize("known", [True, False])
def test_a_file_the_restore_itself_moved_in_does_not_count_as_written_since(world, monkeypatch, known):  # noqa: F811
    """At a mount point the rename itself gives a file a new ctime; its size and mtime tell it from another one."""
    reset(world)
    as_mount(world, monkeypatch)
    old, f = live(world) / OLD, live(world) / "config.txt"
    old.mkdir()
    os.rename(f, old / f.name)
    write(live(world), {"config.txt": "from the set\n"})
    os.utime(f, (1_000_000_000, 1_000_000_000))
    signs = {"config.txt": [f.stat().st_size, f.stat().st_mtime_ns if known else 1]}
    record(world, mount=True, had=["config.txt", "extra.txt", "sub"], new=["config.txt"], signs=signs,
           at=time.time() - 60)  # fmt: skip
    start(world)
    if known:
        assert tree(live(world)) == BEFORE and hidden(world, mount=True) == []
    else:
        assert f.read_text(encoding="utf-8") == "from the set\n" and hidden(world, mount=True) == [OLD]


def test_a_second_process_leaves_the_record_of_a_running_restore_alone(world):  # noqa: F811
    reset(world)
    os.rename(live(world), world.cfg / OLD)
    write(world.cfg / STAGE, {"config.txt": "from the set\n"})
    job, _ = world.rt.runner._insert(restore.KIND, {}, "alpha", "operator", "running", take_lock=True)
    f = record(world, job=job)
    before = f.read_bytes()
    cut_off.recover(world.rt)
    assert f.read_bytes() == before and hidden(world) == [OLD, STAGE] and not live(world).exists()
    start(world)  # that process is gone now
    assert tree(live(world)) == BEFORE and records(world) == []


def test_a_folder_of_a_cut_off_rollback_says_to_roll_back(world):  # noqa: F811
    reset(world)
    old = world.cfg / ".hull-pre-restore-Alpha-12"
    os.rename(live(world), old)
    why = cut_off.refusal(world.rt, "alpha")
    assert "`hull update alpha --rollback`" in why and str(old) in why
    assert "mv " not in why and "before a restore" not in why
    (item,) = items(world)
    assert item.title == "A rollback of alpha was cut off" and item.detail == why


def test_an_app_that_was_put_back_says_why_it_is_stopped(world, monkeypatch):  # noqa: F811
    reset(world)
    job, _ = world.rt.runner._insert(restore.KIND, {}, "alpha", "operator", "running", take_lock=True)
    os.rename(live(world), world.cfg / OLD)
    record(world, job=job)
    monkeypatch.setattr(attention, "_app_state", lambda *a: ("stopped", []))
    ctx = SimpleNamespace(rt=world.rt, memo={})
    monkeypatch.setattr(attention, "_app_containers", lambda ctx: {})
    monkeypatch.setattr(attention.records, "wants_running", lambda db, app: app == "alpha")
    start(world)
    (item,) = attention._app_exited(ctx)
    assert "A restore of it was cut off" in item.detail and "Start it, then restart the apps" in item.detail
    later, _ = world.rt.runner._insert("app.start", {}, "alpha", "operator", "running", take_lock=True)
    world.rt.runner._set_status(later, "failed")
    (item,) = attention._app_exited(ctx)
    assert "restore" not in item.detail  # tried since: that job says what is wrong


def test_data_on_a_new_empty_folder_names_both_other_folders(world):  # noqa: F811
    reset(world)
    os.rename(live(world), world.cfg / OLD)
    write(world.cfg / STAGE, {"config.txt": "from the set\n"})
    write(live(world), {"new.txt": "written since\n"})
    record(world)
    start(world)
    (item,) = items(world)
    assert str(world.cfg / STAGE) in item.detail and "holds neither" in item.detail and "mix" not in item.detail
