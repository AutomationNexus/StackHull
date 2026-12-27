"""Reading another app's SQLite database from a private copy."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import time
from contextlib import closing

import pytest

from stackhull.core import sqlitecopy


@pytest.fixture
def db(tmp_path):
    with closing(sqlite3.connect(tmp_path / "a.db", isolation_level=None)) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA wal_autocheckpoint=0")
        con.execute("CREATE TABLE t (n)")
        con.execute("INSERT INTO t VALUES (1)")
        yield con


def numbers(con):
    return [r[0] for r in con.execute("SELECT n FROM t")]


def snapshot(folder):
    return {e.name: (e.stat().st_ino, e.stat().st_size, e.stat().st_mtime_ns) for e in os.scandir(folder)}


def test_it_sees_what_is_only_in_the_log_and_changes_no_file(db, tmp_path):
    assert (tmp_path / "a.db-wal").stat().st_size > 0
    before = snapshot(tmp_path)
    assert sqlitecopy.read_copy(tmp_path, "a.db", numbers) == [1]
    assert snapshot(tmp_path) == before
    db.execute("INSERT INTO t VALUES (2)")  # the app can go on
    assert sqlitecopy.read_copy(tmp_path, "a.db", numbers) == [1, 2]


def test_it_makes_no_log_beside_a_closed_database(tmp_path):
    with closing(sqlite3.connect(tmp_path / "a.db")) as con:
        con.execute("CREATE TABLE t (n)")
        con.commit()
    assert sqlitecopy.read_copy(tmp_path, "a.db", numbers) == []
    assert [e.name for e in os.scandir(tmp_path)] == ["a.db"]


def test_the_copy_is_removed_and_is_read_only(db, tmp_path, monkeypatch):
    made = []
    real = tempfile.TemporaryDirectory
    monkeypatch.setattr(sqlitecopy.tempfile, "TemporaryDirectory", lambda **kw: made.append(real(**kw)) or made[-1])
    with pytest.raises(sqlitecopy.CopyError):
        sqlitecopy.read_copy(tmp_path, "a.db", lambda con: con.execute("DELETE FROM t"))
    assert len(made) == 1 and not os.path.exists(made[0].name)


def test_a_database_that_keeps_changing_is_an_error(db, tmp_path, monkeypatch):
    states = iter(range(100))
    monkeypatch.setattr(sqlitecopy, "WAIT_S", 0)
    monkeypatch.setattr(sqlitecopy, "_state", lambda base, rel: (next(states), 0))
    with pytest.raises(sqlitecopy.CopyError, match="kept changing"):
        sqlitecopy.read_copy(tmp_path, "a.db", numbers)


def test_rows_of_an_open_transaction_are_not_read(tmp_path, monkeypatch):
    """With a rollback journal the database itself holds rows that the app may still take back."""
    waits = []
    with closing(sqlite3.connect(tmp_path / "a.db", isolation_level=None)) as con:
        con.execute("PRAGMA journal_mode=DELETE")
        con.execute("PRAGMA cache_size=1")
        con.execute("CREATE TABLE t (n, x)")
        con.execute("BEGIN")
        con.execute("INSERT INTO t VALUES (1, randomblob(300000))")
        assert (tmp_path / "a.db").stat().st_size > 100_000  # the row is in the file, and not committed
        monkeypatch.setattr(sqlitecopy.time, "sleep", waits.append)
        with pytest.raises(sqlitecopy.CopyError, match="kept changing"):
            sqlitecopy.read_copy(tmp_path, "a.db", numbers)
        assert waits == [sqlitecopy.WAIT_S] * (sqlitecopy.TRIES - 1)
        monkeypatch.setattr(sqlitecopy.time, "sleep", lambda s: con.execute("COMMIT") if con.in_transaction else None)
        assert sqlitecopy.read_copy(tmp_path, "a.db", numbers) == [1]  # it was done by the next try


def test_the_journal_that_persist_leaves_is_no_open_transaction(tmp_path):
    with closing(sqlite3.connect(tmp_path / "a.db", isolation_level=None)) as con:
        con.execute("PRAGMA journal_mode=PERSIST")
        con.execute("CREATE TABLE t (n)")
        con.execute("INSERT INTO t VALUES (1)")
        assert (tmp_path / "a.db-journal").stat().st_size > 0
        assert sqlitecopy.read_copy(tmp_path, "a.db", numbers) == [1]


def test_a_reading_that_never_ends_is_ended(db, tmp_path, monkeypatch):
    monkeypatch.setattr(sqlitecopy, "READ_S", 0.3)
    endless = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT count(*) FROM n"
    start = time.monotonic()
    with pytest.raises(sqlitecopy.CopyError, match="took more than"):
        sqlitecopy.read_copy(tmp_path, "a.db", lambda con: con.execute(endless).fetchall())
    assert time.monotonic() - start < 30


def test_what_is_no_database_or_absent_is_an_error(tmp_path):
    (tmp_path / "a.db").write_bytes(b"not a database, but long enough to look like something" * 20)
    with pytest.raises(sqlitecopy.CopyError):
        sqlitecopy.read_copy(tmp_path, "a.db", numbers)
    with pytest.raises(FileNotFoundError):
        sqlitecopy.read_copy(tmp_path, "b.db", numbers)
