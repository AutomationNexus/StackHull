"""Close the record of a self-update or rollback whose finisher is gone (a power cut, a kill, a server restart).

The finisher writes its outcome itself, and systemd starts it again when it dies. Neither survives a restart of
the server: then the record would read ``running`` for good. The version that runs now is the evidence of how it
ended, so the record is closed by it, with the reason ``interrupted``. ``collect_results`` reports it as any other.

Nothing is touched while a finisher may be alive: its unit must read ``inactive`` or ``failed``, and the self-update
lock must be free. An answer systemd does not give counts as alive.
"""

from __future__ import annotations

import contextlib
import json
import logging
import sqlite3
import time
from pathlib import Path
from typing import Any

from stackhull import __version__
from stackhull.core import naming
from stackhull.core.locks import LockBusy, acquire
from stackhull.core.paths import StatePaths
from stackhull.core.systemd import Systemd
from stackhull.updates import selfupdate

log = logging.getLogger(__name__)

REASON = "interrupted"
GONE = ("inactive", "failed")  # what systemd says of a unit that is over, or that it does not know


def _open_records(paths: StatePaths) -> list[dict[str, Any]]:
    """Return the records a finisher began and did not end, oldest first."""
    out = []
    for doc in selfupdate.all_results(paths):
        if doc.get("state") == "running":
            out.append(doc)
        elif doc.get("state") == "pending" and "finisher" in doc:
            with contextlib.suppress(TypeError, ValueError):  # its first line is written before it has the lock
                if time.time() - float(doc["finisher"]) >= selfupdate.FINISHER_WAIT:
                    out.append(doc)
    return out


def _finisher_gone(doc: dict[str, Any], systemd: Systemd) -> bool:
    name = naming.selfrollback_unit if doc["kind"] == "rollback" else naming.selfupdate_unit
    try:
        return systemd.show(f"{name(doc['ts'])}.service", "ActiveState").get("ActiveState") in GONE
    except Exception as exc:  # no systemd, no answer: never guess
        log.debug("the finisher's unit could not be read (%s)", type(exc).__name__)
        return False


def copy_is_whole(path: Path) -> bool:
    """Return True when the copy at ``path`` passes SQLite's own check and holds a StackHull database (read-only).

    SQLite reads a file of 0 bytes as a good, empty database, so the migration ids every release writes must be there.
    """
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            if str(conn.execute("PRAGMA quick_check(1)").fetchone()[0]) != "ok":
                return False
            return conn.execute("SELECT 1 FROM schema_version LIMIT 1").fetchone() is not None
        finally:
            conn.close()
    except (sqlite3.Error, OSError, ValueError):
        return False


def _same(version: Any, running: str) -> bool:
    try:
        return selfupdate.version_key(str(version)) == selfupdate.version_key(running)
    except selfupdate.SelfUpdateError:
        return False


