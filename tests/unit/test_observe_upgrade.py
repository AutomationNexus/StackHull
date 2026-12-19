"""The one-time startup upgrade from 1.x pull targets and federation sites to push agents."""

from __future__ import annotations

import dataclasses
import json
import logging
from types import SimpleNamespace

import pytest

from stackhull.api import lifespan
from stackhull.core import activity
from stackhull.core.db import Database, load_migrations
from stackhull.core.secrets import SecretStore
from stackhull.core.settings import SettingsStore
from stackhull.observe import tokens, upgrade

TS = "2026-12-01T00:00:00Z"
OBSERVE_1X = {
    "scrape_interval_s": 30,
    "targets": [
        {"id": "pve-a", "kind": "pve", "address": "192.168.10.2:8006", "pve_user": "monitor@pve",
         "pve_key_name": "hull", "site": "node-a", "role": "hypervisor", "interval_s": 60},
        {"id": "pve-b", "kind": "pve", "address": "192.168.20.2", "pve_user": "monitor@pve",
         "pve_key_name": "hull", "name": "PVE B", "enabled": False},
        {"id": "nas", "kind": "node", "address": "nas.example.com:9100", "site": "node-a", "alerts": False,
         "auth": "basic", "auth_user": "prom", "metrics_path": "/node/nas/metrics"},
        {"id": "vm1", "kind": "node", "address": "192.168.30.5", "site": "node-b"},
        {"id": "orphan", "kind": "node", "address": "192.168.40.5"},
        {"id": "bad", "kind": "node", "address": "192.168.40.6", "pve_user": "monitor@pve"},
        {"id": "nas", "kind": "node", "address": "192.168.40.7", "site": "node-a"},
        "not an object",
    ],
}  # fmt: skip
FEDERATION_1X = {
    "role": "hub",
    "scrape_interval_s": 60,
    "sites": [
        {"id": "node-b", "name": "Node B", "target": "https://node-b.example.com", "enabled": True},
        {"id": "node-c", "name": "Node C", "target": "https://node-c.example.com", "enabled": False},
        {"id": "pve-a", "name": "Clash", "target": "https://clash.example.com"},
    ],
}
OLD_SECRETS = ["federation-token", "federation-node-b", "federation-node-c", "observe-target-pve-a",
               "observe-target-nas"]  # fmt: skip
KEPT_SECRET = "grafana-admin"
STALE_FILES = ["observe_pve-a.yml", "observe_pve-a.cred", "observe_nas.yml", "federation-node-b.yml",
               "federation-node-b.cred"]  # fmt: skip
KEPT_FILES = ["alloy.yml", "stackhull.yml"]


def _runtime(state_dir, db: Database) -> SimpleNamespace:
    return SimpleNamespace(db=db, paths=state_dir, store=SettingsStore(db), secrets=SecretStore(state_dir, db))


def _seed_1x(db: Database, **groups) -> None:
    conn = db.connection()
    for key, value in groups.items():
        conn.execute("INSERT INTO settings(key, value_json, updated_at) VALUES (?, ?, ?)",
                     (key, json.dumps(value), TS))  # fmt: skip
    conn.commit()


@pytest.fixture
def hub_1x(state_dir):
    """A 1.10 hub upgraded to this schema: staged pull settings, 1.x credentials and scrape files."""
    db = Database(state_dir.db)
    db.migrate([m for m in load_migrations() if m[0] < 2220])
    _seed_1x(db, observe=OBSERVE_1X, federation=FEDERATION_1X)
    db.migrate()
    rt = _runtime(state_dir, db)
    for name in [*OLD_SECRETS, KEPT_SECRET]:
        rt.secrets.generate(name, kind="api_key")
    scrape = state_dir.stacks / "prometheus" / "files" / "scrape"
    scrape.mkdir(parents=True)
    for name in [*STALE_FILES, *KEPT_FILES]:
        (scrape / name).write_text("x", encoding="utf-8")
    (scrape / "observe_dir").mkdir()  # a directory is never removed
    yield rt
    db.close()


def _agents(rt) -> dict[str, dict]:
    return {a.id: a.model_dump(mode="json") for a in rt.store.get("observe").agents}


def _upgrade_rows(rt) -> list:
    return activity.list_recent(rt.db, 50, action=upgrade.ACTION, exclude_actor=())


