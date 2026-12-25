"""App restores that were cut off: the record a restore keeps while it moves folders, and what follows from it.

A restore writes ``<state>/restores/<app>.<time>.json`` before its first move and drops it once the old folder is
gone or back in place. A record that is still there at the start belongs to a restore the manager died in:

* ``swap`` or ``back``: the moves had not ended. The old folder goes back, unless something wrote to the app's
  folder since then (or may have); that is never replaced, only reported.
* ``swapped``: the restored data is in place and was not checked yet, or the disk reported a write error. Both
  folders stay, the old one is reported.
* ``done``: the restored app was healthy, only the old copy was still being deleted. The deletion is finished.

The data is forced to disk before each of these phases is written, so a record never claims more than a power cut
leaves. Only records of the form written here are acted on, and none whose job still runs in another process. A
folder without one (an earlier version left it) is never moved; it is named, and an app whose own folder is missing
beside it is not started on an empty one.
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import json
import logging
import os
import re
import shlex
import shutil
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from stackhull.core import activity, naming
from stackhull.core.atomic import atomic_write

log = logging.getLogger(__name__)

SCHEMA = 1
DIR = "restores"
MOVING = ("swap", "back")
PHASES = (*MOVING, "swapped", "done")
_TAGS = "|".join(sorted({naming.TAG, naming.OLD_TAG}))
_STAGE = re.compile(rf"\.(?:{_TAGS})-restore-[^/\\]+")
_OLD = re.compile(rf"\.(?:{_TAGS})-pre-restore-[^/\\]+")
_KEPT = re.compile(rf"\.(?:{_TAGS})-before-rollback-")  # what a rollback by hand set aside, see ``run.KEPT_DIR``
_ROLLBACK = re.compile(r"-\d+$")  # the end of a folder name of an update rollback: the job's id, not a time
_APP = re.compile(r"[a-z0-9][a-z0-9_-]*")
exists = os.path.lexists


def sync_dir(path: Path) -> None:
    """Make the renames in ``path`` durable, so a power cut never keeps a later step and loses an earlier one.

    Best effort: some network disks cannot sync a folder, and a restore onto them must still work.
    """
    if os.name != "posix":
        return
    with contextlib.suppress(OSError):
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


class DiskWriteError(OSError):
    """The disk could not keep what was written: a folder it was copied from must stay."""


def _syncfs(folder: Path) -> int | None:
    """Flush the file system ``folder`` is on; return 0 or the error number, or ``None`` without such a call."""
    if os.name != "posix":
        return None
    try:
        call = ctypes.CDLL(None, use_errno=True).syncfs  # the standard library has none
    except (OSError, AttributeError):
        return None
    fd = os.open(folder, os.O_RDONLY)
    try:
        err = 0 if call(fd) == 0 else ctypes.get_errno()
    finally:
        os.close(fd)
    return None if err == errno.ENOSYS else err


def sync_all(*folders: Path, strict: bool = True) -> None:
    """Force the written data of the file systems ``folders`` are on to disk, and the renames in those that exist.

    A record only orders the steps after a power cut when the files it speaks of are on the disk before it. Other
    file systems are left out: a network disk that went away would hold the restore up for good. A write error is
    told only once, so it raises ``DiskWriteError``; without ``strict`` it is only logged.
    """
    here = [f for f in folders if f.is_dir()]
    failed: DiskWriteError | None = None
    for f in {f.stat().st_dev: f for f in reversed(here)}.values():
        try:
            err = _syncfs(f)
        except OSError as exc:
            err = exc.errno or errno.EIO
        if err is None:
            if (sync := getattr(os, "sync", None)) is not None:  # not on Windows
                sync()
            break
        if err:
            failed = DiskWriteError(err, os.strerror(err), str(f))
    for f in here:
        sync_dir(f)
    if failed is not None:
        if strict:
            raise failed
        log.warning("the disk reports a write error: %s", failed)


def free_name(path: Path) -> Path:
    """Return ``path``, or the first of ``path-2``, ``path-3``, ... that is not taken."""
    n, out = 1, path
    while exists(out):
        n += 1
        out = path.with_name(f"{path.name}-{n}")
    return out


def _raise(exc: OSError) -> None:
    raise exc


def _files(path: Path) -> Iterator[Path]:
    """Yield every file and link at or under ``path``; an unreadable folder raises."""
    if path.is_symlink() or not path.is_dir():
        if exists(path):
            yield path
        return
    for base, dirs, files in os.walk(path, onerror=_raise):
        yield from (Path(base) / n for n in files)
        yield from (p for n in dirs if (p := Path(base) / n).is_symlink())


def holds_files(path: Path) -> bool:
    """Return whether anything but empty folders is at ``path`` (Docker creates those for a missing mount source)."""
    return next(_files(path), None) is not None


def _sign(path: Path) -> list[int]:
    st = path.lstat()
    return [st.st_size, st.st_mtime_ns]


def _used_since(path: Path, at: float, sign: list[int] | None = None) -> bool:
    """Return whether a file at or under ``path`` was written, or put there, after ``at``.

    A copy that keeps the times has an old mtime, but not an old ctime. The restore's own rename sets the ctime of
    a file too: ``sign`` is what such a file looked like before it.
    """
    for p in _files(path):
        if p == path and sign is not None and _sign(p) == sign:
            continue
        st = p.lstat()
        if max(st.st_mtime, st.st_ctime) > at:
            return True
    return False


def _remove_empty(path: Path) -> None:
    for base, _, _ in os.walk(path, topdown=False):
        os.rmdir(base)


@dataclass
class AppRecord:
    """One app restore that is moving folders, or was when the manager died."""

    file: Path
    app: str
    job: int | None
    live: Path
    stage: str  # folder names, beside the live folder (inside it when it is a mount point)
    old: str
    mount: bool
    had: list[str] = field(default_factory=list)  # a mount point: the entries moved out
    new: list[str] = field(default_factory=list)  # and the entries moved in
    phase: str = "swap"
    at: float = 0.0
    signs: dict[str, list[int]] = field(default_factory=dict)  # size and mtime of the files among ``new``

    @property
    def where(self) -> Path:
        """Return the folder the stage and the old copy lie in."""
        return self.live if self.mount else self.live.parent

    @property
    def stage_path(self) -> Path:
        """Return the folder with the restored data, until it is in place."""
        return self.where / self.stage

    @property
    def old_path(self) -> Path:
        """Return the folder with the data from before the restore."""
        return self.where / self.old

    def mark(self, phase: str, *, strict: bool = True) -> None:
        """Write the record with ``phase``; the data and the moves before it are made durable first (``sync_all``)."""
        sync_all(self.where, self.live, self.stage_path, self.old_path, strict=strict)
        self.phase, self.at = phase, time.time()
        doc = {"schema": SCHEMA, "app": self.app, "job": self.job, "live": str(self.live), "stage": self.stage,
               "old": self.old, "mount": self.mount, "had": self.had, "new": self.new, "phase": phase,
               "at": self.at, "signs": self.signs}  # fmt: skip
        atomic_write(self.file, json.dumps(doc, sort_keys=True).encode("utf-8"))

    def drop(self) -> None:
        """Remove the record; one that cannot be removed is settled at the next start."""
        try:
            if self.where.is_dir():
                sync_dir(self.where)
            self.file.unlink(missing_ok=True)
            sync_dir(self.file.parent)
        except OSError as exc:
            log.warning("could not remove the restore record %s (%s)", self.file, type(exc).__name__)


def _parse(file: Path) -> AppRecord | None:
    """Return the record in ``file``, or ``None`` when it is not of the form written here."""
    try:
        d = json.loads(file.read_text(encoding="utf-8"))
        if d["schema"] != SCHEMA or d["phase"] not in PHASES or not isinstance(d["mount"], bool):
            return None
        rec = AppRecord(file, d["app"], d["job"], Path(d["live"]), d["stage"], d["old"], d["mount"],
                        list(d["had"]), list(d["new"]), d["phase"], float(d["at"]),
                        dict(d.get("signs") or {}))  # fmt: skip
        ok = (_APP.fullmatch(rec.app) and file.name.startswith(f"{rec.app}.") and rec.live.is_absolute()
              and _STAGE.fullmatch(rec.stage) and _OLD.fullmatch(rec.old)
              and all(isinstance(n, str) and n not in ("", ".", "..") and not re.search(r"[/\\]", n)
                      for n in (*rec.had, *rec.new)))  # fmt: skip
        return rec if ok else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def app_records(root: Path, app_id: str | None = None) -> list[AppRecord]:
    """Return the readable records, newest first (their names end in the time)."""
    try:
        files = [p for p in (Path(root) / DIR).iterdir() if p.name.endswith(".json") and not p.name.startswith(".")]
    except OSError:
        return []
    out = []
    for p in sorted(files, key=lambda p: p.name.rsplit(".", 2)[-2:], reverse=True):
        if app_id is not None and not p.name.startswith(f"{app_id}."):
            continue
        if (rec := _parse(p)) is not None:
            out.append(rec)
        else:
            log.warning("%s is not a restore record of this version; it is left alone", p)
    return out


def begin(root: Path, app_id: str, job: int | None, live: Path, stage: Path, pre: Path, mount: bool,
          keep: tuple[str, ...]) -> AppRecord:  # fmt: skip
    """Write the record of a restore that is about to move ``live`` to ``pre`` and ``stage`` to ``live``.

    ``keep`` holds the name prefixes the swap leaves alone in a mount point. An earlier record of the app is only
    reported from here on: what it would put back is older than what this restore replaces.
    """
    for earlier in app_records(root, app_id):
        if earlier.phase in MOVING:
            earlier.mark("swapped", strict=False)
    folder = Path(root) / DIR
    if not folder.is_dir():
        folder.mkdir(mode=0o700)
        sync_dir(folder.parent)

    def names(d: Path) -> list[str]:
        return sorted(n for n in os.listdir(d) if n not in (stage.name, pre.name) and not n.startswith(keep))

    had, new = (names(live), names(stage)) if mount else ([], [])
    signs = {n: _sign(stage / n) for n in new if (stage / n).is_symlink() or not (stage / n).is_dir()}
    rec = AppRecord(folder / f"{app_id}.{pre.name.rsplit('-', 1)[-1]}.json", app_id, job, live, stage.name, pre.name,
                    mount, had, new, signs=signs)  # fmt: skip
    rec.mark("swap")
    return rec


# -- the start ----------------------------------------------------------------------------------------------------


def _back(rec: AppRecord) -> bool:
    """Put the old folder back; ``False`` (nothing moved) when the app's folder was written to since the cut."""
    live, old, stage = rec.live, rec.old_path, rec.stage_path
    if not rec.mount:
        if exists(live):
            if stage.is_dir():  # the restored copy never got there, so this was made since
                if holds_files(live):
                    return False
                _remove_empty(live)
            elif _used_since(live, rec.at):
                return False
            else:
                os.rename(live, stage)
        os.rename(old, live)
        return True
    # On the way back every old entry had been moved out and the restored app had run: what is here and was not put
    # back yet is from the set or made by that app (a database's side file, say) and must not stay beside old data.
    back = rec.phase == "back"
    out, empty = [], []
    for name in sorted(os.listdir(live)):
        if name in (rec.stage, rec.old) or _OLD.fullmatch(name) or _STAGE.fullmatch(name) or _KEPT.match(name):
            continue
        aside = exists(old / name)
        if name in rec.had and not aside:
            continue  # the old one: never moved, or back already
        if back or (name in rec.new and not exists(stage / name)):
            if _used_since(live / name, rec.at, rec.signs.get(name)):
                return False
            out.append(name)
        elif aside:
            if holds_files(live / name):
                return False
            empty.append(name)
        elif holds_files(live / name):  # made since the cut: a database's side file must not end up beside the old one
            return False
    stage.mkdir(mode=0o700, exist_ok=True)
    for name in out:
        os.rename(live / name, free_name(stage / name))
    for name in empty:
        _remove_empty(live / name)
    for name in sorted(os.listdir(old)):
        os.rename(old / name, live / name)
    old.rmdir()
    return True


