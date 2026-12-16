"""The edge status and repair routes, and ``hull edge status|repair``."""

from __future__ import annotations

import json

import pytest
from _api_helpers import make_api

from stackhull.lifecycle import edge, health, records

TRAEFIK_MAIN = health.container_name("traefik", "main")
ROUTES = [("GET", "/api/edge/status"), ("POST", "/api/edge/repair")]


@pytest.fixture
def api(cli, cheap_hash, monkeypatch):
    from stackhull.core.jobs import JobRunner

    monkeypatch.setattr(JobRunner, "accepting", property(lambda self: True))
    monkeypatch.setattr(edge, "_ports_held", lambda rt: None)
    monkeypatch.setattr(health, "http_get", lambda rt, name, port, path, host=None:
                        (200, {}) if rt.docker.inspect_container(name) else None)  # fmt: skip
    return make_api(cli, apps={"web": {}})


def route_web(rt):
    records.upsert_app(rt.db, "web", options={}, exposure="domain", auth_mode="sso")
    records.mark_installed(rt.db, "web", 1)


def no_domain(rt):
    rt.store.update("edge", {"domain": None, "domain_skipped": True}, actor="operator")


def test_no_session_is_401(api):
    for method, path in ROUTES:
        r = api.client(token=False).request(method, path)
        assert r.status_code == 401 and r.json()["code"] == "unauthorized", path


def test_status_of_an_absent_edge_with_nothing_routed(api):
    s = api.client().get("/api/edge/status").json()
    assert s == {"domain": "example.com", "state": "absent", "reason": "Traefik is not installed",
                 "ports_blocked": False, "action": "install", "required": False, "http_port": 80,
                 "https_port": 443, "routed_apps": [], "external_routes": 0}  # fmt: skip


def test_status_names_what_is_routed_and_a_running_edge(api):
    route_web(api.rt)
    api.rt.docker.add_container(TRAEFIK_MAIN, status="running")
    s = api.client().get("/api/edge/status").json()
    assert (s["state"], s["action"], s["required"], s["routed_apps"]) == ("running", "none", True, ["web"])


def test_status_without_a_domain_is_not_needed(api):
    no_domain(api.rt)
    s = api.client().get("/api/edge/status").json()
    assert (s["domain"], s["state"], s["action"], s["required"]) == (None, "not_needed", "none", False)


def test_repair_queues_an_operator_edge_apply_and_records_it(api, monkeypatch):
    submitted = []
    monkeypatch.setattr(api.rt.runner, "submit", lambda kind, params, **kw: submitted.append((kind, params, kw)) or 7)
    r = api.client().post("/api/edge/repair")
    assert r.status_code == 202 and r.json() == {"job_id": 7}
    assert submitted == [("edge.apply", {}, {"actor": "operator"})]
    from stackhull.core import runtime_state

    assert runtime_state.get(api.rt.db, edge.PENDING_KEY)["links"] is False  # a manager that dies still owes it


def test_repair_without_a_domain_is_a_409(api, monkeypatch):
    no_domain(api.rt)
    monkeypatch.setattr(api.rt.runner, "submit", lambda *a, **kw: pytest.fail("nothing to repair"))
    r = api.client().post("/api/edge/repair")
    assert r.status_code == 409 and "edge.domain" in r.json()["message"]


def test_repair_without_job_workers_is_a_503_and_records_nothing(api, monkeypatch):
    from stackhull.core import runtime_state
    from stackhull.core.jobs import JobRunner

    monkeypatch.setattr(JobRunner, "accepting", property(lambda self: False))
    monkeypatch.setattr(api.rt.runner, "submit", lambda *a, **kw: pytest.fail("nothing queued"))
    r = api.client().post("/api/edge/repair")
    assert r.status_code == 503 and "workers are not accepting" in r.json()["message"]
    assert runtime_state.get(api.rt.db, edge.PENDING_KEY) is None


def test_queue_repair_refuses_without_job_workers_and_records_nothing(api, monkeypatch):
    from stackhull.core import runtime_state
    from stackhull.core.jobs import JobRunner
    from stackhull.lifecycle.redeploy import LifecycleError

    monkeypatch.setattr(JobRunner, "accepting", property(lambda self: False))
    monkeypatch.setattr(api.rt.runner, "submit", lambda *a, **kw: pytest.fail("nothing queued"))
    with pytest.raises(LifecycleError, match="workers are not accepting"):
        edge.queue_repair(api.rt)
    assert runtime_state.get(api.rt.db, edge.PENDING_KEY) is None


def test_a_failed_repair_submit_rolls_back_the_pending_request(api, monkeypatch):
    from stackhull.core import runtime_state
    from stackhull.lifecycle.redeploy import LifecycleError

    monkeypatch.setattr(api.rt.runner, "submit",
                        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("db locked")))
    with pytest.raises(LifecycleError, match="could not be queued") as exc:
        edge.queue_repair(api.rt)
    assert isinstance(exc.value.__cause__, RuntimeError)
    assert runtime_state.get(api.rt.db, edge.PENDING_KEY) is None
    earlier = {"since": "2026-01-01T00:00:00Z", "id": "old", "links": True}
    runtime_state.put(api.rt.db, edge.PENDING_KEY, earlier)
    with pytest.raises(LifecycleError, match="could not be queued"):
        edge.queue_repair(api.rt)
    assert runtime_state.get(api.rt.db, edge.PENDING_KEY) == earlier


def test_a_repair_whose_submit_fails_is_a_503_and_rolls_back(api, monkeypatch):
    from stackhull.core import runtime_state

    monkeypatch.setattr(api.rt.runner, "submit",
                        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("db locked")))
    r = api.client().post("/api/edge/repair")
    assert r.status_code == 503, r.text
    assert "could not be queued" in r.json()["message"] and "db locked" not in r.json()["message"]
    assert runtime_state.get(api.rt.db, edge.PENDING_KEY) is None


def test_cli_status_exits_1_when_a_routed_edge_is_down(api, cli, capsys):
    assert cli.run("edge", "status") == 0  # nothing routed: an absent edge is fine
    route_web(api.rt)
    capsys.readouterr()
    assert cli.run("edge", "status") == 1
    out = capsys.readouterr()
    assert "edge: absent (Traefik is not installed)" in out.out and "routed: apps web" in out.out
    assert "`hull edge repair` will install it" in out.err
    assert cli.run("edge", "status", "--json") == 1
    assert json.loads(capsys.readouterr().out)["routed_apps"] == ["web"]


def test_cli_repair_no_wait_prints_the_job_id(api, cli, capsys, monkeypatch):
    monkeypatch.setattr(api.rt.runner, "submit", lambda *a, **kw: 41)
    assert cli.run("edge", "repair", "--no-wait") == 0
    assert capsys.readouterr().out.strip() == "41"


def test_cli_repair_without_a_domain_fails(api, cli, capsys):
    no_domain(api.rt)
    assert cli.run("edge", "repair") == 1
    assert "edge.domain is not set" in capsys.readouterr().err