def test_a_1x_hub_becomes_agents(hub_1x):
    out = upgrade.run(hub_1x)
    agents = _agents(hub_1x)
    assert list(agents) == ["pve-a", "pve-b", "node-b", "node-c"]
    pve_a = agents["pve-a"]
    assert (pve_a["kind"], pve_a["site"], pve_a["name"], pve_a["expected"]) == ("node", "node-a", "pve-a", False)
    assert pve_a["auto_expect"] is True  # enabled in 1.x: alerted on from its first push, never before
    assert [(s["id"], s["kind"]) for s in pve_a["scrape"]] == [("pve-a", "pve-exporter"), ("nas", "node_exporter")]
    pve_scrape, nas = pve_a["scrape"]
    assert pve_scrape["address"] == "localhost:9221" and pve_scrape["role"] == "hypervisor"
    assert pve_scrape["interval_s"] == 60
    assert nas["alerts"] is False and nas["auth"] == "basic" and nas["auth_user"] == "prom"
    assert nas["metrics_path"] == "/node/nas/metrics" and nas["address"] == "nas.example.com:9100"
    pve_b = agents["pve-b"]
    assert (pve_b["name"], pve_b["site"], pve_b["expected"], pve_b["auto_expect"]) == ("PVE B", "pve-b", False, False)
    assert pve_b["scrape"][0]["enabled"] is False
    node_b = agents["node-b"]
    assert (node_b["kind"], node_b["site"], node_b["expected"], node_b["auto_expect"]) == ("site", "node-b", False, True)
    assert [s["id"] for s in node_b["scrape"]] == ["vm1"]  # no node agent for node-b: its site agent
    assert agents["node-c"]["expected"] is False and agents["node-c"]["auto_expect"] is False
    assert agents["node-c"]["scrape"] == []
    assert tokens.list_tokens(hub_1x.db) == []  # site agents wait for a token

    assert sorted((u["what"], u["id"], u["reason"]) for u in out.unmigrated) == [
        ("federation site", "pve-a", "agent id taken"),
        ("observe target", "?", "not an object"),
        ("observe target", "bad", "invalid in 1.x"),
        ("observe target", "nas", "duplicate id"),
        ("observe target", "orphan", "no site label to fold into an agent"),
    ]
    counts = {"node_agents": 2, "site_agents": 2, "scrapes_folded": 2, "unmigrated": 5}
    assert out.counts() == counts
    stored = upgrade.result(hub_1x.db)
    assert stored["counts"] == counts and stored["unmigrated"] == out.unmigrated and stored["done_at"]

    # a self-rollback restores only the database: the 1.x credentials stay for it, listed by the doctor
    names = {m.name for m in hub_1x.secrets.list()}
    assert names == {*OLD_SECRETS, KEPT_SECRET}
    assert upgrade.legacy_secrets(hub_1x.secrets) == sorted(OLD_SECRETS)
    # the scrape files are the sync sections' to remove (under the Prometheus lock, with a restart): left here
    scrape = hub_1x.paths.stacks / "prometheus" / "files" / "scrape"
    assert sorted(p.name for p in scrape.iterdir()) == sorted([*STALE_FILES, *KEPT_FILES, "observe_dir"])

    rows = _upgrade_rows(hub_1x)
    assert len(rows) == 1 and rows[0].actor == "system"
    assert rows[0].detail == counts and rows[0].target is None


def test_the_activity_row_carries_counts_only(hub_1x):
    upgrade.run(hub_1x)
    row = _upgrade_rows(hub_1x)[0]
    text = json.dumps(dataclasses.asdict(row), default=str)
    for leaked in ("pve-a", "nas", "node-b", "example.com", "192.168", "federation-token"):
        assert leaked not in text


def test_a_second_run_is_a_no_op(hub_1x):
    first = upgrade.run(hub_1x)
    agents = _agents(hub_1x)
    hub_1x.secrets.generate("federation-token", kind="api_key")  # even a 1.x leftover appearing later stays
    assert upgrade.run(hub_1x) is None
    upgrade.upgrade(hub_1x)
    assert _agents(hub_1x) == agents
    assert len(_upgrade_rows(hub_1x)) == 1
    assert hub_1x.secrets.exists("federation-token")
    assert upgrade.result(hub_1x.db)["counts"] == first.counts()


def test_existing_agents_are_kept_and_win_their_id(hub_1x):
    hub_1x.store.update("observe", {"agents": [{"id": "pve-b", "name": "Mine", "kind": "node", "site": "x"}]},
                        actor="operator")  # fmt: skip
    out = upgrade.run(hub_1x)
    agents = _agents(hub_1x)
    assert agents["pve-b"]["name"] == "Mine" and list(agents)[0] == "pve-b"
    assert ("observe target", "pve-b", "agent id taken") in {(u["what"], u["id"], u["reason"]) for u in out.unmigrated}


def test_a_fresh_install_only_sets_the_flag(state_dir, fresh_db):
    rt = _runtime(state_dir, fresh_db(state_dir.db))
    try:
        out = upgrade.run(rt)
        assert out.counts() == dict.fromkeys(out.counts(), 0)
        assert upgrade.done(rt.db) and _agents(rt) == {}
        assert upgrade.run(rt) is None
    finally:
        rt.db.close()