def _delete(rec: AppRecord, paths: list[Path]) -> None:
    for p in paths:
        shutil.rmtree(p, ignore_errors=True)
    if not any(exists(p) for p in paths):
        rec.drop()


def _tidy(rec: AppRecord, extra: list[Path]) -> None:
    """Delete the stage (copies only) and ``extra`` in the background: a large folder must not delay the start.

    The stage gets another name first, because a new restore of the same set uses the same one.
    """
    stage = rec.stage_path
    trash = stage.with_name(f"{rec.stage}-{rec.file.name.split('.')[-2]}")
    if stage.is_dir():
        shutil.rmtree(trash, ignore_errors=True)
        os.rename(stage, trash)
    paths = [p for p in (trash, *extra) if exists(p)]
    if not paths:
        rec.drop()
        return
    threading.Thread(target=_delete, args=(rec, paths), name="restore-tidy", daemon=True).start()


def _settle(rt: Any, rec: AppRecord) -> None:
    if rec.mount and not os.path.ismount(rec.live):
        return  # the disk is not there (yet): nothing can be told
    if not rec.old_path.is_dir():
        if holds_files(rec.live):  # nothing was moved, or everything is back
            _tidy(rec, [])
        return
    if rec.phase == "done" and holds_files(rec.live):
        try:
            sync_all(rec.where, rec.live)
        except DiskWriteError as exc:
            log.warning("the restored data of %s may not be whole (%s); the data from before the restore stays in %s",
                        rec.app, exc, rec.old_path)  # fmt: skip
            rec.mark("swapped", strict=False)
            return
        _tidy(rec, [rec.old_path])
    elif rec.phase in MOVING:
        if _back(rec):
            sync_all(rec.where, rec.live, strict=False)  # only copies from the set are deleted
            log.warning("a restore of %s was cut off; its previous config folder is back in %s", rec.app, rec.live)
            activity.record(rt.db, actor="system", action="backup.restore_undone", target=rec.app,
                            detail={"job": rec.job, "folder": str(rec.live)})  # fmt: skip
            _tidy(rec, [])
        else:
            log.warning("a restore of %s was cut off and %s was written to since; the data from before the restore "
                        "stays in %s", rec.app, rec.live, rec.old_path)  # fmt: skip
            rec.mark("swapped", strict=False)


