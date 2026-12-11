"""The ``runtime_state`` store: small JSON facts that survive a manager restart."""

from __future__ import annotations

import pytest

from stackhull.core import retention, runtime_state
from stackhull.core.db import Database


@pytest.fixture
def db(state_dir):
    d = Database(state_dir.db)
    d.migrate()
    yield d
    d.close()


def test_put_get_and_delete_round_trip_json(db):
    assert runtime_state.get(db, "edge.apply_pending") is None
    runtime_state.put(db, "edge.apply_pending", {"since": "2026-01-01T00:00:00Z", "links": False})
    assert runtime_state.get(db, "edge.apply_pending") == {"since": "2026-01-01T00:00:00Z", "links": False}
    runtime_state.put(db, "edge.apply_pending", [1, 2])
    assert runtime_state.get(db, "edge.apply_pending") == [1, 2]
    assert runtime_state.delete(db, "edge.apply_pending") is True
    assert runtime_state.delete(db, "edge.apply_pending") is False
    assert runtime_state.get(db, "edge.apply_pending") is None


def test_values_survive_a_new_connection(db, state_dir):
    runtime_state.put(db, "a.key", {"n": 1})
    db.close()
    again = Database(state_dir.db)
    try:
        assert runtime_state.get(again, "a.key") == {"n": 1}
    finally:
        again.close()


def test_compare_delete_removes_only_the_value_it_saw(db):
    runtime_state.put(db, "k", {"since": "a"})
    assert runtime_state.compare_delete(db, "k", {"since": "old"}) is False
    assert runtime_state.get(db, "k") == {"since": "a"}
    assert runtime_state.compare_delete(db, "k", {"since": "a"}) is True
    assert runtime_state.get(db, "k") is None
    assert runtime_state.compare_delete(db, "k", {"since": "a"}) is False


def test_keys_lists_by_prefix(db):
    for key in ("sweep.strikes", "sweep.alerted", "edge.apply_pending"):
        runtime_state.put(db, key, 1)
    assert runtime_state.keys(db, "sweep.") == ["sweep.alerted", "sweep.strikes"]
    assert runtime_state.keys(db) == ["edge.apply_pending", "sweep.alerted", "sweep.strikes"]
    assert runtime_state.keys(db, "none.") == []


def test_an_unreadable_value_reads_as_absent(db):
    with db.transaction() as conn:
        conn.execute("INSERT INTO runtime_state VALUES ('bad', '{not json', '2026-01-01T00:00:00Z')")
    assert runtime_state.get(db, "bad") is None
    assert runtime_state.compare_delete(db, "bad", None) is False


def test_a_write_joins_the_open_transaction(db):
    with pytest.raises(RuntimeError), db.transaction():
        runtime_state.put(db, "k", 1)
        raise RuntimeError("roll back")
    assert runtime_state.get(db, "k") is None


def test_the_retention_registry_classifies_the_table():
    entry = retention.TABLES["runtime_state"]
    assert entry.kind == "permanent"
