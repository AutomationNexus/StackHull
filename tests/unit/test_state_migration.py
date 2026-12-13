"""The stored-name migration: adopting ``cs.db`` (and its side files) under ``hull.db``, by journal."""

from __future__ import annotations

import json
import sqlite3

import pytest

from stackhull.core import naming, state_migration
from stackhull.core.state_migration import StateMigrationError


def _db(path, rows: tuple[str, ...] = ("one", "two")) -> None:
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE t (v TEXT)")
    c.executemany("INSERT INTO t(v) VALUES (?)", [(r,) for r in rows])
    c.commit()
    c.close()


def _values(path) -> list[str]:
    c = sqlite3.connect(path)
    try:
        return [r[0] for r in c.execute("SELECT v FROM t ORDER BY rowid")]
    finally:
        c.close()


def _journal(root):
    return root / "migration" / state_migration.JOURNAL_NAME


def _read_journal(root) -> dict:
    return json.loads(_journal(root).read_text(encoding="utf-8"))


def _pending(root, old_name: str = naming.OLD_DB_FILE, new_name: str = naming.DB_FILE) -> None:
    _journal(root).parent.mkdir(parents=True, exist_ok=True)
    _journal(root).write_text(json.dumps(
        {"schema": state_migration.JOURNAL_SCHEMA, "state": "pending", "started": "2026-12-12T00:00:00Z",
         "updated": "2026-12-12T00:00:00Z", "old": old_name, "new": new_name}, sort_keys=True),
        encoding="utf-8",
    )


def test_a_host_with_no_database_yet_gets_the_new_path_and_nothing_is_written(tmp_path):
    assert state_migration.adopt_database(tmp_path) == tmp_path / naming.DB_FILE
    assert not (tmp_path / naming.DB_FILE).exists() and not _journal(tmp_path).exists()
    assert state_migration.existing_db(tmp_path) == tmp_path / naming.DB_FILE


def test_the_old_database_and_every_side_file_are_adopted_with_their_rows(tmp_path):
    old, new = tmp_path / naming.OLD_DB_FILE, tmp_path / naming.DB_FILE
    _db(old)
    sides = [old.with_name(f"{old.name}{s}") for s in naming.DB_SIDE]
    for p in sides:
        p.write_bytes(b"side")

    assert state_migration.adopt_database(tmp_path) == new

    assert new.is_file() and not old.exists()
    assert not any(p.exists() for p in sides), "no old-name side file may be left behind"
    assert all(new.with_name(f"{new.name}{s}").is_file() for s in naming.DB_SIDE)
    assert _values(new) == ["one", "two"]
    doc = _read_journal(tmp_path)
    assert doc["state"] == "done" and doc["old"] == naming.OLD_DB_FILE and doc["new"] == naming.DB_FILE


def test_adoption_is_idempotent(tmp_path):
    _db(tmp_path / naming.OLD_DB_FILE)
    first = state_migration.adopt_database(tmp_path)
    assert state_migration.adopt_database(tmp_path) == first
    assert _values(first) == ["one", "two"]


def test_a_crash_after_the_main_rename_is_resumed_from_the_pending_journal(tmp_path):
    # The previous run renamed the main file but died before the side files moved.
    new, old = tmp_path / naming.DB_FILE, tmp_path / naming.OLD_DB_FILE
    _db(new)
    side = old.with_name(f"{old.name}-wal")
    side.write_bytes(b"side")
    _pending(tmp_path)

    assert state_migration.adopt_database(tmp_path) == new

    assert not side.exists()
    assert new.with_name(f"{new.name}-wal").read_bytes() == b"side"
    assert _read_journal(tmp_path)["state"] == "done"


def test_a_crash_before_any_rename_is_resumed(tmp_path):
    old, new = tmp_path / naming.OLD_DB_FILE, tmp_path / naming.DB_FILE
    _db(old)
    _pending(tmp_path)
    assert state_migration.adopt_database(tmp_path) == new
    assert _values(new) == ["one", "two"] and not old.exists()


def test_two_databases_fail_closed(tmp_path):
    _db(tmp_path / naming.OLD_DB_FILE)
    _db(tmp_path / naming.DB_FILE)
    with pytest.raises(StateMigrationError, match="refusing to pick one"):
        state_migration.adopt_database(tmp_path)
    assert (tmp_path / naming.DB_FILE).exists() and (tmp_path / naming.OLD_DB_FILE).exists()


def test_a_failed_update_rollback_is_adopted_again_and_the_leftover_kept(tmp_path):
    old, new = tmp_path / naming.OLD_DB_FILE, tmp_path / naming.DB_FILE
    _db(old, rows=("adopted",))
    state_migration.adopt_database(tmp_path)
    # The previous release's finisher restored its pre-update database under the old name and
    # could not know the new one: both exist, the journal says the rename finished.
    _db(old, rows=("restored",))

    assert state_migration.adopt_database(tmp_path) == new

    assert _values(new) == ["restored"] and not old.exists()
    leftovers = sorted(tmp_path.glob(f"{naming.DB_FILE}{state_migration._SUPERSEDED}-*"))
    assert len(leftovers) == 1 and _values(leftovers[0]) == ["adopted"]
    assert _read_journal(tmp_path)["state"] == "done"


