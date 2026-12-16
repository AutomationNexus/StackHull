"""The install previews' ``edge`` block: whether the install needs the edge, its state and what the install does first."""

from __future__ import annotations

import pytest
from _api_helpers import Api

from stackhull.lifecycle import edge, health

TRAEFIK_MAIN = health.container_name("traefik", "main")


@pytest.fixture
def client(bundled, monkeypatch):
    monkeypatch.setattr(edge, "_ports_held", lambda rt: None)
    monkeypatch.setattr(health, "http_get", lambda rt, name, port, path, host=None:
                        (200, {}) if rt.docker.inspect_container(name) else None)  # fmt: skip
    return Api(bundled).client()


def preview(client, app_id, **query):
    r = client.post(f"/api/apps/{app_id}/install/preview", params=query)
    assert r.status_code == 200, r.text
    return r.json()["edge"]


def test_a_domain_default_app_says_the_edge_is_installed_first(client):
    # heimdall lands on the domain by default (it has no login of its own)
    assert preview(client, "heimdall") == {"needed": True, "state": "absent", "action": "install",
                                           "reason": "Traefik is not installed"}  # fmt: skip


def test_the_exposure_query_decides_the_block(client):
    assert preview(client, "plex", exposure="lan") == {"needed": False, "state": "not_needed",
                                                       "action": "none", "reason": None}  # fmt: skip
    assert preview(client, "heimdall", exposure="domain")["action"] == "install"


def test_an_exposure_the_manifest_does_not_allow_is_ignored(client):
    body = client.post("/api/apps/heimdall/install/preview", params={"exposure": "lan"}).json()
    assert body["exposure"]["mode"] == "domain"  # heimdall only allows internal and domain
    assert body["edge"] == {"needed": True, "state": "absent", "action": "install",
                            "reason": "Traefik is not installed"}  # fmt: skip


def test_an_unknown_exposure_is_a_422(client):
    assert client.post("/api/apps/heimdall/install/preview", params={"exposure": "public"}).status_code == 422


def test_a_running_edge_needs_nothing(bundled, client):
    bundled.docker.add_container(TRAEFIK_MAIN, status="running")
    assert preview(client, "heimdall") == {"needed": True, "state": "running", "action": "none", "reason": None}


def test_an_unhealthy_edge_asks_for_a_repair_with_the_reason(bundled, client, monkeypatch):
    bundled.docker.add_container(TRAEFIK_MAIN, status="running")
    monkeypatch.setattr(health, "http_get", lambda *a, **kw: None)
    block = preview(client, "heimdall")
    assert (block["state"], block["action"]) == ("unhealthy", "repair")
    assert "/ping" in block["reason"]


def test_held_ports_ask_for_a_repair(client, monkeypatch):
    monkeypatch.setattr(edge, "_ports_held", lambda rt: "443/tcp held by nginx")
    block = preview(client, "heimdall")
    assert (block["state"], block["action"]) == ("absent", "repair") and "nginx" in block["reason"]


def test_the_stack_preview_carries_one_edge_block(bundled, client):
    stack = bundled.registry.get("heimdall").group
    body = client.post(f"/api/stacks/{stack}/install/preview").json()
    assert body["edge"]["needed"] is True and body["edge"]["action"] == "install"
