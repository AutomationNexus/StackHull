"""The restore of StackHull itself, move by move: a record of the moves, and the way on or back after a cut.

``<state>/manager-restore.json`` is written before the first part moves and removed after the last one. While it is
there and parts are moved, the service must not start: it would run on mixed parts or create an empty database.
Where each part is can be read from the disk, so both directions can be cut off and run again.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

from stackhull.backups.cut_off import exists, sync_dir
from stackhull.core import naming
from stackhull.core.atomic import atomic_write

log = logging.getLogger(__name__)

SCHEMA = 1
RECORD = "manager-restore.json"
FINISH = "finish-restore"
_STAGE = re.compile(r"\.restore-\d{8}T\d{6}Z")
_OLD = re.compile(r"\.pre-restore-\d{8}T\d{6}Z")
_PART = re.compile(r"[A-Za-z0-9][\w.-]*")


def _is_side(name: str) -> bool:
    return any(name == f"{db}{s}" for db in (naming.DB_FILE, naming.OLD_DB_FILE) for s in naming.DB_SIDE)


def _free(path: Path) -> Path:
    n, out = 1, path
    while exists(out):
        n += 1
        out = path.with_name(f"{path.name}-{n}")
    return out


@dataclass
class ManagerRecord:
    """The moves of one restore: ``had`` were in place before it, ``new`` come from the set."""

    state: Path
    set_id: str
    stage: str
    old: str
    parts: list[str]
    had: list[str]
    new: list[str]
    phase: str = "move"  # or "back": the previous parts are being put back

    @property
    def file(self) -> Path:
        """Return the record's path."""
        return self.state / RECORD

    @property
    def stage_path(self) -> Path:
        """Return the folder with the parts of the set."""
        return self.state / self.stage

    @property
    def old_path(self) -> Path:
        """Return the folder with the parts from before the restore."""
        return self.state / self.old

    def mark(self, phase: str) -> None:
        """Write the record with ``phase``."""
        sync_dir(self.state)
        self.phase = phase
        doc = {"schema": SCHEMA, "set": self.set_id, "stage": self.stage, "old": self.old, "parts": self.parts,
               "had": self.had, "new": self.new, "phase": phase}  # fmt: skip
        atomic_write(self.file, json.dumps(doc, sort_keys=True).encode("utf-8"))

    def drop(self) -> None:
        """Remove the record once the moves before it are durable."""
        sync_dir(self.state)
        self.file.unlink(missing_ok=True)

    def _is_old(self, name: str) -> bool:
        """Return whether the part in place is the one from before the restore."""
        return name in self.had and exists(self.state / name) and not exists(self.old_path / name)

    def is_cut(self) -> bool:
        """Return whether parts are moved; a record without a move (or with every part back) holds nothing up."""
        if any(exists(self.old_path / n) for n in self.parts):
            return True
        if naming.DB_FILE in self.had and not exists(self.state / naming.DB_FILE):
            return True
        return self.stage_path.is_dir() and any(
            exists(self.state / n) and n not in self.had and not exists(self.stage_path / n) for n in self.new)

    def can_go_on(self) -> bool:
        """Return whether every part of the set is still there."""
        return self.phase == "move" and self.stage_path.is_dir() and all(
            exists(self.stage_path / n) or (exists(self.state / n) and not self._is_old(n)) for n in self.new)

    def place(self) -> None:
        """Move the old parts aside and the set's parts in; run again after a cut, it does what is left.

        The side files go first: one left beside the set's database would damage it. A part that something else
        made after the cut is kept in the old folder under another name.
        """
        self.old_path.mkdir(mode=0o700, exist_ok=True)
        waiting = exists(self.stage_path / naming.DB_FILE)
        for name in sorted(self.parts, key=lambda n: (not _is_side(n), n)):
            live, new = self.state / name, self.stage_path / name
            if self._is_old(name):
                os.rename(live, self.old_path / name)
            elif exists(live) and (exists(new) or (waiting and _is_side(name) and name not in self.new)):
                os.rename(live, _free(self.old_path / f"{name}.made-since"))
            if exists(new):
                os.rename(new, live)

    def go_back(self) -> list[str]:
        """Put the old parts back and return the names that could not be moved.

        What is in place of them goes to the stage. Every part is tried: one failure must not leave the rest.
        """
        stuck = []
        try:
            self.stage_path.mkdir(mode=0o700, exist_ok=True)
        except OSError:
            return list(self.parts)
        for name in self.parts:
            live, old = self.state / name, self.old_path / name
            try:
                if self._is_old(name):
                    continue
                if exists(live):
                    os.rename(live, _free(self.stage_path / name))
                if exists(old):
                    os.rename(old, live)
            except OSError:
                stuck.append(name)
        return stuck


def load(state: Path) -> ManagerRecord | None:
    """Return the record in ``state``; one that is not of the form written here is only logged."""
    file = Path(state) / RECORD
    try:
        d = json.loads(file.read_text(encoding="utf-8"))
        rec = ManagerRecord(Path(state), str(d["set"]), d["stage"], d["old"], list(d["parts"]), list(d["had"]),
                            list(d["new"]), d["phase"])  # fmt: skip
        if (d["schema"] == SCHEMA and rec.phase in ("move", "back") and _STAGE.fullmatch(rec.stage)
                and _OLD.fullmatch(rec.old) and all(_PART.fullmatch(n) for n in rec.parts)
                and {*rec.had, *rec.new} <= set(rec.parts)):  # fmt: skip
            return rec
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    log.warning("%s is not a restore record of this version; it is left alone", file)
    return None


def refusal(state: Path) -> str | None:
    """Return why the service must not start on ``state`` now, or ``None``: a restore of StackHull was cut off."""
    rec = load(state)
    if rec is None:
        _name_unrecorded(Path(state))
        return None
    if not rec.is_cut():
        return None
    on = f", or finish the restore with `{naming.cmd('backup', FINISH, '--go-on')}`" if rec.can_go_on() else ""
    return (f"A restore of StackHull from set {rec.set_id} was cut off, so the service must not start now: its parts "
            f"can be mixed. The previous parts are in {rec.old_path}. As root, put them back with "
            f"`{naming.cmd('backup', FINISH, '--go-back')}`{on}. The apps are not affected. If you already put "
            f"everything back by hand, delete {rec.file} and start the service.")  # fmt: skip


def _name_unrecorded(state: Path) -> None:
    """Log a database that lies only in the folder of an earlier version's cut-off restore; nothing is held up."""
    if exists(state / naming.DB_FILE) or exists(state / naming.OLD_DB_FILE) or not state.is_dir():
        return
    try:
        entries = sorted(state.iterdir())
    except OSError:
        return
    for p in entries:
        if _OLD.fullmatch(p.name) and (p / naming.DB_FILE).is_file():
            log.error("%s has no database, but %s holds one from before a restore. If that restore was cut off, stop "
                      "the service and move the parts back from there.", state, p)  # fmt: skip


def forget_settled(state: Path) -> None:
    """Remove a record that holds nothing up. Only the running service calls this: no restore runs beside it."""
    rec = load(state)
    if rec is not None and not rec.is_cut():
        rec.drop()
