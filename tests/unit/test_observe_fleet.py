"""Fleet status of observe agents: receipt-based statuses, Prometheus facts, never healthy without evidence."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from stackhull.core import observe_checks
from stackhull.observe import fleet, prometheus_login, sinks, state, tokens

NOW = datetime(2027, 1, 15, 8, 0, 0, tzinfo=UTC).timestamp()
PASSWORD = "prom-login-not-to-leak"  # noqa: S105 - a test value
AGENTS = [
    {"id": "hub", "name": "Hub", "kind": "site", "site": "home"},
    {"id": "branch", "name": "Branch", "kind": "site", "site": "branch"},
    {"id": "pve-a", "name": "Proxmox A", "kind": "node", "site": "home"},
    {"id": "spare", "name": "Spare", "kind": "site", "site": "spare", "expected": False},
]


def _iso(age: float) -> str:
    return datetime.fromtimestamp(NOW - age, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _vec(name, agent, value, **labels):
    return {"metric": {"__name__": name, "agent": agent, "site": "x", **labels}, "value": [NOW, str(value)]}


ANSWER = [
    _vec("hull_build_info", "hub", 1, version="2.0.0"),
    _vec("hull_site_info", "hub", 1, version="2.0.0"),
    _vec("hull_apps_total", "hub", 12),
    _vec("hull_apps_unhealthy", "hub", 0),
    _vec("hull_updates_available", "hub", 3),
    _vec("hull_build_info", "branch", 1, version="1.9.2"),
    _vec("hull_apps_total", "branch", 4),
    _vec("hull_apps_unhealthy", "branch", 1),
]


@pytest.fixture
def hub(papi, monkeypatch):
    monkeypatch.setattr(observe_checks, "RECEIVER_READY", True)
    monkeypatch.setattr(fleet, "_now", lambda: NOW)
    papi.rt.store.update("federation", {"role": "hub"}, actor="operator")
    papi.rt.store.update("observe", {"agents": AGENTS}, actor="operator")
    for a in ("hub", "branch", "pve-a"):
        tokens.mint(papi.rt.db, a)
    return papi


class Prom:
    """A fake Prometheus behind the fleet's HTTP seam; records each request."""

    def __init__(self, monkeypatch, answer=None, status=200, raises=None, installed=True):
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.answer, self.status, self.raises = answer, status, raises
        monkeypatch.setattr(sinks, "missing", lambda rt: [] if installed else ["prometheus"])
        monkeypatch.setattr(sinks, "store_base", lambda rt, app: "http://172.30.0.9:9090")
        monkeypatch.setattr(prometheus_login, "password", lambda store: PASSWORD)
        monkeypatch.setattr(fleet, "_fetch", self)

    def __call__(self, url, headers, timeout):
        self.calls.append((url, headers))
        if self.raises:
            raise self.raises
        body = {"status": "success", "data": {"resultType": "vector", "result": self.answer or []}}
        return self.status, json.dumps(body).encode()


def _push(api, agent, age):
    state.flush(api.rt.db, [state.Push(agent, _iso(age), 10, 100)])


def _list(api):
    r = api.client().get("/api/observe/agents")
    assert r.status_code == 200, r.text
    return {row["agent"]["id"]: row for row in r.json()}, r.text


def test_status_order():
    a = SimpleNamespace(expected=True)
    off = SimpleNamespace(expected=False)
    pushed = state.AgentState("x", _iso(10), _iso(10), 1, 1, None)
    old = state.AgentState("x", _iso(500), _iso(500), 1, 1, None)
    assert fleet.status_of(a, pushed, 1, 180, NOW) == "ok"
    assert fleet.status_of(off, pushed, 1, 180, NOW) == "disabled"  # disabled wins over a recent push
    assert fleet.status_of(a, pushed, 0, 180, NOW) == "no-token"  # so does a revoked last token
    assert fleet.status_of(off, None, 1, 180, NOW) == "disabled"
    assert fleet.status_of(a, old, 0, 180, NOW) == "no-token"
    assert fleet.status_of(a, None, 1, 180, NOW) == "waiting"
    assert fleet.status_of(a, old, 1, 180, NOW) == "stale"
    errored_only = state.AgentState("x", None, None, None, None, "refused")
    assert fleet.status_of(a, errored_only, 1, 180, NOW) == "waiting"


def test_ok_site_agents_carry_facts_and_the_query_sends_the_login(hub, monkeypatch):
    prom = Prom(monkeypatch, ANSWER)
    _push(hub, "hub", 20)
    _push(hub, "branch", 20)
    _push(hub, "pve-a", 20)
    rows, text = _list(hub)
    assert rows["hub"]["status"] == "ok" and rows["hub"]["healthy"] is True
    assert rows["hub"]["facts"] == {"version": "2.0.0", "apps_total": 12, "apps_unhealthy": 0, "updates_available": 3}
    assert rows["branch"]["healthy"] is False  # one unhealthy app
    assert rows["branch"]["facts"]["updates_available"] is None  # not exported: null, not zero
    assert rows["pve-a"]["status"] == "ok" and rows["pve-a"]["facts"] is None and rows["pve-a"]["healthy"] is True
    assert rows["spare"]["status"] == "disabled" and rows["spare"]["healthy"] is False
    assert len(prom.calls) == 1  # one query for the whole list
    url, headers = prom.calls[0]
    assert headers["Authorization"] == prometheus_login.header(PASSWORD)
    assert "/api/v1/query?query=" in url and "agent%21%3D%22%22" in url
    assert PASSWORD not in text and prometheus_login.header(PASSWORD) not in text


