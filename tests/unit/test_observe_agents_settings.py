"""Push-observe settings: agents, retention, ingest hosts and the spoke's hub, plus the registry and state helpers."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from stackhull.core.db import Database
from stackhull.core.settings import (
    AgentProbe,
    AgentScrape,
    FederationSettings,
    ObserveAgent,
    ObserveSettings,
    SettingsStore,
)
from stackhull.observe import registry, state

NODE = {
    "id": "pve-a", "name": "PVE A", "kind": "node", "site": "node-a",
    "scrape": [
        {"id": "pve", "kind": "pve-exporter", "address": "localhost"},
        {"id": "vm-web", "kind": "node_exporter", "address": "192.168.10.20", "host": "web", "role": "vm"},
        {"id": "ha", "kind": "ha", "address": "ha.example.com", "auth": "bearer", "alerts": False},
        {"id": "chr", "kind": "snmp", "address": "192.168.10.1", "module": "if_mib"},
        {"id": "app", "kind": "generic", "address": "[2001:db8::5]:8000", "scheme": "https"},
    ],
    "probes": [
        {"id": "site-b", "module": "http", "target": "https://hull.example.com/"},
        {"id": "gw", "module": "icmp", "target": "192.168.10.1"},
        {"id": "ssh", "module": "tcp", "target": "192.168.10.2:22"},
    ],
}  # fmt: skip


@pytest.fixture
def store(tmp_path):
    db = Database(tmp_path / "hull.db")
    db.migrate()
    yield SettingsStore(db)
    db.close()


def test_defaults():
    o = ObserveSettings()
    assert o.agents == [] and o.ingest_hosts == [] and o.agent_silent_s == 180
    assert o.retention_metrics_days is None and o.retention_logs_days is None
    f = FederationSettings()
    assert f.role == "off" and f.hub_url is None and f.push_logs is True
    assert not {"targets", "scrape_interval_s"} & set(ObserveSettings.model_fields)
    assert not {"sites", "scrape_interval_s"} & set(FederationSettings.model_fields)


def test_retention_defaults_follow_the_role_and_a_set_value_wins():
    assert ObserveSettings().retention("hub") == (90, 30)
    assert ObserveSettings().retention("spoke") == (15, 14) == ObserveSettings().retention("off")
    assert ObserveSettings(retention_metrics_days=30).retention("hub") == (30, 30)
    assert ObserveSettings(retention_logs_days=7).retention("off") == (15, 7)
    with pytest.raises(ValidationError):
        ObserveSettings(retention_metrics_days=0)


def test_an_agent_normalises_addresses():
    a = ObserveAgent.model_validate(NODE)
    by_id = {s.id: s for s in a.scrape}
    assert by_id["pve"].address == "localhost:9221" and by_id["pve"].loopback
    assert by_id["vm-web"].address == "192.168.10.20:9100" and by_id["vm-web"].path == "/metrics"
    assert by_id["ha"].address == "ha.example.com:8123" and by_id["ha"].path == "/api/prometheus"
    assert by_id["chr"].address == "192.168.10.1:161"
    assert by_id["app"].address == "[2001:db8::5]:8000"
    assert [p.target for p in a.probes] == ["https://hull.example.com/", "192.168.10.1", "192.168.10.2:22"]


def test_settings_round_trip_through_the_store(store):
    store.update("observe", {"agents": [NODE], "ingest_hosts": ["Ingest.Example.com"], "retention_logs_days": 21,
                             "agent_silent_s": 300}, actor="operator")  # fmt: skip
    store.update("federation", {"role": "spoke", "hub_url": "https://hub.example.com/", "push_logs": False},
                 actor="operator")  # fmt: skip
    loaded = store.load()
    assert loaded.observe.agents == [ObserveAgent.model_validate(NODE)]
    assert loaded.observe.ingest_hosts == ["ingest.example.com"]
    assert loaded.observe.retention("hub") == (90, 21) and loaded.observe.agent_silent_s == 300
    assert loaded.federation.hub_url == "https://hub.example.com" and loaded.federation.push_logs is False
    again = ObserveSettings.model_validate(loaded.observe.model_dump(mode="json"))
    assert again == loaded.observe  # a stored dump validates back to the same group


@pytest.mark.parametrize(("scrape", "match"), [
    ({"id": "x", "kind": "generic", "address": "192.168.1.5"}, "must name a port"),
    ({"id": "x", "kind": "node_exporter", "address": "169.254.169.254"}, "link-local"),
    ({"id": "x", "kind": "node_exporter", "address": "224.0.0.1"}, "multicast"),
    ({"id": "x", "kind": "node_exporter", "address": "0x7f000001"}, "four decimal numbers"),
    ({"id": "x", "kind": "node_exporter", "address": "http://h/metrics"}, "host or host:port"),
    ({"id": "x", "kind": "snmp", "address": "h", "auth": "bearer"}, "not for an snmp scrape"),
    ({"id": "x", "kind": "ha", "address": "h", "module": "if_mib"}, "module is for an snmp"),
    ({"id": "x", "kind": "ha", "address": "h", "auth": "basic"}, "auth_user"),
    ({"id": "x", "kind": "node_exporter", "address": "h", "metrics_path": "/a/../b"}, "absolute URL path"),
])  # fmt: skip
def test_bad_scrapes_are_refused(scrape, match):
    with pytest.raises(ValidationError, match=match):
        AgentScrape.model_validate(scrape)


@pytest.mark.parametrize(("probe", "match"), [
    ({"id": "x", "module": "http", "target": "ftp://h/"}, "http:// or https://"),
    ({"id": "x", "module": "http", "target": "https://u:p@h/"}, "username or password"),
    ({"id": "x", "module": "http", "target": "https://169.254.169.254/"}, "link-local"),
    ({"id": "x", "module": "tcp", "target": "h"}, "host:port"),
    ({"id": "x", "module": "icmp", "target": "h:1"}, "no port"),
])  # fmt: skip
def test_bad_probes_are_refused(probe, match):
    with pytest.raises(ValidationError, match=match):
        AgentProbe.model_validate(probe)


def test_a_site_agent_is_its_own_site():
    with pytest.raises(ValidationError, match="its site must be its own id"):
        ObserveAgent(id="node-b", name="B", kind="site", site="home")
    assert ObserveAgent(id="node-b", name="B", kind="site", site="node-b").site == "node-b"
    assert ObserveAgent(id="pve-a", name="A", kind="node", site="home").site == "home"  # a node agent names any site


def test_a_stored_site_agent_of_another_site_is_dropped_at_load(store):
    rows = [{"id": "node-b", "name": "B", "kind": "site", "site": "home"},
            {"id": "pve-a", "name": "A", "kind": "node", "site": "home"}]  # fmt: skip
    store.db.connection().execute("INSERT INTO settings(key, value_json, updated_at) VALUES ('observe', ?, 'x')",
                                  (json.dumps({"agents": rows}),))  # fmt: skip
    assert [a.id for a in store.get("observe").agents] == ["pve-a"]


def test_a_site_agent_never_names_loopback():
    with pytest.raises(ValidationError, match="loopback"):
        ObserveAgent(id="b", name="B", kind="site", site="b",
                     scrape=[{"id": "x", "kind": "node_exporter", "address": "127.0.0.1"}])  # fmt: skip
    with pytest.raises(ValidationError, match="loopback"):
        ObserveAgent(id="b", name="B", kind="site", site="b",
                     probes=[{"id": "x", "module": "http", "target": "http://localhost:8080/"}])  # fmt: skip


def test_ids_are_unique_and_urls_have_no_path():
    with pytest.raises(ValidationError, match="unique"):
        ObserveSettings(agents=[NODE, NODE])
    with pytest.raises(ValidationError, match="unique"):
        ObserveAgent.model_validate({**NODE, "probes": [NODE["probes"][0]] * 2})
    with pytest.raises(ValidationError, match="no path"):
        ObserveAgent.model_validate({**NODE, "ingest_url": "https://hub.example.com/api"})
    with pytest.raises(ValidationError, match="no path"):
        FederationSettings(role="spoke", hub_url="https://hub.example.com/x")
    with pytest.raises(ValidationError, match="unique"):
        ObserveSettings(ingest_hosts=["a.example.com", "A.example.com"])


def test_a_stored_agent_the_rules_refuse_is_dropped_on_load_only(store):
    bad = {**NODE, "id": "old", "scrape": [{"id": "x", "kind": "generic", "address": "192.168.1.5"}]}
    good = {**NODE, "id": "ok"}
    with store.db.transaction() as conn:
        conn.execute("INSERT INTO settings(key, value_json, updated_at) VALUES ('observe', ?, 'x')",
                     (json.dumps({"agents": [bad, good]}),))  # fmt: skip
    assert [a.id for a in store.get("observe").agents] == ["ok"]
    with pytest.raises(ValidationError):  # a write still validates strictly
        store.update("observe", {"agents": [bad]}, actor="operator")


def test_registry_crud(store):
    assert registry.agents(store.load()) == []
    registry.add(store, NODE, actor="operator")
    with pytest.raises(registry.AgentExists):
        registry.add(store, NODE, actor="operator")
    site = registry.add(store, {"id": "node-b", "name": "Node B", "kind": "site", "site": "node-b"}, actor="operator")
    assert [a.id for a in registry.agents(store.load())] == ["pve-a", "node-b"]
    assert registry.get(store.load(), "node-b") == site

    changed = registry.update(store, "node-b", {"expected": False}, actor="operator")
    assert changed.expected is False and registry.require(store.get("observe"), "node-b").expected is False
    with pytest.raises(registry.AgentNotFound):
        registry.update(store, "nope", {"expected": False}, actor="operator")
    with pytest.raises(ValueError, match="cannot change"):
        registry.update(store, "node-b", {"id": "other"}, actor="operator")
    with pytest.raises(ValidationError):
        registry.update(store, "node-b", {"kind": "bogus"}, actor="operator")

    assert registry.remove(store, "pve-a", actor="operator") is True
    assert registry.remove(store, "pve-a", actor="operator") is False
    assert [a.id for a in registry.agents(store.load())] == ["node-b"]
    actions = [r[0] for r in store.db.connection().execute(
        "SELECT target FROM activity WHERE action = 'settings.update'")]  # fmt: skip
    assert actions and set(actions) == {"observe"}


def test_state_flush_and_errors(store):
    db = store.db
    assert state.get(db, "a") is None and state.all_states(db) == {}
    assert state.flush(db, []) == 0
    state.flush(db, [state.Push("a", "2026-12-01T00:00:00Z", 10, 100),
                     state.Push("a", "2026-12-01T00:00:30Z", 20, 200),
                     state.Push("b", "2026-12-01T00:00:10Z", 1, 5)])  # fmt: skip
    a = state.get(db, "a")
    assert (a.first_push_at, a.last_push_at, a.last_samples, a.last_bytes) == (
        "2026-12-01T00:00:30Z", "2026-12-01T00:00:30Z", 20, 200)
    assert a.last_push_ts > 0 and state.AgentState("x", None, None, None, None, None).last_push_ts == 0.0

    state.record_error(db, "a", "sink refused\nAuthorization: Bearer abcdefghijkl" + "x" * 500)
    a = state.get(db, "a")
    assert a.last_push_at == "2026-12-01T00:00:30Z"  # an error never moves the receipt time
    assert "\n" not in a.last_error and "abcdefghijkl" not in a.last_error and len(a.last_error) <= state.ERROR_MAX

    state.flush(db, [state.Push("a", "2026-12-01T00:01:00Z", 5, 50)])
    a = state.get(db, "a")
    assert a.first_push_at == "2026-12-01T00:00:30Z" and a.last_error is None  # first stays, a success clears

    state.record_error(db, "never", "boom")
    assert state.get(db, "never").last_push_at is None
    assert state.prune(db, ["a"]) == 2 and set(state.all_states(db)) == {"a"}
    assert state.forget(db, "a") is True and state.forget(db, "a") is False
