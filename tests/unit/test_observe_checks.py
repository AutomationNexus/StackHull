"""The observe doctor checks: agents and ingest on a hub, push on a spoke, and 1.x leftovers."""

from __future__ import annotations

import json
from types import SimpleNamespace

from stackhull.core import observe_checks as checks
from stackhull.lifecycle import records
from stackhull.observe import state, tokens, upgrade

AGENT = {"id": "pve-a", "name": "A", "kind": "node", "site": "home"}


def _install(rt, app):
    records.upsert_app(rt.db, app, options={}, exposure="internal", auth_mode="sso")
    records.mark_installed(rt.db, app, 1)


def _ctx(rt):
    return SimpleNamespace(settings=rt.settings, db=rt.db, secrets=rt.secrets)


def _role(rt, role, **extra):
    rt.store.update("federation", {"role": role, **extra}, actor="operator")


def test_hub_checks_are_silent_off_a_hub(cli):
    rt = cli.build()
    assert checks.check_agents(_ctx(rt)) is None and checks.check_ingest(_ctx(rt)) is None
    assert checks.check_push(_ctx(rt)) is None and checks.check_legacy(_ctx(rt)) is None


def test_agents_no_token_never_pushed_silent_and_ok(cli, monkeypatch):
    rt = cli.build()
    _role(rt, "hub")
    assert checks.check_agents(_ctx(rt)).status == "info"
    rt.store.update("observe", {"agents": [AGENT, {**AGENT, "id": "quiet", "expected": False}]}, actor="operator")
    r = checks.check_agents(_ctx(rt))
    assert (r.status, r.data["no_token"]) == ("warn", ["pve-a"])
    minted = tokens.mint(rt.db, "pve-a")
    r = checks.check_agents(_ctx(rt))
    assert (r.status, r.data["never_pushed"]) == ("warn", ["pve-a"])
    state.flush(rt.db, [state.Push("pve-a", "2026-01-01T00:00:00+00:00", 10, 100)])
    pushed = state.get(rt.db, "pve-a").last_push_ts
    monkeypatch.setattr(checks, "_now", lambda: pushed + 30)
    assert checks.check_agents(_ctx(rt)).status == "ok"
    monkeypatch.setattr(checks, "_now", lambda: pushed + 10_000)
    r = checks.check_agents(_ctx(rt))
    assert (r.status, r.data["silent"]) == ("warn", ["pve-a"])
    assert minted.token not in json.dumps(r.data) + r.summary + (r.hint or "")


def test_ingest_needs_prometheus_and_loki_then_says_the_receiver_is_not_here_yet(cli):
    rt = cli.build()
    _role(rt, "hub")
    r = checks.check_ingest(_ctx(rt))
    assert (r.status, r.data["absent"]) == ("warn", ["prometheus", "loki"])
    _install(rt, "prometheus")
    _install(rt, "loki")
    r = checks.check_ingest(_ctx(rt))
    assert (r.status, r.data) == ("warn", {"absent": [], "receiver": False})


def test_push_on_a_spoke_needs_hub_url_and_token(cli):
    rt = cli.build()
    _role(rt, "spoke")
    r = checks.check_push(_ctx(rt))
    assert r.status == "warn" and "hub_url" in r.summary and "push token" in r.summary
    _role(rt, "spoke", hub_url="https://hub.example.com")
    rt.secrets.set(checks.PUSH_SECRET, "hullpush_synthetic-0123456789", kind="api_key", source="operator")
    assert checks.check_push(_ctx(rt)).status == "ok"


def test_legacy_reports_the_pve_exporter_and_unmigrated_entries(cli):
    rt = cli.build()
    _install(rt, "pve-exporter")
    r = checks.check_legacy(_ctx(rt))
    assert r.status == "warn" and "hull remove pve-exporter" in r.hint and r.data["pve_exporter"] is True
    with rt.db.transaction() as conn:
        conn.execute("INSERT INTO settings(key, value_json, updated_at) VALUES (?, ?, 'x')", (upgrade.FLAG_KEY, json.dumps(
            {"done_at": "x", "counts": {}, "unmigrated": [{"what": "target", "id": "nas", "reason": "no site"}]})))
    r = checks.check_legacy(_ctx(rt))
    assert r.data["unmigrated"] == [{"what": "target", "id": "nas", "reason": "no site"}] and "target nas" in r.summary


def test_checks_hold_slots_84_to_87():
    from stackhull.core.checks import _REGISTRY

    order = {c.id: c.order for c in _REGISTRY.values() if c.id.startswith(("observe.", "federation."))}
    assert order == {"observe.agents": 84, "observe.ingest": 85, "observe.push": 86, "observe.legacy": 87}