def recover(rt: Any) -> None:
    """Settle what cut-off restores left. Runs before the job workers, so nothing starts an app in between."""
    from stackhull.backups import cut_off_manager

    seen: set[str] = set()
    for rec in app_records(rt.paths.root):
        newest, _ = rec.app not in seen, seen.add(rec.app)
        try:
            if rec.job is not None and rt.runner.is_alive(rec.job):
                continue  # a second manager process: the restore still runs in the first and ends its own record
            if newest:
                _settle(rt, rec)
            elif not exists(rec.old_path) and rec.where.is_dir():
                rec.drop()
        except Exception:  # the record stays: tried again at the next start, and the app is refused until then
            log.exception("settling the cut-off restore of %s failed", rec.app)
    try:
        cut_off_manager.forget_settled(rt.paths.root)
    except Exception:
        log.exception("removing a settled restore record failed")


# -- the refusal and the report -------------------------------------------------------------------------------------


def _unrecorded(live: Path) -> Path | None:
    """Return the newest folder an earlier version's cut-off restore left beside a missing app folder."""
    if exists(live) or not live.parent.is_dir():
        return None
    rx = re.compile(rf"\.(?:{_TAGS})-pre-restore-{re.escape(live.name)}-(?:\d{{8}}T\d{{6}}Z|\d+)")
    found = [p for p in live.parent.iterdir() if rx.fullmatch(p.name) and p.is_dir() and holds_files(p)]
    return max(found, key=lambda p: p.lstat().st_mtime, default=None)


