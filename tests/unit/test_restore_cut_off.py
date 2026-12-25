"""An app restore that dies at any point, and what the next start makes of it."""

from __future__ import annotations

import json
import os
import shutil
import threading
from types import SimpleNamespace

import pytest
from test_backups import world  # noqa: F401
from test_backups_restore import calls, live, make_set, restore_job  # noqa: F401

from stackhull.backups import cut_off, restore
from stackhull.lifecycle import attention, redeploy
from stackhull.lifecycle.health import HealthGateFailed

BEFORE = {"config.txt": "changed\n", "extra.txt": "only live\n", "sub/deep.txt": "deep\n"}
OLD = ".hull-pre-restore-Alpha-20260101T000000Z"
STAGE = ".hull-restore-Alpha-set"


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
        world.rt.runner._set_status(r["id"], "interrupted")  # sweep() skips it: this process still has its lock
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