def _changes_missing(paths: StatePaths, ts: str) -> bool:
    """Return True when the live database lacks the newest row of the copy the rollback ``ts`` made of it.

    Then the cut came after the database of before the update was put back. The rows are compared, not the record: the
    finisher may have died between a step and the line that says so.
    """
    copy = selfupdate.db_backup(paths, ts)
    if not copy.is_file() or not copy_is_whole(copy):
        return False
    try:
        with (contextlib.closing(sqlite3.connect(copy.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as kept,
              contextlib.closing(sqlite3.connect(paths.db.resolve().as_uri() + "?mode=ro", uri=True)) as live):  # fmt: skip
            for last, same in (("SELECT id, ts FROM activity ORDER BY id DESC LIMIT 1",
                                "SELECT 1 FROM activity WHERE id = ? AND ts = ?"),
                               ("SELECT id, created_at FROM jobs ORDER BY id DESC LIMIT 1",
                                "SELECT 1 FROM jobs WHERE id = ? AND created_at = ?")):  # fmt: skip
                row = kept.execute(last).fetchone()
                if row and live.execute(same, row).fetchone() is None:
                    return True
    except sqlite3.Error as exc:
        log.warning("the database could not be compared with its copy (%s)", type(exc).__name__)
    return False


def _verdict(paths: StatePaths, doc: dict[str, Any], running: str, newest: bool) -> dict[str, Any]:
    """Return the fields that close ``doc``: the version that runs now tells how the ``newest`` one ended.

    It tells nothing of an older one: a later try may have installed that version. So an older one is ``failed``, and
    counts against its release only when the new version was given up (``undoing``).
    """
    ended = {"reason": REASON, "finished": time.time()}
    if doc["kind"] == "rollback" and _same(doc.get("from"), running) and _changes_missing(paths, str(doc["ts"])):
        copy = selfupdate.db_backup(paths, str(doc["ts"]))
        ended["changes_in"] = f"selfupdate/{doc['ts']}/{copy.name}"
        ended["message"] = ("The rollback was cut off: the newer version runs on the database from before the update, and "
                            f"the changes made since then are only in {ended['changes_in']} in the state folder.")
    if not newest:
        return {**ended, "state": "failed", **({} if doc.get("undoing") else {"swapped": False})}
    if _same(doc.get("to"), running):
        if doc["kind"] == "update" and doc.get("had_db"):
            copy = selfupdate.db_backup(paths, str(doc["ts"]))
            if copy.is_file() and not copy_is_whole(copy):
                ended["copy_damaged"] = True  # the cut came before it was on disk: ``preview`` refuses it
        return {**ended, "state": "ok"}
    if doc["kind"] == "update" and _same(doc.get("from"), running) and not doc.get("undoing"):
        ended["swapped"] = False  # the new version never ran: this says nothing against the release
    return {**ended, "state": "failed"}


def close_interrupted(rt: Any, systemd: Systemd | None = None, running: str | None = None) -> int:
    """Close every record whose finisher is gone and return how many; the caller collects them.

    The caller is the running service, so ``running`` is a version that came up. An update that reached its version
    is ``ok``, which keeps the manual rollback possible; every other end is ``failed``. Only the newest record, open
    or not, is judged by that version.
    """
    paths: StatePaths = rt.paths
    running = running or __version__
    n = 0
    newest = [(d["ts"], d["kind"]) for d in selfupdate.all_results(paths)][-1:]
    for found in _open_records(paths):
        if not _finisher_gone(found, systemd or Systemd()):
            continue
        rollback = found["kind"] == "rollback"
        try:
            with acquire(selfupdate.LOCK, timeout=0, owner="selfupdate.close_interrupted", paths=paths):
                path = selfupdate.result_file(paths, found["ts"], rollback=rollback)
                doc = json.loads(path.read_text(encoding="utf-8"))  # again, now that nothing else writes it
                if doc.get("state") != found["state"]:
                    continue
                ended = _verdict(paths, {**doc, "ts": found["ts"], "kind": found["kind"]}, running,
                                 (found["ts"], found["kind"]) in newest)  # fmt: skip
                if rollback and ended["state"] == "ok" and doc.get("update_ts"):
                    selfupdate._save(paths, str(doc["update_ts"]), reverted=found["ts"])
                (selfupdate.save_rollback if rollback else selfupdate._save)(paths, found["ts"], **ended)
                with contextlib.suppress(OSError):  # a full copy of the database, left by a cut in the way back
                    paths.db.with_name(f"{naming.DB_FILE}.restore").unlink(missing_ok=True)
        except LockBusy:
            continue
        except (OSError, ValueError, selfupdate.SelfUpdateError):
            log.exception("the interrupted self-update record %s could not be closed", found["ts"])
            continue
        log.warning("self-update %s was interrupted; version %s runs, so it is closed as %s",
                    found["ts"], running, ended["state"])  # fmt: skip
        n += 1
    return n