def _by_hand(app_id: str, live: Path, old: Path) -> str:
    if _ROLLBACK.search(old.name):  # its snapshot and record know more than the folder does
        return (f"The config folder {live} of {app_id} is missing: a rollback of its last update was cut off, and {old} "
                f"holds the data from before that rollback. Run `{naming.cmd('update', app_id, '--rollback')}`: it "
                "finishes the rollback and takes what it needs from there. If that is refused, see \"When a rollback "
                "is not possible\" in the documentation.")  # fmt: skip
    return (f"The config folder {live} of {app_id} is missing, and {old} holds its data from before a restore that "
            f"was cut off. Put it back with `mv {shlex.quote(str(old))} {shlex.quote(str(live))}`, then try again. "
            f"To go on without that data, move {old} to another place first.")  # fmt: skip


def _left_by_earlier(rt: Any, app_id: str) -> tuple[Path, Path] | None:
    """Return the app's missing folder and the old one beside it that no record speaks of."""
    try:
        live = Path(rt.settings.paths.config_root) / rt.registry.get(app_id).name
        old = _unrecorded(live)
    except (ValueError, OSError):  # no definition of the app, or a folder that cannot be listed
        return None
    return (live, old) if old is not None else None


def refusal(rt: Any, app_id: str) -> str | None:
    """Return why ``app_id`` may not start, be made anew, updated or restored now, or ``None``."""
    for rec in app_records(rt.paths.root, app_id):
        if not rec.old_path.is_dir():
            continue
        if not rec.mount and not exists(rec.live):
            return _by_hand(app_id, rec.live, rec.old_path)
        if rec.phase in MOVING:
            return (f"A restore of {app_id} was cut off, and {rec.old_path} holds data from before it. Restart "
                    "StackHull (`systemctl restart stackhull`) to put it back, then try again. If this message "
                    f"stays, move the data to {rec.live} by hand and delete {rec.file}.")  # fmt: skip
    found = _left_by_earlier(rt, app_id)
    return _by_hand(app_id, *found) if found is not None else None


