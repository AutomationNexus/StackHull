"""Migrations 2220-2222: the push-observe tables, the staged 1.x pull settings, and the dropped log cursors."""

from __future__ import annotations

import json

import pytest

from stackhull.core.db import Database, load_migrations
from stackhull.core.settings import SettingsStore

TS = "2026-12-01T00:00:00Z"
OBSERVE_1X = {
    "scrape_interval_s": 30,
    "targets": [
        {"id": "pve-a", "kind": "pve", "address": "192.168.10.2:8006", "pve_user": "monitor@pve",
         "pve_key_name": "hull", "enabled": True},
        {"id": "nas", "kind": "node", "address": "nas.example.com:9100", "alerts": False},
    ],
}  # fmt: skip
FEDERATION_1X = {
    "role": "hub",
    "scrape_interval_s": 60,
    "sites": [{"id": "node-b", "name": "Node B", "target": "https://node-b.example.com", "enabled": True}],
}


def _tables(db: Database) -> set[str]:
    return {r[0] for r in db.connection().execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _stored(db: Database, key: str) -> dict | None:
    row = db.connection().execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone()
    return None if row is None else json.loads(row[0])


@pytest.fixture
def old(tmp_path):
    """A database as 1.10 left it: every migration below 2220, nothing stored yet."""
    db = Database(tmp_path / "old.db")
    db.migrate([m for m in load_migrations() if m[0] < 2220])
    yield db
    db.close()


def _seed(db: Database, **groups: dict) -> None:
    conn = db.connection()
    for key, value in groups.items():
        conn.execute("INSERT INTO settings(key, value_json, updated_at) VALUES (?, ?, ?)",
                     (key, json.dumps(value), TS))  # fmt: skip
    conn.execute("INSERT INTO federation_cursors(site, since, updated_at) VALUES ('node-b', ?, ?)", (TS, TS))
    conn.commit()


def test_a_1x_hub_is_staged_then_stripped(old):
    _seed(old, observe=OBSERVE_1X, federation=FEDERATION_1X)
    assert old.migrate() == [2220, 2221, 2222]

    assert _stored(old, "observe_legacy") == {"observe": OBSERVE_1X, "federation": FEDERATION_1X}
    assert _stored(old, "observe") == {}
    assert _stored(old, "federation") == {"role": "hub"}
    tables = _tables(old)
    assert {"observe_agent_tokens", "observe_agent_state"} <= tables
    assert "federation_cursors" not in tables

    store = SettingsStore(old)  # the stripped groups load as the 2.0 model, with no unknown key left
    assert store.get("federation").role == "hub" and store.get("observe").agents == []
    assert old.migrate() == []  # never re-run


def test_an_operator_group_with_other_keys_keeps_them(old):
    _seed(old, observe={**OBSERVE_1X, "future_key": 1}, federation={"role": "spoke", "scrape_interval_s": 120})
    old.migrate()
    assert _stored(old, "observe") == {"future_key": 1}
    assert _stored(old, "federation") == {"role": "spoke"}
    assert _stored(old, "observe_legacy")["federation"] == {"role": "spoke", "scrape_interval_s": 120}


def test_a_host_that_never_stored_either_group_gets_no_legacy_row(old):
    assert old.migrate() == [2220, 2221, 2222]
    assert _stored(old, "observe_legacy") is None and _stored(old, "observe") is None


def test_only_one_group_stored_stages_the_other_as_null(old):
    _seed(old, federation=FEDERATION_1X)
    old.migrate()
    assert _stored(old, "observe_legacy") == {"observe": None, "federation": FEDERATION_1X}


def test_the_token_table_keeps_hashes_unique(old):
    old.migrate()
    conn = old.connection()
    conn.execute("INSERT INTO observe_agent_tokens(agent_id, sha256, created_at) VALUES ('a', 'x', ?)", (TS,))
    with pytest.raises(Exception, match="UNIQUE"):
        conn.execute("INSERT INTO observe_agent_tokens(agent_id, sha256, created_at) VALUES ('b', 'x', ?)", (TS,))
    indexes = {r[1] for r in conn.execute("PRAGMA index_list(observe_agent_tokens)")}
    assert "idx_observe_agent_tokens_agent" in indexes
