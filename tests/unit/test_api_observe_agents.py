"""Observe agent routes: hub-only add/mint, password re-confirmation, mint-once, revoke, 404s, no secret leaks."""

from __future__ import annotations

import json

import pytest
from _auth_helpers import Browser, freeze, setup_admin

from stackhull.core import observe_checks
from stackhull.observe import tokens

AGENT = {"id": "pve-a", "name": "Proxmox A", "kind": "node", "site": "home"}


@pytest.fixture
def hub(papi, monkeypatch):
    monkeypatch.setattr(observe_checks, "RECEIVER_READY", True)  # the build that ships the receiver flips it
    papi.rt.store.update("federation", {"role": "hub"}, actor="operator")
    return papi


def _rows(rt, prefix):
    return [dict(r) for r in rt.db.connection().execute(
        "SELECT * FROM activity WHERE action LIKE ?", (prefix + "%",))]  # fmt: skip


def _mint(api, agent_id="pve-a"):
    return api.client().post(f"/api/observe/agents/{agent_id}/tokens")


def test_add_list_show_change_remove(hub):
    c = hub.client()
    r = c.post("/api/observe/agents", json=AGENT)
    assert r.status_code == 201, r.text
    assert r.json()["agent"]["id"] == "pve-a" and r.json()["live_count"] == 0
    assert c.post("/api/observe/agents", json=AGENT).status_code == 409
    assert [row["agent"]["id"] for row in c.get("/api/observe/agents").json()] == ["pve-a"]
    assert c.get("/api/observe/agents/pve-a").json()["last_push_at"] is None
    r = c.patch("/api/observe/agents/pve-a", json={"name": "Proxmox Alpha"})
    assert r.status_code == 200 and r.json()["agent"]["name"] == "Proxmox Alpha"
    assert c.patch("/api/observe/agents/pve-a", json={"id": "other"}).status_code == 422
    assert c.patch("/api/observe/agents/pve-a", json={"kind": "bogus"}).status_code == 422
    _mint(hub)
    r = c.delete("/api/observe/agents/pve-a")
    assert r.status_code == 200 and r.json() == {"id": "pve-a", "removed": True, "revoked_count": 1}
    assert tokens.has_live(hub.rt.db) is False
    assert c.get("/api/observe/agents").json() == []
    actions = [r["action"] for r in _rows(hub.rt, "observe.")]
    assert actions == ["observe.agent.add", "observe.agent.change", "observe.token.mint", "observe.agent.remove"]


def test_an_invalid_agent_is_refused_without_echoing_the_value(hub):
    r = hub.client().post("/api/observe/agents", json={**AGENT, "id": "Not A Slug!"})
    assert r.status_code == 422 and "Not A Slug!" not in r.text


def test_unknown_agents_and_tokens_are_404(hub):
    c = hub.client()
    for method, path in (("GET", "/api/observe/agents/nope"), ("PATCH", "/api/observe/agents/nope"),
                         ("DELETE", "/api/observe/agents/nope"), ("GET", "/api/observe/agents/nope/tokens"),
                         ("POST", "/api/observe/agents/nope/tokens"),
                         ("DELETE", "/api/observe/agents/nope/tokens/1")):  # fmt: skip
        r = c.request(method, path, json={} if method == "PATCH" else None)
        assert r.status_code == 404, (method, path, r.text)
        assert "nope" not in r.text
    c.post("/api/observe/agents", json=AGENT)
    assert c.delete("/api/observe/agents/pve-a/tokens/999").status_code == 404


def test_add_and_mint_are_hub_only_but_cleanup_works_anywhere(hub):
    c = hub.client()
    c.post("/api/observe/agents", json=AGENT)
    minted = _mint(hub).json()
    hub.rt.store.update("federation", {"role": "off"}, actor="operator")
    assert c.post("/api/observe/agents", json={**AGENT, "id": "b"}).status_code == 409
    assert _mint(hub).status_code == 409
    assert c.get("/api/observe/agents/pve-a/tokens").status_code == 200
    assert c.delete(f"/api/observe/agents/pve-a/tokens/{minted['id']}").json()["revoked"] is True
    assert c.delete("/api/observe/agents/pve-a").status_code == 200


