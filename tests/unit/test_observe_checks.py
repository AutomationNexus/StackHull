"""The observe doctor checks: silent without targets, then credentials, the scraping apps and IPv6 literals."""

from __future__ import annotations

from stackhull.core import observe_checks as checks
from stackhull.core.checks import run_checks
from stackhull.lifecycle import observe_sync, records

NODE = {"id": "web-1", "kind": "node", "address": "10.0.0.5"}
BEARER = {"id": "web-2", "kind": "node", "address": "web-2.example.com", "auth": "bearer"}
PVE = {"id": "pve-a", "kind": "pve", "address": "192.168.1.20", "pve_user": "monitor@pve", "pve_key_name": "hull"}


def _install(rt, app):
    records.upsert_app(rt.db, app, options={}, exposure="internal", auth_mode="sso")
    records.mark_installed(rt.db, app, 1)


def test_the_secret_name_is_defined_once_and_shared():
    from stackhull.api.routers import observe as api_observe
    from stackhull.core.settings import observe_secret_name

    assert observe_sync.secret_name is observe_secret_name is api_observe.secret_name
    assert checks.observe_secret_name is observe_secret_name
    assert observe_secret_name("web-1") == "observe-target-web-1"


def test_every_check_is_silent_without_an_enabled_target(cli):
    rt = cli.build()
    ids = (checks.SECRETS_CHECK, checks.APPS_CHECK, checks.IPV6_CHECK)
    assert run_checks(rt.check_context, phase="doctor", ids=ids) == []
    rt.store.update("observe", {"targets": [{**BEARER, "enabled": False}]}, actor="operator")
    assert run_checks(rt.check_context, phase="doctor", ids=ids) == []


def test_the_secrets_check_names_targets_without_a_credential(cli):
    rt = cli.build()
    rt.store.update("observe", {"targets": [NODE, BEARER, PVE]}, actor="operator")
    warn = checks.check_secrets(rt.check_context)
    assert warn.status == "warn" and warn.data["missing"] == ["web-2", "pve-a"]  # a no-auth node needs none
    rt.secrets.set("observe-target-web-2", "hull_TEST_x", kind="api_key")
    rt.secrets.set("observe-target-pve-a", "hull_TEST_y", kind="api_key")
    assert checks.check_secrets(rt.check_context).status == "ok"


def test_the_apps_check_wants_prometheus_and_for_pve_the_exporter(cli):
    rt = cli.build()
    rt.store.update("observe", {"targets": [NODE]}, actor="operator")
    assert checks.check_apps(rt.check_context).data["absent"] == ["prometheus"]
    _install(rt, "prometheus")
    assert checks.check_apps(rt.check_context).status == "ok"
    rt.store.update("observe", {"targets": [NODE, PVE]}, actor="operator")
    assert checks.check_apps(rt.check_context).data["absent"] == ["pve-exporter"]


def test_the_ipv6_check_names_targets_at_a_v6_literal(cli):
    rt = cli.build()
    rt.store.update("observe", {"targets": [NODE, {**NODE, "id": "v6", "address": "[2001:db8::5]:9100"}]},
                    actor="operator")  # fmt: skip
    warn = checks.check_ipv6(rt.check_context)
    assert warn.status == "warn" and warn.data["targets"] == ["v6"]
