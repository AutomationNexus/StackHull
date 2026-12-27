"""Read a SQLite database that an app is using, without touching the app's files.

SQLite itself would open (and may create, resize or take over) the ``-wal`` and ``-shm`` files beside the database. So
the database and its write-ahead log are copied into a private folder and only the copy is opened.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from stackhull.core import naming
from stackhull.core.limitedread import copy_fd, open_below

LIMIT = 4 << 30
TRIES, WAIT_S = 3, 1.0
READ_S = 60.0  # for everything that is asked of the copy
_JOURNAL = bytes.fromhex("d9d505f920a163d7")  # how a rollback journal in use starts


class CopyError(OSError):
    """There was no usable copy; the text says why."""


def _state(base: str | Path, rel: str) -> tuple[int, ...]:
    fd = open_below(base, rel)
    try:
        st = os.fstat(fd)
        return st.st_ino, st.st_size, st.st_mtime_ns
    finally:
        os.close(fd)


def _in_transaction(base: str | Path, rel: str) -> bool:
    """Say whether the app writes with a rollback journal now: the database then holds rows it may still take back.

    With ``journal_mode=PERSIST`` the file stays after a transaction, with zeros for its header.
    """
    try:
        fd = open_below(base, f"{rel}-journal")
    except FileNotFoundError:
        return False
    try:
        return os.read(fd, len(_JOURNAL)) == _JOURNAL
    finally:
        os.close(fd)


def read_copy(base: str | Path, rel: str, read: Callable[[sqlite3.Connection], Any]) -> Any:
    """Return ``read(connection)`` on a private copy of the database ``base/rel``.

    The log is copied after the database, and the pair counts only when the database did not change meanwhile: a
    half-written end of the log is dropped by SQLite, a database that moved on below its log is not. The ``-shm`` file
    is not copied; SQLite builds a new one from the log. A database with a rollback journal in use is not read either.
    The copy is the app's data, not ours: nothing in its schema may run a function with side effects, and the reading
    ends after ``READ_S``.

    Raises
    ------
    CopyError
        The database kept changing, the copy is not a readable database, or reading it took too long.
    OSError
        The file is absent, too large, a link or not a regular file.
    """
    with tempfile.TemporaryDirectory(prefix=f"{naming.PREFIX}db-") as tmp:  # mode 0700
        copy = Path(tmp) / "db"
        wal = Path(tmp) / "db-wal"
        for attempt in range(TRIES):
            if attempt:
                time.sleep(WAIT_S)
            if _in_transaction(base, rel):
                continue
            before = _state(base, rel)
            copy_fd(open_below(base, rel), copy, LIMIT, rel)
            wal.unlink(missing_ok=True)
            try:
                copy_fd(open_below(base, f"{rel}-wal"), wal, LIMIT, f"{rel}-wal")
            except FileNotFoundError:
                pass
            if _state(base, rel) == before and not _in_transaction(base, rel):
                break
        else:
            raise CopyError("the database kept changing while it was copied")
        end = time.monotonic() + READ_S
        try:
            with closing(sqlite3.connect(copy)) as con:
                con.set_progress_handler(lambda: time.monotonic() > end, 10_000)  # true ends the statement
                con.execute("PRAGMA query_only=1")
                con.execute("PRAGMA trusted_schema=0")
                return read(con)
        except sqlite3.Error as exc:
            if time.monotonic() > end:
                raise CopyError(f"reading the database took more than {READ_S:.0f} seconds") from None
            raise CopyError(f"the database could not be read ({type(exc).__name__})") from None
