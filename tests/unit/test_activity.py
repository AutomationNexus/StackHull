import sqlite3

import pytest

from stackhull.core import activity, redaction
from stackhull.core.db import Database


@pytest.fixture
def db(state_dir):
    d = Database(state_dir.db)
    d.migrate()
    yield d
    d.close()


def test_record_and_list_newest_first(db):
    activity.record(db, actor="system", action="a.one")
    activity.record(db, actor="operator", action="a.two", target="sonarr", detail={"k": 1})
    rows = activity.list_recent(db)
    assert [r.action for r in rows] == ["a.two", "a.one"]
    assert rows[0].detail == {"k": 1}
    assert rows[0].ts.endswith("Z")
    assert len(activity.list_recent(db, limit=1)) == 1


def test_update_and_delete_rejected(db):
    rid = activity.record(db, actor="system", action="x")
    conn = db.connection()
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("UPDATE activity SET action='y' WHERE id=?", (rid,))
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("DELETE FROM activity WHERE id=?", (rid,))
    assert len(activity.list_recent(db)) == 1


def test_invalid_actor_rejected(db):
    with pytest.raises(sqlite3.IntegrityError):
        activity.record(db, actor="root", action="x")


def test_detail_is_redacted(db):
    redaction.register_secret_value("topsecret-value-1")
    activity.record(db, actor="system", action="x",
                    detail={"msg": "leak topsecret-value-1", "password": "hunter2hunter"})
    raw = db.connection().execute("SELECT detail_json FROM activity").fetchone()[0]
    assert "topsecret" not in raw and "hunter2" not in raw


def test_non_json_detail_raises_type_error(db):
    class Opaque:
        pass

    with pytest.raises(TypeError):
        activity.record(db, actor="system", action="x", detail={"v": Opaque()})
    assert activity.list_recent(db) == []


def test_redacted_detail_stays_valid_json(db):
    activity.record(db, actor="system", action="x",
                    detail={"password": "hunter2hunter", "nested": [{"api_key": "k-123456"}]})
    row = activity.list_recent(db, 1)[0]
    assert row.detail == {"password": "****", "nested": [{"api_key": "****"}]}
