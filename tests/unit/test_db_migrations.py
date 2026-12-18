import re
import sqlite3
from importlib import resources

import pytest

from stackhull.core.db import Database, DatabaseTooNew, load_migrations


@pytest.fixture
def db(state_dir):
    d = Database(state_dir.db)
    yield d
    d.close()


def test_migrate_twice_is_noop(db):
    assert db.migrate() == [20, 80, 120, 150, 160, 180, 210, 230, 240, 251, 330, 350, 490, 530, 540, 620, 670, 1590, 1870, 1890, 1900, 1920, 1960, 1980, 2000, 2010, 2020, 2030, 2040, 2050, 2051, 2060, 2061, 2062, 2063, 2070, 2080, 2090, 2100, 2110, 2120, 2130, 2140, 2150, 2160, 2170, 2180, 2190, 2200, 2210, 2220, 2221, 2222]
    assert db.migrate() == []
    tables = {r[0] for r in db.connection().execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"schema_version", "settings", "secrets_index", "activity"} <= tables


def test_failed_migration_leaves_no_trace(db):
    broken = [(1, "CREATE TABLE ok_table(x); CREATE TABLE ok_table(x);")]
    with pytest.raises(sqlite3.OperationalError):
        db.migrate([*load_migrations(), (30, broken[0][1])])
    conn = db.connection()
    assert not conn.in_transaction
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert "ok_table" not in names
    assert [r[0] for r in conn.execute("SELECT version FROM schema_version")] == [20]


def test_unknown_applied_migration_refuses(db):
    db.migrate()
    db.connection().execute(
        "INSERT INTO schema_version VALUES (9990, '2026-01-01T00:00:00Z')")
    with pytest.raises(DatabaseTooNew):
        db.migrate()


def test_gaps_allowed_and_applied_ascending(db):
    db.migrate([(50, "CREATE TABLE b(x);"), (20, "CREATE TABLE schema_version"
                "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);")])
    versions = [r[0] for r in db.connection().execute(
        "SELECT version FROM schema_version ORDER BY rowid")]
    assert versions == [20, 50]


def test_foreign_keys_and_wal_enabled(db):
    db.migrate()
    other = sqlite3.connect(db.path)  # sanity: a raw connection has FKs off
    assert other.execute("PRAGMA foreign_keys").fetchone()[0] == 0
    other.close()
    result = {}

    import threading

    def probe():
        c = db.connection()
        result["fk"] = c.execute("PRAGMA foreign_keys").fetchone()[0]
        result["wal"] = c.execute("PRAGMA journal_mode").fetchone()[0]
        result["busy"] = c.execute("PRAGMA busy_timeout").fetchone()[0]

    t = threading.Thread(target=probe)
    t.start()
    t.join()
    assert result == {"fk": 1, "wal": "wal", "busy": 5000}


def test_transaction_rolls_back_and_nests(db):
    db.migrate()
    with pytest.raises(RuntimeError):
        with db.transaction() as conn:
            conn.execute("INSERT INTO settings VALUES ('k','{}','t')")
            with db.transaction():
                pass
            raise RuntimeError
    assert db.connection().execute("SELECT count(*) FROM settings").fetchone()[0] == 0


def test_migration_ids_unique_and_wp_scoped():
    names = [e.name for e in resources.files("stackhull.core.migrations").iterdir()
             if e.name.endswith(".sql")]
    assert names
    assert all(re.match(r"^\d{4}_[a-z0-9_]+\.sql$", n) for n in names)
    ids = [n[:4] for n in names]
    assert len(ids) == len(set(ids))
    assert "0020_core.sql" in names
