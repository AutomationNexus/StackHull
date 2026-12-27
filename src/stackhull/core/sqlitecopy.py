"""Read a SQLite database that an app is using, without touching the app's files.

SQLite itself would open (and may create, resize or take over) the ``-wal`` and ``-shm`` files beside the database. So
the database and its write-ahead log are copied into a private folder and only the copy is opened.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from stackhull.core import naming
from stackhull.core.limitedread import copy_fd, open_below

LIMIT = 4 << 30
TRIES = 3


class CopyError(OSError):
    """There was no usable copy; the text says why."""


def _state(base: str | Path, rel: str) -> tuple[int, ...]:
    fd = open_below(base, rel)
    try:
        st = os.fstat(fd)
        return st.st_ino, st.st_size, st.st_mtime_ns
    finally:
        os.close(fd)


def read_copy(base: str | Path, rel: str, read: Callable[[sqlite3.Connection], Any]) -> Any:
    """Return ``read(connection)`` on a private copy of the database ``base/rel``.

    The log is copied after the database, and the pair counts only when the database did not change meanwhile: a
    half-written end of the log is dropped by SQLite, a database that moved on below its log is not. The ``-shm`` file
    is not copied; SQLite builds a new one from the log.

    Raises
    ------
    CopyError
        The database kept changing, or the copy is not a readable database.
    OSError
        The file is absent, too large, a link or not a regular file.
    """
    with tempfile.TemporaryDirectory(prefix=f"{naming.PREFIX}db-") as tmp:  # mode 0700
        copy = Path(tmp) / "db"
        wal = Path(tmp) / "db-wal"
        for _ in range(TRIES):
            before = _state(base, rel)
            copy_fd(open_below(base, rel), copy, LIMIT, rel)
            wal.unlink(missing_ok=True)
            try:
                copy_fd(open_below(base, f"{rel}-wal"), wal, LIMIT, f"{rel}-wal")
            except FileNotFoundError:
                pass
            if _state(base, rel) == before:
                break
        else:
            raise CopyError("the database kept changing while it was copied")
        try:
            with closing(sqlite3.connect(copy)) as con:
                con.execute("PRAGMA query_only=1")
                return read(con)
        except sqlite3.Error as exc:
            raise CopyError(f"the database could not be read ({type(exc).__name__})") from None
