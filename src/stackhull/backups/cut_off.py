"""App restores that were cut off: the record a restore keeps while it moves folders, and what follows from it.

A restore writes ``<state>/restores/<app>.<time>.json`` before its first move and drops it once the old folder is
gone or back in place. A record that is still there at the start belongs to a restore the manager died in:

* ``swap`` or ``back``: the moves had not ended. The old folder goes back, unless something wrote to the app's
  folder since then; that is never replaced, only reported.
* ``swapped``: the restored data is in place and was not checked yet. Both folders stay, the old one is reported.
* ``done``: the restored app was healthy, only the old copy was still being deleted. The deletion is finished.

Only records of the form written here are acted on. A folder without one (an earlier version left it) is never
moved; it is named, and an app whose own folder is missing beside it is not started on an empty one.
"""

from __future__ import annotations

import contextlib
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


def _used_since(path: Path, at: float) -> bool:
    return any(p.lstat().st_mtime > at for p in _files(path))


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

    @property
    def where(self) -> Path:
        """Return the folder the stage and the old copy lie in."""
        return self.live if self.mount else self.live.parent

    @property
    def old_path(self) -> Path:
        """Return the folder with the data from before the restore."""
        return self.where / self.old

    def mark(self, phase: str) -> None:
        """Write the record with ``phase``; the moves before it are made durable first."""
        if self.where.is_dir():
            sync_dir(self.where)
        self.phase, self.at = phase, time.time()
        doc = {"schema": SCHEMA, "app": self.app, "job": self.job, "live": str(self.live), "stage": self.stage,
               "old": self.old, "mount": self.mount, "had": self.had, "new": self.new, "phase": phase,
               "at": self.at}  # fmt: skip
        atomic_write(self.file, json.dumps(doc, sort_keys=True).encode("utf-8"))

    def drop(self) -> None:
        """Remove the record; one that cannot be removed is settled at the next start."""
        try:
            if self.where.is_dir():
                sync_dir(self.where)
            self.file.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("could not remove the restore record %s (%s)", self.file, type(exc).__name__)


def _parse(file: Path) -> AppRecord | None:
    """Return the record in ``file``, or ``None`` when it is not of the form written here."""
    try:
        d = json.loads(file.read_text(encoding="utf-8"))
        if d["schema"] != SCHEMA or d["phase"] not in PHASES or not isinstance(d["mount"], bool):
            return None
        rec = AppRecord(file, d["app"], d["job"], Path(d["live"]), d["stage"], d["old"], d["mount"],
                        list(d["had"]), list(d["new"]), d["phase"], float(d["at"]))  # fmt: skip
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
            earlier.mark("swapped")
    folder = Path(root) / DIR
    if not folder.is_dir():
        folder.mkdir(mode=0o700)
        sync_dir(folder.parent)

    def names(d: Path) -> list[str]:
        return sorted(n for n in os.listdir(d) if n not in (stage.name, pre.name) and not n.startswith(keep))

    rec = AppRecord(folder / f"{app_id}.{pre.name.rsplit('-', 1)[-1]}.json", app_id, job, live, stage.name, pre.name,
                    mount, names(live) if mount else [], names(stage) if mount else [])  # fmt: skip
    rec.mark("swap")
    return rec


# -- the start ----------------------------------------------------------------------------------------------------


def _back(rec: AppRecord) -> bool:
    """Put the old folder back; ``False`` (nothing moved) when the app's folder was written to since the cut."""
    live, old, stage = rec.live, rec.old_path, rec.where / rec.stage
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
    out, empty = [], []
    for name in sorted(os.listdir(live)):
        if name in (rec.stage, rec.old) or _OLD.fullmatch(name) or _STAGE.fullmatch(name):
            continue
        aside = exists(old / name)
        if name in rec.had and not aside:
            continue  # the old one: never moved, or back already
        if name in rec.new and not exists(stage / name):
            if _used_since(live / name, rec.at):
                return False
            out.append(name)
        elif aside:
            if holds_files(live / name):
                return False
            empty.append(name)
    stage.mkdir(mode=0o700, exist_ok=True)
    for name in out:
        os.rename(live / name, stage / name)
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
    stage = rec.where / rec.stage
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
        _tidy(rec, [rec.old_path])
    elif rec.phase in MOVING:
        if _back(rec):
            sync_dir(rec.where)
            log.warning("a restore of %s was cut off; its previous config folder is back in %s", rec.app, rec.live)
            activity.record(rt.db, actor="system", action="backup.restore_undone", target=rec.app,
                            detail={"job": rec.job, "folder": str(rec.live)})  # fmt: skip
            _tidy(rec, [])
        else:
            log.warning("a restore of %s was cut off and %s was written to since; the data from before the restore "
                        "stays in %s", rec.app, rec.live, rec.old_path)  # fmt: skip
            rec.mark("swapped")


def recover(rt: Any) -> None:
    """Settle what cut-off restores left. Runs before the job workers, so nothing starts an app in between."""
    from stackhull.backups import cut_off_manager

    seen: set[str] = set()
    for rec in app_records(rt.paths.root):
        newest, _ = rec.app not in seen, seen.add(rec.app)
        try:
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
    return (f"The config folder {live} of {app_id} is missing, and {old} holds its data from before a restore that "
            f"was cut off. Put it back with `mv {shlex.quote(str(old))} {shlex.quote(str(live))}`, then try again. "
            f"To go on without that data, move {old} to another place first.")  # fmt: skip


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
    try:
        live = Path(rt.settings.paths.config_root) / rt.registry.get(app_id).name
        old = _unrecorded(live)
    except (ValueError, OSError):  # no definition of the app, or a folder that cannot be listed
        return None
    return _by_hand(app_id, live, old) if old is not None else None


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
        out.append({"app": rec.app, "job": rec.job, "at": rec.at, "folder": rec.old, "text": text or (
            f"A restore of {rec.app} did not finish. Its config folder {rec.live} may hold the restored data or a mix, "
            f"and {rec.old_path} holds the data from before the restore. StackHull does not delete it. Check the app; "
            "delete that folder when you do not need it any more.")})  # fmt: skip
    for app_id in installed:
        if app_id not in named and (text := refusal(rt, app_id)) is not None:
            out.append({"app": app_id, "job": None, "at": None, "folder": "", "text": text})
    return out
