"""The one-time rename of stored files: the database and its side files, under a journal.

Runs before the database is opened. A host that holds only the pre-rename ``cs.db`` adopts it by
renaming the file and its ``-wal``/``-shm``/``-journal`` side files, in a journal recorded in the
state dir, so that a crash resumes instead of leaving the manager to create an empty new database
beside the real old one. Two databases fail closed unless the journal shows an adoption already
ran: then the old file was restored by the previous release's failed-update rollback, which knows
nothing of the new name, so the leftover is kept aside and the restored database is adopted again.
An unrecognised ``*.db`` always fails closed: nothing is picked silently. The database copy a
self-update keeps beside the old file is resolved separately, by the only database in its
directory (``updates.selfupdate.db_backup``).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path
import sqlite3

from stackhull.core import naming
from stackhull.core.atomic import atomic_write
from stackhull.core.paths import ensure_dir

log = logging.getLogger(__name__)

JOURNAL_NAME = "rename.json"
JOURNAL_SCHEMA = 1
_STATES = ("pending", "done")
# A pre-migration copy kept for a manual rollback (D6-d); it is never the live database.
_KEPT_SUFFIX = ".pre-hull.db"
# The set left by an adoption the previous release rolled back; kept, never live, never scanned.
_SUPERSEDED = ".superseded"


class StateMigrationError(RuntimeError):
    """The stored files cannot be renamed safely; the message says why, and nothing was guessed."""


def _reason(detail: str) -> str:
    return f"state_migration: {detail}"


def _side_files(path: Path) -> list[Path]:
    return [path.with_name(f"{path.name}{suffix}") for suffix in naming.DB_SIDE]


def _present(paths: list[Path]) -> list[Path]:
    return [path for path in paths if path.exists()]


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _unknown_databases(root: Path, known: set[str]) -> list[str]:
    """Return the names of top-level ``*.db`` files (and their side files) that are not recognised."""
    out: list[str] = []
    for entry in root.iterdir():
        name = entry.name
        base = next((name[: -len(suffix)] for suffix in naming.DB_SIDE if name.endswith(suffix)), name)
        if not base.endswith(".db") or base in known or base.endswith(_KEPT_SUFFIX):
            continue
        out.append(name)
    return sorted(out)


def _refuse_unknown(root: Path) -> None:
    unknown = _unknown_databases(root, {naming.DB_FILE, naming.OLD_DB_FILE})
    if unknown:
        raise StateMigrationError(
            _reason(f"{root} holds {', '.join(unknown)}; refusing to open or create {naming.DB_FILE} "
                    "beside a database it does not recognise")
        )


def _load(path: Path) -> dict[str, object] | None:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise StateMigrationError(_reason(f"cannot read {path} ({type(exc).__name__})")) from None
    try:
        doc = json.loads(raw)
    except ValueError:
        raise StateMigrationError(_reason(f"{path} is not a valid migration journal")) from None
    if not isinstance(doc, dict) or doc.get("schema") != JOURNAL_SCHEMA:
        raise StateMigrationError(
            _reason(f"{path} was written by another release (schema {doc.get('schema') if isinstance(doc, dict) else '?'}); "
                    "upgrade this host with that release, or inspect the file")
        )
    if doc.get("state") not in _STATES:
        raise StateMigrationError(_reason(f"{path} has an unknown state {doc.get('state')!r}"))
    return doc


def _jot(path: Path, state: str, old: Path, new: Path, started: str | None = None) -> None:
    ensure_dir(path.parent)
    doc = {"schema": JOURNAL_SCHEMA, "state": state, "started": started or _now(), "updated": _now(),
           "old": old.name, "new": new.name}  # fmt: skip
    atomic_write(path, json.dumps(doc, sort_keys=True).encode("utf-8"), 0o600)


def _move_sides(old: Path, new: Path, journal: Path, started: str | None) -> None:
    """Move the side files the rename has not moved yet; two files of one name fail closed."""
    for source, target in zip(_side_files(old), _side_files(new), strict=True):
        if not source.exists():
            continue
        if target.exists():
            raise StateMigrationError(
                _reason(f"both {source.name} and {target.name} exist; the database and its side files "
                        "cannot be mapped safely")
            )
        os.replace(source, target)
        log.warning("renamed %s to %s", source.name, target.name)


def existing_db(root: Path) -> Path:
    """Return the database the host has now: the new name, else the old one (the new name when neither)."""
    root = Path(root)
    new, old = root / naming.DB_FILE, root / naming.OLD_DB_FILE
    return new if new.exists() or not old.exists() else old


def _keep_copy(old: Path, root: Path) -> Path:
    """Copy the pre-rename database set beside it under the kept suffix, verify it, and return its path.

    The copy is a byte copy of the main file and every side file it has: the first boot after an
    update owns the database, so the set is consistent, and the originals stay exactly as the
    previous release left them. The copy is then opened (which recovers a WAL left by a crash) and
    refused unless ``quick_check`` answers ``ok``, so the first-boot rename always has a verified
    database to fall back on even on a host that did not arrive through ``self-update``. An existing
    copy is reused: a resumed run must never overwrite the earlier, pre-migration state.
    """
    target = root / f"{old.name}{_KEPT_SUFFIX}"
    if target.is_file():
        return target
    ensure_dir(root)
    try:
        shutil.copy2(old, target, follow_symlinks=True)
        for suffix in naming.DB_SIDE:
            side = old.with_name(f"{old.name}{suffix}")
            if side.is_file():
                shutil.copy2(side, target.with_name(f"{target.name}{suffix}"))
    except OSError as exc:
        raise StateMigrationError(_reason(f"cannot copy {old.name} before the rename ({exc})")) from None
    check = sqlite3.connect(target)  # read-write: the copy may hold a WAL that needs recovery
    try:
        verdict = check.execute("PRAGMA quick_check").fetchone()
    except sqlite3.Error as exc:
        raise StateMigrationError(_reason(f"the copy of {old.name} is unreadable ({exc})")) from None
    finally:
        check.close()
    if not verdict or verdict[0] != "ok":
        raise StateMigrationError(_reason(f"the copy of {old.name} failed quick_check ({verdict[0] if verdict else 'no answer'})"))
    log.warning("kept %s before the rename", target.name)
    return target


def _set_aside(root: Path, main: Path) -> Path:
    """Move a database set aside under ``<name>.superseded-<stamp>``; return the main file's new path.

    The stamp keeps a second recovery from overwriting the first; nothing is deleted.
    """
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    target = root / f"{main.name}{_SUPERSEDED}-{stamp}"
    attempt = 1
    while target.exists():  # a second recovery within the same second never overwrites the first
        attempt += 1
        target = root / f"{main.name}{_SUPERSEDED}-{stamp}-{attempt}"
    os.replace(main, target)
    for side in _side_files(main):
        if side.exists():
            os.replace(side, target.with_name(f"{target.name}{side.name[len(main.name):]}"))
    return target


def adopt_database(root: Path) -> Path:
    """Adopt a pre-rename database into the new name; return the live database path.

    Idempotent and resumable: a pending journal completes the side files the previous run did not
    move. A crash never leaves the manager with an empty new database beside a populated old one:
    the main file is renamed first, and every later start finishes the side files before opening.
    """
    root = Path(root)
    new, old = root / naming.DB_FILE, root / naming.OLD_DB_FILE
    journal = root / "migration" / JOURNAL_NAME
    _refuse_unknown(root)
    state = _load(journal)
    started = str(state["started"]) if state is not None else None
    old_any = old.exists() or bool(_present(_side_files(old)))
    new_any = new.exists() or bool(_present(_side_files(new)))
    if not old_any and not new_any:
        if state is not None and state.get("state") == "pending":
            raise StateMigrationError(
                _reason("the migration journal is pending but neither database exists; inspect the state dir")
            )
        return new
    if old.exists() and new.exists():
        if state is None:
            raise StateMigrationError(
                _reason(f"both {old.name} and {new.name} exist; refusing to pick one")
            )
        # The journal proves an adoption ran here, so the old file was renamed away and has
        # reappeared since. Only the previous release's failed update puts it back: its finisher
        # restores the pre-update database under the old name and cannot know the new one, which
        # it leaves behind. Keep that leftover aside and adopt the restored database again, so
        # the update loop resumes instead of failing every run on the same pair.
        try:
            kept = _set_aside(root, new)
        except OSError as exc:
            raise StateMigrationError(_reason(f"cannot set {new.name} aside ({exc})")) from None
        log.warning(
            "both %s and %s exist although an adoption ran: the previous release's failed update "
            "restored %s after the rename, so %s is its leftover; kept it as %s and adopting %s again",
            old.name, new.name, old.name, new.name, kept.name, old.name,
        )
        state = None  # this start is a fresh adoption: re-journal it below
    if not old.exists() and not new.exists():
        base = old if _present(_side_files(old)) else new
        raise StateMigrationError(
            _reason(f"{base.name} side files exist without {base.name}; refusing to map them onto another database")
        )
    if new.exists():
        # A previous run renamed the main file but crashed before the side files moved: finish it.
        _jot(journal, "pending", old, new, started)
        _move_sides(old, new, journal, started)
        _jot(journal, "done", old, new, started)
        return new
    if state is not None and state.get("state") == "done":
        raise StateMigrationError(
            _reason(f"{old.name} is present although the journal says the rename finished; "
                    "inspect the state dir before starting the manager")
        )
    _jot(journal, "pending", old, new, started)  # before the first rename, so a crash resumes
    _keep_copy(old, root)  # verified, and only on the run that is still about to rename
    try:
        os.replace(old, new)
    except FileNotFoundError:  # another process (or a resumed run) already renamed it
        if not new.exists():
            raise StateMigrationError(_reason(f"{old.name} disappeared during the rename")) from None
    else:
        log.warning("renamed %s to %s", old.name, new.name)
    _move_sides(old, new, journal, started)
    _jot(journal, "done", old, new, started)
    return new