def test_never_pushed_and_stale_agents_are_never_healthy_and_never_ask_prometheus(hub, monkeypatch):
    prom = Prom(monkeypatch, ANSWER)  # Prometheus still holds old samples of both
    _push(hub, "branch", 181)  # just past agent_silent_s (180)
    rows, _ = _list(hub)
    assert rows["hub"]["status"] == "waiting" and rows["hub"]["healthy"] is False and rows["hub"]["facts"] is None
    assert rows["branch"]["status"] == "stale" and rows["branch"]["healthy"] is False
    assert rows["branch"]["facts"] is None
    assert rows["pve-a"]["status"] == "waiting" and rows["pve-a"]["healthy"] is False
    assert prom.calls == []


def test_an_agent_without_a_live_token_reads_no_token(hub, monkeypatch):
    prom = Prom(monkeypatch, ANSWER)
    _push(hub, "branch", 5)  # pushed a moment ago, then its token was revoked
    for t in tokens.list_tokens(hub.rt.db, "branch"):
        tokens.revoke(hub.rt.db, t.id, agent_id="branch")
    rows, _ = _list(hub)
    assert rows["branch"]["status"] == "no-token" and rows["branch"]["healthy"] is False
    assert rows["branch"]["facts"] is None and prom.calls == []


def test_a_disabled_agent_that_pushes_is_never_ok(hub, monkeypatch):
    Prom(monkeypatch, ANSWER)
    tokens.mint(hub.rt.db, "spare")
    _push(hub, "spare", 5)
    rows, _ = _list(hub)
    assert rows["spare"]["status"] == "disabled" and rows["spare"]["healthy"] is False and rows["spare"]["facts"] is None


@pytest.mark.parametrize("kind", ["raises", "500", "not-installed", "garbage"])
def test_prometheus_down_gives_null_facts_and_never_healthy(hub, monkeypatch, kind):
    if kind == "raises":
        prom = Prom(monkeypatch, ANSWER, raises=ConnectionRefusedError())
    elif kind == "500":
        prom = Prom(monkeypatch, ANSWER, status=500)
    elif kind == "not-installed":
        prom = Prom(monkeypatch, ANSWER, installed=False)
    else:
        prom = Prom(monkeypatch, ANSWER)
        monkeypatch.setattr(fleet, "_fetch", lambda url, headers, timeout: (200, b"<html>not json"))
    _push(hub, "hub", 5)
    rows, text = _list(hub)
    assert rows["hub"]["status"] == "ok"
    assert rows["hub"]["facts"] is None and rows["hub"]["healthy"] is False
    assert PASSWORD not in text
    assert kind != "not-installed" or prom.calls == []


def test_a_site_with_no_samples_has_null_facts(hub, monkeypatch):
    Prom(monkeypatch, [])
    _push(hub, "branch", 5)
    rows, _ = _list(hub)
    assert rows["branch"]["status"] == "ok" and rows["branch"]["facts"] is None and rows["branch"]["healthy"] is False


def test_label_text_read_back_is_cleaned_and_bounded(hub, monkeypatch):
    nasty = "9.9\n" + "x" * 300 + " Bearer abc.def.ghi"
    Prom(monkeypatch, [_vec("hull_build_info", "hub", 1, version=nasty), _vec("hull_apps_total", "hub", "NaN"),
                       _vec("hull_apps_unhealthy", "hub", -1)])  # fmt: skip
    _push(hub, "hub", 5)
    rows, _ = _list(hub)
    facts = rows["hub"]["facts"]
    assert "\n" not in facts["version"] and len(facts["version"]) <= fleet.TEXT_MAX
    assert facts["apps_total"] is None and facts["apps_unhealthy"] is None
    assert rows["hub"]["healthy"] is False


def test_show_has_status_and_add_or_change_never_ask_prometheus(hub, monkeypatch):
    prom = Prom(monkeypatch, ANSWER)
    _push(hub, "hub", 5)
    c = hub.client()
    r = c.get("/api/observe/agents/hub")
    assert r.status_code == 200 and r.json()["status"] == "ok" and r.json()["facts"]["apps_total"] == 12
    assert len(prom.calls) == 1
    r = c.patch("/api/observe/agents/hub", json={"name": "Hub Two"})
    assert r.status_code == 200 and r.json()["status"] == "ok" and r.json()["facts"] is None
    r = c.post("/api/observe/agents", json={"id": "new", "name": "New", "kind": "site", "site": "new"})
    assert r.status_code == 201 and r.json()["status"] == "no-token" and r.json()["healthy"] is False
    assert len(prom.calls) == 1


def test_the_agent_routes_need_auth(hub, monkeypatch):
    Prom(monkeypatch, ANSWER)
    anon = hub.client(token=False)
    assert anon.get("/api/observe/agents").status_code == 401
    assert anon.get("/api/observe/agents/hub").status_code == 401


def test_no_token_value_or_hash_in_the_list(hub, monkeypatch):
    Prom(monkeypatch, ANSWER)
    minted = tokens.mint(hub.rt.db, "hub")
    _push(hub, "hub", 5)
    _, text = _list(hub)
    assert minted.token not in text
    for row in hub.rt.db.connection().execute("SELECT * FROM observe_agent_tokens"):
        for v in dict(row).values():
            if isinstance(v, str) and len(v) >= 32:
                assert v not in text


def test_last_push_only_moves_forward(hub):
    _push(hub, "hub", 10)
    _push(hub, "hub", 100)  # an older receipt written late
    assert state.get(hub.rt.db, "hub").last_push_at == _iso(10)
    _push(hub, "hub", 1)
    assert state.get(hub.rt.db, "hub").last_push_at == _iso(1)
