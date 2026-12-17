"""The observe doctor checks: silent without targets, then credentials, the scraping apps and IPv6 literals."""

from __future__ import annotations

from stackhull.core import observe_checks as checks
from stackhull.lifecycle import observe_sync, records

NODE = {"id": "web-1", "kind": "node", "address": "10.0.0.5"}
BEARER = {"id": "web-2", "kind": "node", "address": "web-2.example.com", "auth": "bearer"}
PVE = {"id": "pve-a", "kind": "pve", "address": "192.168.1.20", "pve_user": "monitor@pve", "pve_key_name": "hull"}


def _install(rt, app):
    records.upsert_app(rt.db, app, options={}, exposure="internal", auth_mode="sso")
    records.mark_installed(rt.db, app, 1)


def test_the_secret_name_is_defined_once_and_shared():
    from stackhull.api.routers import observe as api_observe
    from stackhull.observe.legacy import observe_secret_name

    assert observe_sync.secret_name is observe_secret_name is api_observe.secret_name
    assert checks.observe_secret_name is observe_secret_name
    assert observe_secret_name("web-1") == "observe-target-web-1"