def test_mint_returns_the_token_once_and_nothing_else_shows_it(hub):
    c = hub.client()
    c.post("/api/observe/agents", json=AGENT)
    r = _mint(hub)
    assert r.status_code == 201 and r.headers["cache-control"] == "no-store"
    body = r.json()
    token = body["value"]
    assert token.startswith(tokens.TOKEN_PREFIX) and body["agent_id"] == "pve-a"
    digest = tokens.digest(token)
    for path in ("/api/observe/agents", "/api/observe/agents/pve-a", "/api/observe/agents/pve-a/tokens"):
        text = c.get(path).text
        assert token not in text and digest not in text
    listed = c.get("/api/observe/agents/pve-a/tokens").json()
    assert listed == [{"id": body["id"], "created_at": body["created_at"], "revoked_at": None, "live": True}]
    rows = _rows(hub.rt, "observe.token")
    assert len(rows) == 1 and token not in json.dumps(rows) and digest not in json.dumps(rows)
    assert json.loads(rows[0]["detail_json"]) == {"token_id": body["id"]}


def test_revoke_takes_effect_and_is_recorded_once(hub):
    c = hub.client()
    c.post("/api/observe/agents", json=AGENT)
    first, second = _mint(hub).json(), _mint(hub).json()
    r = c.delete(f"/api/observe/agents/pve-a/tokens/{first['id']}")
    assert r.json() == {"id": first["id"], "revoked": True}
    assert c.delete(f"/api/observe/agents/pve-a/tokens/{first['id']}").json()["revoked"] is False
    live = [t["id"] for t in c.get("/api/observe/agents/pve-a/tokens").json() if t["live"]]
    assert live == [second["id"]]
    assert len(_rows(hub.rt, "observe.token.revoke")) == 1
    c.post("/api/observe/agents", json={**AGENT, "id": "other"})
    assert c.delete(f"/api/observe/agents/other/tokens/{second['id']}").status_code == 404  # not its token


def test_mint_needs_a_fresh_password_confirmation_from_a_session(hub, monkeypatch):
    hub.client().post("/api/observe/agents", json=AGENT)
    setup_admin(hub)
    clock = freeze(monkeypatch)
    b = Browser(hub)
    b.login()
    clock.advance(seconds=400)
    r = b.request("POST", "/api/observe/agents/pve-a/tokens")
    assert (r.status_code, r.json()["code"]) == (403, "reauth_required")
    assert tokens.list_tokens(hub.rt.db) == [] and _rows(hub.rt, "observe.token") == []
    assert hub.client(token=False).post("/api/observe/agents/pve-a/tokens").status_code == 401


def test_push_status_reports_presence_only(papi):
    papi.rt.store.update("federation", {"role": "spoke", "hub_url": "https://hub.example.com"}, actor="operator")
    c = papi.client()
    assert c.get("/api/observe/push").json() == {"role": "spoke", "hub_url": "https://hub.example.com",
                                                 "push_logs": True, "token_present": False,
                                                 "receiver_ready": True}  # fmt: skip
    papi.rt.secrets.set("observe-push-token", "hullpush_synthetic-value-0123", kind="api_key", source="operator")
    r = c.get("/api/observe/push")
    assert r.json()["token_present"] is True and "synthetic-value" not in r.text


def test_mint_is_refused_until_the_push_receiver_ships(papi, monkeypatch):
    monkeypatch.setattr(observe_checks, "RECEIVER_READY", False)  # the one test of the pre-receiver 409
    papi.rt.store.update("federation", {"role": "hub"}, actor="operator")
    c = papi.client()
    assert c.post("/api/observe/agents", json=AGENT).status_code == 201  # registering an agent still works
    r = _mint(papi)
    assert (r.status_code, r.json()["code"]) == (409, "conflict")
    assert r.json()["message"] == "the push receiver is not available in this build yet"
    assert tokens.list_tokens(papi.rt.db) == [] and _rows(papi.rt, "observe.token") == []
    assert c.get("/api/observe/push").json()["receiver_ready"] is False
    monkeypatch.setattr(observe_checks, "RECEIVER_READY", True)
    assert c.get("/api/observe/push").json()["receiver_ready"] is True
    assert _mint(papi).status_code == 201


SPOKE = {"role": "spoke", "hub_url": "https://hub.example.com"}


@pytest.fixture
def spoke(papi, monkeypatch):
    jobs: list[str] = []
    from stackhull.links import reconcile

    monkeypatch.setattr(reconcile, "request_sync", lambda rt, *a, actor="operator", **k: jobs.append(actor) or 41)
    papi.rt.store.update("federation", SPOKE, actor="operator")
    papi.jobs = jobs
    return papi


