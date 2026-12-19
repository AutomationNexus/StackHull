"""The observe doctor checks: agents and ingest on a hub, push on a spoke, and 1.x leftovers."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from stackhull.core import observe_checks as checks
from stackhull.lifecycle import records
from stackhull.observe import registry, state, tokens, upgrade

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
    monkeypatch.setattr(checks, "RECEIVER_READY", False)  # the pre-receiver path, then the shipped one
    rt = cli.build()
    _role(rt, "hub")
    assert checks.check_agents(_ctx(rt)).status == "info"
    rt.store.update("observe", {"agents": [AGENT, {**AGENT, "id": "quiet", "expected": False}]}, actor="operator")
    r = checks.check_agents(_ctx(rt))
    assert (r.status, r.data["no_token"]) == ("info", ["pve-a"])  # no receiver yet: nothing to mint or push to
    assert "token mint" not in r.hint and "waiting for the push receiver" in r.summary
    monkeypatch.setattr(checks, "RECEIVER_READY", True)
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


def test_ingest_needs_prometheus_and_loki_then_says_the_receiver_is_not_here_yet(cli, monkeypatch):
    assert checks.RECEIVER_READY is True  # this build ships the receiver
    rt = cli.build()
    _role(rt, "hub")
    r = checks.check_ingest(_ctx(rt))
    assert (r.status, r.data["absent"]) == ("warn", ["prometheus", "loki"])
    _install(rt, "prometheus")
    _install(rt, "loki")
    r = checks.check_ingest(_ctx(rt))
    assert (r.status, r.data) == ("ok", {"absent": [], "receiver": True})  # no state tree: nothing to judge
    stack = rt.paths.stacks / "prometheus"
    ctx = SimpleNamespace(settings=rt.settings, db=rt.db, secrets=rt.secrets, paths=rt.paths)
    r = checks.check_ingest(ctx)  # never rendered
    assert (r.status, r.data["receiver"]) == ("warn", False) and "redeploy" in r.hint
    stack.mkdir(parents=True, exist_ok=True)
    (stack / "compose.yml").write_text("services:\n  prometheus:\n    command: [--config.file=x]\n", encoding="utf-8")
    assert checks.check_ingest(ctx).status == "warn"  # rendered before this host became a hub
    (stack / "compose.yml").write_text(
        f"services:\n  prometheus:\n    command: [{checks.RECEIVER_FLAG}, {checks.WEB_CONFIG_FLAG}web.yml]\n",
        encoding="utf-8")  # fmt: skip
    assert checks.check_ingest(ctx).status == "ok"
    monkeypatch.setattr(checks, "RECEIVER_READY", False)
    r = checks.check_ingest(_ctx(rt))
    assert (r.status, r.data) == ("warn", {"absent": [], "receiver": False})


def test_push_on_a_spoke_needs_hub_url_and_token(cli, monkeypatch):
    monkeypatch.setattr(checks, "RECEIVER_READY", False)
    rt = cli.build()
    _role(rt, "spoke")
    r = checks.check_push(_ctx(rt))
    assert r.status == "info" and "hub URL" in r.summary and "token" not in r.summary + r.hint  # nothing stores it yet
    monkeypatch.setattr(checks, "RECEIVER_READY", True)
    r = checks.check_push(_ctx(rt))
    assert r.status == "warn" and "hub_url" in r.summary and "push token" in r.summary
    monkeypatch.setattr(checks, "RECEIVER_READY", False)
    _role(rt, "spoke", hub_url="https://hub.example.com")
    assert checks.check_push(_ctx(rt)).status == "info"
    monkeypatch.setattr(checks, "RECEIVER_READY", True)
    r = checks.check_push(_ctx(rt))
    assert r.status == "warn" and "push token" in r.summary
    rt.secrets.set(checks.PUSH_SECRET, "hullpush_synthetic-0123456789", kind="api_key", source="operator")
    r = checks.check_push(_ctx(rt))  # the observe sync skips the push without a site id: say so
    assert r.status == "warn" and "site id" in r.summary and "--site-id" in r.hint and r.data["site_id"] is False
    rt.store.update("site", {"id": "b"}, actor="operator")
    assert checks.check_push(_ctx(rt)).status == "ok"


def test_push_on_a_hub_warns_only_for_a_push_token_without_a_site_id(cli):
    rt = cli.build()
    _role(rt, "hub")
    assert checks.check_push(_ctx(rt)) is None  # no push token: the hub does not push to itself
    rt.secrets.set(checks.PUSH_SECRET, "hullpush_synthetic-0123456789", kind="api_key", source="operator")
    r = checks.check_push(_ctx(rt))
    assert r.status == "warn" and "site id" in r.summary and "hullpush_" not in r.summary + r.hint
    rt.store.update("site", {"id": "hub"}, actor="operator")
    assert checks.check_push(_ctx(rt)) is None


def test_a_leftover_pve_exporter_is_a_missing_definition_and_no_doctor_check_crashes(cli):
    from stackhull.core.checks import run_checks

    rt = cli.build()
    _install(rt, "pve-exporter")
    import stackhull.apps

    assert not (Path(stackhull.apps.__file__).parent / "pve-exporter").exists()  # the bundle ships no definition
    assert "pve-exporter" not in {m.id for m in rt.registry.all()}
    results = run_checks(rt.check_context, phase="doctor")
    assert not [r.id for r in results if r.summary.startswith("check crashed")]
    (legacy,) = [r for r in results if r.id == checks.LEGACY_CHECK]
    assert "hull remove pve-exporter" in legacy.hint and legacy.data["pve_exporter"] is True


def test_legacy_reports_the_pve_exporter_and_unmigrated_entries(cli, monkeypatch):
    monkeypatch.setattr(checks, "RECEIVER_READY", False)
    rt = cli.build()
    _install(rt, "pve-exporter")
    assert checks.check_legacy(_ctx(rt)) is None  # no removal advice while the exporter still serves
    monkeypatch.setattr(checks, "RECEIVER_READY", True)
    r = checks.check_legacy(_ctx(rt))
    assert r.status == "info" and "hull remove pve-exporter" in r.hint and r.data["pve_exporter"] is True
    with rt.db.transaction() as conn:
        conn.execute("INSERT INTO settings(key, value_json, updated_at) VALUES (?, ?, 'x')", (upgrade.FLAG_KEY, json.dumps(
            {"done_at": "x", "counts": {}, "unmigrated": [{"what": "target", "id": "nas", "reason": "no site"}]})))
    r = checks.check_legacy(_ctx(rt))
    assert r.data["unmigrated"] == [{"what": "target", "id": "nas", "reason": "no site"}] and "target nas" in r.summary


def test_checks_hold_slots_84_to_87():
    from stackhull.core.checks import _REGISTRY

    order = {c.id: c.order for c in _REGISTRY.values() if c.id.startswith(("observe.", "federation."))}
    assert order == {"observe.agents": 84, "observe.ingest": 85, "observe.push": 86, "observe.legacy": 87}


def test_agents_off_a_hub_warn_to_set_the_role(cli):
    rt = cli.build()
    assert checks.check_agents(_ctx(rt)) is None  # no agents, not a hub: silent
    from stackhull.observe import registry

    registry.add(rt.store, {"id": "pve-a", "name": "pve-a", "kind": "node", "site": "pve-a"}, actor="operator")
    r = checks.check_agents(_ctx(rt))
    assert r.status == "warn" and "hull federation role hub" in r.hint and r.data["agents"] == 1


def test_legacy_lists_kept_1x_credentials_as_info(cli):
    rt = cli.build()
    rt.secrets.generate("observe-target-pve-a", kind="api_key")
    rt.secrets.generate("federation-token", kind="api_key")
    r = checks.check_legacy(_ctx(rt))
    assert r.status == "info" and r.data["legacy_secrets"] == ["federation-token", "observe-target-pve-a"]
    assert "rollback" in r.summary


def _upgraded(rt, counts, unmigrated=()):
    with rt.db.transaction() as conn:
        conn.execute("INSERT INTO settings(key, value_json, updated_at) VALUES (?, ?, 'x')", (upgrade.FLAG_KEY, json.dumps(
            {"done_at": "x", "counts": counts, "unmigrated": list(unmigrated)})))


def test_legacy_says_migrated_agents_alert_after_their_first_push(cli):
    rt = cli.build()
    _upgraded(rt, {"node_agents": 2, "site_agents": 0, "scrapes_folded": 1, "unmigrated": 0})
    registry.add(rt.store, {"id": "pve-a", "name": "A", "kind": "node", "site": "a", "expected": False,
                            "auto_expect": True}, actor="operator")  # fmt: skip
    r = checks.check_legacy(_ctx(rt))
    assert r.status == "info" and r.data["waiting_first_push"] == ["pve-a"]
    assert "migrated agents start alerting after their first push" in r.hint
    registry.expect_pushed(rt.store, ["pve-a"])
    r = checks.check_legacy(_ctx(rt))
    assert r.status == "ok" and r.data["waiting_first_push"] == []


def test_legacy_is_quiet_after_an_upgrade_that_found_nothing(cli):
    rt = cli.build()
    _upgraded(rt, {"node_agents": 0, "site_agents": 0, "scrapes_folded": 0, "unmigrated": 0})
    r = checks.check_legacy(_ctx(rt))
    assert r.status == "ok" and r.data["waiting_first_push"] == []
