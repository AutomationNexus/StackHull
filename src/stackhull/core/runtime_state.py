"""Small durable runtime facts that must survive a manager restart (the ``runtime_state`` table).

Each key belongs to one module, which writes and deletes it; the value is any JSON document. Values are never
secrets: no credentials, tokens or job parameters, only the facts a restarted manager needs to finish its work
(for example "an edge apply is still due"). Writes join an open transaction (``Database.transaction`` nests).
"""

from __future__ import annotations

import json
from typing import Any

from stackhull.core.db import Database, now_iso


def _dump(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def get(db: Database, key: str) -> Any:
    """Return the stored value, or ``None`` when the key is absent (or holds an unreadable value)."""
    row = db.connection().execute("SELECT value_json FROM runtime_state WHERE key = ?", (key,)).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row["value_json"])
    except ValueError:
        return None


def put(db: Database, key: str, value: Any) -> None:
    """Store ``value`` (JSON-serialisable) under ``key``, replacing any earlier value."""
    data = _dump(value)
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO runtime_state(key, value_json, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
            (key, data, now_iso()),
        )


def delete(db: Database, key: str) -> bool:
    """Delete ``key``; True if a row was removed."""
    with db.transaction() as conn:
        return conn.execute("DELETE FROM runtime_state WHERE key = ?", (key,)).rowcount > 0


def compare_delete(db: Database, key: str, expect: Any) -> bool:
    """Delete ``key`` only while it still holds ``expect``; True if it was removed.

    A writer that replaced the value in the meantime keeps its row: the reader that saw the older value
    settles only what it saw.
    """
    with db.transaction() as conn:
        row = conn.execute("SELECT value_json FROM runtime_state WHERE key = ?", (key,)).fetchone()
        if row is None:
            return False
        try:
            current = json.loads(row["value_json"])
        except ValueError:
            return False
        if current != expect:
            return False
        return conn.execute("DELETE FROM runtime_state WHERE key = ?", (key,)).rowcount > 0


def keys(db: Database, prefix: str = "") -> list[str]:
    """Return the stored keys that start with ``prefix``, sorted."""
    rows = db.connection().execute("SELECT key FROM runtime_state ORDER BY key").fetchall()
    return [r["key"] for r in rows if r["key"].startswith(prefix)]