def undone(rt: Any, app_id: str) -> bool:
    """Return whether the start put the app's folder back and no job of the app ran since (a start, say)."""
    conn = rt.db.connection()
    row = conn.execute("SELECT detail_json FROM activity WHERE action = 'backup.restore_undone' AND target = ?"
                       " ORDER BY id DESC LIMIT 1", (app_id,)).fetchone()  # fmt: skip
    job = json.loads(row["detail_json"]).get("job") if row is not None else None
    return job is not None and conn.execute("SELECT 1 FROM jobs WHERE app_id = ? AND id > ? LIMIT 1",
                                            (app_id, job)).fetchone() is None  # fmt: skip


def _kept_text(rec: AppRecord) -> str:
    """Say what lies where when both folders are kept."""
    end = f"Check the app, and start it if it is stopped; delete {rec.old_path} when you do not need it any more."
    if not rec.stage_path.is_dir() or not any(rec.stage_path.iterdir()):
        return (f"A restore of {rec.app} did not finish. Its config folder {rec.live} may hold the restored data or a "
                f"mix, and {rec.old_path} holds the data from before the restore. StackHull does not delete it. "
                f"{end}")  # fmt: skip
    if rec.mount:
        return (f"A restore of {rec.app} did not finish. Its config folder {rec.live} holds a mix, {rec.old_path} holds "
                f"the data from before the restore, and {rec.stage_path} the restored data that is not in place. "
                f"StackHull keeps both until {rec.old_path} is gone. {end}")  # fmt: skip
    return (f"A restore of {rec.app} was cut off while its config folder {rec.live} was away, and something has written "
            f"to a new, empty one since. {rec.old_path} holds the data from before the restore, {rec.stage_path} the "
            f"restored data; {rec.live} holds neither. To use one of them, stop the app and put that folder in place of "
            f"{rec.live}. StackHull keeps both until {rec.old_path} is gone. {end}")  # fmt: skip


def reports(rt: Any, installed: list[str]) -> list[dict[str, Any]]:
    """Return what Needs attention says: one entry per old folder, and per app that is refused (``refusal``)."""
    out: list[dict[str, Any]] = []
    conn = rt.db.connection()
    named = set()
    for rec in app_records(rt.paths.root):
        if rec.phase == "done" or not rec.old_path.is_dir() or conn.execute(
                "SELECT 1 FROM jobs WHERE id = ? AND status IN ('queued','running')", (rec.job,)).fetchone():  # fmt: skip
            continue
        text = refusal(rt, rec.app) if rec.app not in named else None
        named.add(rec.app)
        out.append({"app": rec.app, "job": rec.job, "at": rec.at, "folder": rec.old, "what": "restore",
                    "text": text or _kept_text(rec)})  # fmt: skip
    for app_id in installed:
        if app_id not in named and (text := refusal(rt, app_id)) is not None:
            found = _left_by_earlier(rt, app_id)
            what = "rollback" if found is not None and _ROLLBACK.search(found[1].name) else "restore"
            out.append({"app": app_id, "job": None, "at": None, "folder": "", "what": what, "text": text})
    return out