def test_a_corrupt_legacy_row_does_not_raise(state_dir, fresh_db):
    rt = _runtime(state_dir, fresh_db(state_dir.db))
    try:
        rt.db.connection().execute("INSERT INTO settings(key, value_json, updated_at) VALUES (?, ?, ?)",
                                   (upgrade.LEGACY_KEY, "{not json", TS))  # fmt: skip
        rt.db.connection().commit()
        upgrade.upgrade(rt)
        stored = upgrade.result(rt.db)
        assert stored["unmigrated"] == [{"what": "legacy settings", "id": "?", "reason": "unreadable"}]
        assert _agents(rt) == {}
    finally:
        rt.db.close()


@pytest.mark.parametrize("staged", [
    [], "text", {"observe": "x", "federation": 3}, {"observe": {"targets": {"id": "a"}}},
    {"observe": {"targets": [{"id": None}]}, "federation": {"sites": [{"id": "UPPER CASE!", "name": 5}]}},
])  # fmt: skip
def test_odd_legacy_shapes_are_listed_not_fatal(state_dir, fresh_db, staged):
    rt = _runtime(state_dir, fresh_db(state_dir.db))
    try:
        rt.db.connection().execute("INSERT INTO settings(key, value_json, updated_at) VALUES (?, ?, ?)",
                                   (upgrade.LEGACY_KEY, json.dumps(staged), TS))  # fmt: skip
        rt.db.connection().commit()
        out = upgrade.run(rt)
        assert _agents(rt) == {} and upgrade.done(rt.db)
        assert all(u["id"] in ("?", "a") for u in out.unmigrated)
    finally:
        rt.db.close()


def test_a_failure_is_logged_by_type_only_and_retried(hub_1x, monkeypatch, caplog):
    def boom(*_args, **_kwargs):
        raise RuntimeError("hullpush_should-never-appear")

    monkeypatch.setattr(upgrade, "plan", boom)
    with caplog.at_level(logging.WARNING, logger=upgrade.__name__):
        upgrade.upgrade(hub_1x)  # never raises
    assert "RuntimeError" in caplog.text and "hullpush_" not in caplog.text
    assert not upgrade.done(hub_1x.db) and _agents(hub_1x) == {}
    monkeypatch.undo()
    assert upgrade.run(hub_1x).node_agents == 2  # the next start finishes it


def test_the_hook_runs_before_any_trigger():
    names = [getattr(h, "__name__", "") for h in lifespan.STARTUP_HOOKS]
    assert lifespan.observe_upgrade.upgrade in lifespan.STARTUP_HOOKS
    first_trigger = next(i for i, n in enumerate(names) if n in ("start_triggers", "start"))
    assert names.index("upgrade") < first_trigger


def test_a_sync_already_queued_is_not_a_warning(hub_1x, monkeypatch, caplog):
    from stackhull.core.jobs import JobConflict
    from stackhull.links import reconcile

    def busy(*_a, **_k):
        raise JobConflict("links.sync")

    monkeypatch.setattr(reconcile, "request_sync", busy)
    with caplog.at_level(logging.DEBUG, logger=upgrade.__name__):
        upgrade._request_sync(hub_1x)
    assert [r.levelno for r in caplog.records if r.name == upgrade.__name__] == [logging.DEBUG]


def test_a_savepoint_that_cannot_roll_back_lets_the_blocks_own_error_through(caplog):
    import sqlite3

    class Conn:
        def __init__(self):
            self.sql = []

        def execute(self, sql):
            self.sql.append(sql)
            if sql.startswith("ROLLBACK TO"):
                raise sqlite3.OperationalError("no such savepoint")

    conn = Conn()
    with pytest.raises(ValueError, match="the block's own"), caplog.at_level(logging.WARNING):
        with upgrade._savepoint(conn):
            raise ValueError("the block's own")
    assert conn.sql == ["SAVEPOINT observe_upgrade", "ROLLBACK TO SAVEPOINT observe_upgrade"]
    assert "OperationalError" in caplog.text


def test_an_agent_refused_part_way_leaves_nothing_behind_and_the_rest_is_written(hub_1x, monkeypatch):
    real = upgrade.tokens.revoke_agent

    def revoke(db, agent_id):
        if agent_id == "pve-b":
            raise ValueError("refused")
        return real(db, agent_id)

    monkeypatch.setattr(upgrade.tokens, "revoke_agent", revoke)
    out = upgrade.run(hub_1x)
    assert list(_agents(hub_1x)) == ["pve-a", "node-b", "node-c"]  # pve-b's settings write rolled back with it
    assert ("agent", "pve-b", "refused by the settings") in {(u["what"], u["id"], u["reason"]) for u in out.unmigrated}
    assert upgrade.done(hub_1x.db)