def test_a_spoke_stores_and_clears_its_push_token_without_echoing_it(spoke, caplog):
    value = tokens.new_token()
    c = spoke.client()
    with caplog.at_level("DEBUG"):
        r = c.put("/api/observe/push/token", json={"token": value})
    assert r.status_code == 200, r.text
    assert r.json() == {"token_present": True, "removed": False, "job_id": 41}
    assert spoke.rt.secrets.get("observe-push-token").reveal() == value
    assert c.get("/api/observe/push").json()["token_present"] is True
    r2 = c.delete("/api/observe/push/token")
    assert r2.json() == {"token_present": False, "removed": True, "job_id": 41}
    assert spoke.rt.secrets.exists("observe-push-token") is False
    assert c.delete("/api/observe/push/token").json() == {"token_present": False, "removed": False, "job_id": 41}
    assert spoke.jobs == ["operator"] * 3  # a delete with nothing stored still syncs: Alloy's files may be stale
    rows = _rows(spoke.rt, "observe.push_token")
    assert [r["action"] for r in rows] == ["observe.push_token.set", "observe.push_token.clear"]
    body = value[len(tokens.TOKEN_PREFIX):]
    for text in (r.text, r2.text, json.dumps(rows), caplog.text):
        assert body not in text


def test_a_hub_may_store_its_own_push_token_but_role_off_may_not(spoke):
    c = spoke.client()
    spoke.rt.store.update("federation", {"role": "hub"}, actor="operator")
    assert c.put("/api/observe/push/token", json={"token": tokens.new_token()}).status_code == 200
    spoke.rt.store.update("federation", {"role": "off"}, actor="operator")
    r = c.put("/api/observe/push/token", json={"token": tokens.new_token()})
    assert (r.status_code, r.json()["code"]) == (409, "conflict") and "spoke" in r.json()["message"]
    assert c.delete("/api/observe/push/token").json()["removed"] is True  # a leftover can always go
    spoke.rt.store.update("federation", {"role": "hub"}, actor="operator")
    assert c.put("/api/observe/push/token", json={"token": tokens.new_token()}).status_code == 200
    r = c.delete("/api/observe/push/token")
    assert r.status_code == 200 and r.json()["removed"] is True
    assert spoke.rt.secrets.exists("observe-push-token") is False
    assert spoke.jobs == ["operator"] * 4


@pytest.mark.parametrize("bad", [
    "", "hullpush_", "hullpush_short", "nothull_" + "a" * 43, "hullpush_" + "a" * 43 + "\n",
    "hullpush_" + "a" * 20 + " " + "a" * 22, "hullpush_" + "a" * 43 + "\x00", "hullpush_" + "a" * 43 + "\t",
    " hullpush_" + "a" * 43, "hullpush_" + "a" * 300, "hullpush_" + "a" * 40 + "+/=",
])  # fmt: skip
def test_a_value_of_the_wrong_shape_is_refused_unechoed(spoke, bad, caplog):
    with caplog.at_level("DEBUG"):
        r = spoke.client().put("/api/observe/push/token", json={"token": bad})
    assert r.status_code == 422, r.text
    assert (bad[9:] or "\x01") not in r.text and (bad[9:] or "\x01") not in caplog.text
    assert spoke.rt.secrets.exists("observe-push-token") is False and spoke.jobs == []
    assert _rows(spoke.rt, "observe.push_token") == []


def test_the_push_token_body_is_strict_and_needs_auth(spoke):
    c = spoke.client()
    assert c.put("/api/observe/push/token", json={"value": tokens.new_token()}).status_code == 422
    assert c.put("/api/observe/push/token", json={"token": tokens.new_token(), "x": 1}).status_code == 422
    assert spoke.client(token=False).put("/api/observe/push/token",
                                         json={"token": tokens.new_token()}).status_code == 401  # fmt: skip
    assert spoke.client(token=False).delete("/api/observe/push/token").status_code == 401


def test_a_failed_sync_request_never_undoes_the_store(spoke, monkeypatch):
    from stackhull.links import reconcile

    def boom(*a, **k):
        raise RuntimeError("runner down")

    monkeypatch.setattr(reconcile, "request_sync", boom)
    r = spoke.client().put("/api/observe/push/token", json={"token": tokens.new_token()})
    assert r.status_code == 200 and r.json()["job_id"] is None
    assert spoke.rt.secrets.exists("observe-push-token") is True


def test_storing_or_clearing_the_push_token_needs_a_fresh_password_confirmation(spoke, monkeypatch):
    setup_admin(spoke)
    clock = freeze(monkeypatch)
    b = Browser(spoke)
    b.login()
    clock.advance(seconds=400)
    for method, body in (("PUT", {"token": tokens.new_token()}), ("DELETE", None)):
        r = b.request(method, "/api/observe/push/token", json=body)
        assert (r.status_code, r.json()["code"]) == (403, "reauth_required"), method
    assert spoke.rt.secrets.exists("observe-push-token") is False and spoke.jobs == []
    assert _rows(spoke.rt, "observe.push_token") == []
    assert spoke.client().put("/api/observe/push/token", json={"token": tokens.new_token()}).status_code == 200
    assert spoke.client().delete("/api/observe/push/token").status_code == 200  # the CLI's local token passes