def test_a_pending_journal_with_both_databases_is_the_same_rollback(tmp_path):
    old, new = tmp_path / naming.OLD_DB_FILE, tmp_path / naming.DB_FILE
    _db(old, rows=("restored",))
    _pending(tmp_path)  # the crash window: renamed, the journal not yet settled
    _db(new, rows=("half-adopted",))

    assert state_migration.adopt_database(tmp_path) == new

    assert _values(new) == ["restored"]
    assert list(tmp_path.glob(f"{naming.DB_FILE}{state_migration._SUPERSEDED}-*"))


def test_a_recovery_keeps_its_side_files_and_never_overwrites_an_earlier_one(tmp_path):
    old, new = tmp_path / naming.OLD_DB_FILE, tmp_path / naming.DB_FILE
    _db(old, rows=("adopted",))
    state_migration.adopt_database(tmp_path)
    for round_ in range(2):
        _db(old, rows=(f"restored-{round_}",))
        new.with_name(f"{new.name}-wal").write_bytes(b"side")
        state_migration.adopt_database(tmp_path)

    pattern = f"{naming.DB_FILE}{state_migration._SUPERSEDED}-*"
    mains = [p for p in sorted(tmp_path.glob(pattern)) if not p.name.endswith(tuple(naming.DB_SIDE))]
    assert len(mains) == 2  # neither recovery overwrote the other
    # Each recovery kept its own side files beside it. Read them before opening any main file:
    # SQLite checkpoints and drops a side file the moment the database is opened.
    assert len(list(tmp_path.glob(f"{naming.DB_FILE}{state_migration._SUPERSEDED}-*-wal"))) == 2
    assert sorted(_values(p)[0] for p in mains) == ["adopted", "restored-0"]


def test_side_files_without_a_main_file_are_refused(tmp_path):
    (tmp_path / f"{naming.OLD_DB_FILE}-wal").write_bytes(b"side")
    with pytest.raises(StateMigrationError, match="side files exist without"):
        state_migration.adopt_database(tmp_path)


def test_an_unrecognised_database_fails_closed(tmp_path):
    _db(tmp_path / "somethingelse.db")
    with pytest.raises(StateMigrationError, match="does not recognise"):
        state_migration.adopt_database(tmp_path)
    assert not (tmp_path / naming.DB_FILE).exists()


def test_a_pending_journal_with_no_database_is_refused(tmp_path):
    _pending(tmp_path)
    with pytest.raises(StateMigrationError, match="pending but neither database exists"):
        state_migration.adopt_database(tmp_path)


def test_the_old_name_reappearing_after_a_finished_rename_is_refused(tmp_path):
    _db(tmp_path / naming.OLD_DB_FILE)
    state_migration.adopt_database(tmp_path)
    (tmp_path / naming.DB_FILE).rename(tmp_path / naming.OLD_DB_FILE)  # moved back under the old name
    with pytest.raises(StateMigrationError, match="journal says the rename finished"):
        state_migration.adopt_database(tmp_path)


def test_a_kept_pre_migration_copy_is_never_the_live_database(tmp_path):
    kept = tmp_path / f"{naming.OLD_DB_FILE}{state_migration._KEPT_SUFFIX}"
    _db(kept, rows=("kept",))
    _db(tmp_path / naming.OLD_DB_FILE)

    state_migration.adopt_database(tmp_path)

    assert kept.is_file() and _values(kept) == ["kept"]
    assert _values(tmp_path / naming.DB_FILE) == ["one", "two"]


def test_the_migration_keeps_a_verified_copy_of_the_old_database(tmp_path):
    _db(tmp_path / naming.OLD_DB_FILE, rows=("before",))

    state_migration.adopt_database(tmp_path)

    kept = tmp_path / f"{naming.OLD_DB_FILE}{state_migration._KEPT_SUFFIX}"
    assert _values(kept) == ["before"]  # the rows as they stood before the rename
    assert _values(tmp_path / naming.DB_FILE) == ["before"]


def test_a_corrupt_old_database_is_refused_and_nothing_is_renamed(tmp_path):
    old = tmp_path / naming.OLD_DB_FILE
    old.write_bytes(b"not a database at all")

    with pytest.raises(StateMigrationError, match="quick_check|cannot copy|unreadable"):
        state_migration.adopt_database(tmp_path)

    assert old.is_file() and not (tmp_path / naming.DB_FILE).exists()


def test_existing_db_prefers_the_new_name(tmp_path):
    _db(tmp_path / naming.OLD_DB_FILE)
    assert state_migration.existing_db(tmp_path) == tmp_path / naming.OLD_DB_FILE
    _db(tmp_path / naming.DB_FILE)
    assert state_migration.existing_db(tmp_path) == tmp_path / naming.DB_FILE
