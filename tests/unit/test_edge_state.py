"""The edge dependency helpers: ``edge_needed``, ``edge_state`` in every state, and the ``edge.running`` check."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from stackhull.core import checks
from stackhull.core.checks import CheckResult
from stackhull.docker.controller import DockerUnavailable
from stackhull.lifecycle import edge, external_routes, health, records

TRAEFIK_MAIN = health.container_name("traefik", "main")


@pytest.fixture
def rt(life, monkeypatch):
    rt = life.build(web={})
    monkeypatch.setattr(edge, "_ports_held", lambda rt: None)  # the port probe is its own test below
    return rt


def ping(monkeypatch, answer):
    calls = []

    def fake(rt, name, port, path, host=None):
        calls.append((name, port, path))
        return answer

    monkeypatch.setattr(health, "http_get", fake)
    return calls


def traefik(rt, status="running"):
    rt.docker.add_container(TRAEFIK_MAIN, status=status)


def no_domain(rt):
    rt.settings = rt.settings.model_copy(update={"edge": rt.settings.edge.model_copy(update={"domain": None})})


def manifest(app_id="web"):
    return SimpleNamespace(id=app_id)


# -- edge_needed --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("exposure", "needed"), [("domain", True), ("lan", False), ("internal", False), (None, False)])
def test_only_a_domain_exposure_needs_the_edge(rt, exposure, needed):
    assert edge.edge_needed(rt, manifest(), exposure) is needed


def test_no_domain_and_traefik_itself_never_need_the_edge(rt):
    assert edge.edge_needed(rt, manifest("traefik"), "domain") is False
    no_domain(rt)
    assert edge.edge_needed(rt, manifest(), "domain") is False


# -- edge_state ---------------------------------------------------------------------------------------------------


def test_no_domain_reads_not_needed_and_probes_nothing(rt, monkeypatch):
    calls = ping(monkeypatch, (200, {}))
    no_domain(rt)
    found = edge.edge_state(rt)
    assert (found.state, found.action, found.ports_blocked) == ("not_needed", "none", False)
    assert calls == []


def test_absent_traefik_is_installed_first(rt):
    found = edge.edge_state(rt)
    assert (found.state, found.action) == ("absent", "install")
    assert found.reason == "Traefik is not installed"


def test_stopped_traefik_is_started(rt):
    traefik(rt, "exited")
    found = edge.edge_state(rt)
    assert (found.state, found.action, found.reason) == ("stopped", "start", "Traefik is stopped")


def test_running_traefik_that_answers_ping_is_running(rt, monkeypatch):
    calls = ping(monkeypatch, (200, {}))
    traefik(rt)
    found = edge.edge_state(rt)
    assert (found.state, found.action, found.reason) == ("running", "none", None)
    assert calls == [(TRAEFIK_MAIN, 8082, "/ping")]


@pytest.mark.parametrize(("answer", "words"), [(None, "does not answer"), ((503, {}), "answers 503")])
def test_running_traefik_without_a_ping_is_unhealthy(rt, monkeypatch, answer, words):
    ping(monkeypatch, answer)
    traefik(rt)
    found = edge.edge_state(rt)
    assert (found.state, found.action) == ("unhealthy", "repair")
    assert words in found.reason


def test_an_unreadable_daemon_is_unhealthy(rt, monkeypatch):
    def down(name, **kw):
        raise DockerUnavailable("socket gone")

    monkeypatch.setattr(rt.docker, "inspect_container", down)
    found = edge.edge_state(rt)
    assert (found.state, found.reason) == ("unhealthy", edge.DOCKER_UNREADABLE)


@pytest.mark.parametrize(("status", "state"), [(None, "absent"), ("exited", "stopped")])
def test_held_edge_ports_ask_for_a_repair_and_name_the_holder(rt, monkeypatch, status, state):
    if status:
        traefik(rt, status)
    monkeypatch.setattr(edge, "_ports_held", lambda rt: "443/tcp held by nginx")
    found = edge.edge_state(rt)
    assert (found.state, found.action, found.ports_blocked) == (state, "repair", True)
    assert "443/tcp held by nginx" in found.reason


def test_the_port_probe_reuses_the_privileged_ports_check(life, monkeypatch):
    from stackhull.net import preflight

    rt = life.build(web={})
    rt.check_context = "ctx"
    seen = []

    def fake(ctx, **kw):
        seen.append(ctx)
        return CheckResult("net.privileged_ports", "fail", "80/tcp held by caddy")

    monkeypatch.setattr(preflight, "check_privileged_ports", fake)
    assert edge._ports_held(rt) == "80/tcp held by caddy"
    assert seen == ["ctx"]
    monkeypatch.setattr(preflight, "check_privileged_ports", lambda ctx, **kw: CheckResult("x", "ok", "free"))
    assert edge._ports_held(rt) is None


def test_a_crashing_port_probe_never_blocks(life):
    rt = life.build(web={})  # its check_context is a bare object: the check crashes on it
    assert edge._ports_held(rt) is None


def test_the_preview_block_does_not_probe_when_the_edge_is_not_needed(rt, monkeypatch):
    calls = ping(monkeypatch, (200, {}))
    traefik(rt)
    assert edge.edge_block(rt, False) == {"needed": False, "state": "not_needed", "action": "none", "reason": None}
    assert calls == []
    assert edge.edge_block(rt, True) == {"needed": True, "state": "running", "action": "none", "reason": None}


# -- edge.running -------------------------------------------------------------------------------------------------


def run_check(rt):
    ctx = checks.CheckContext(rt.settings, rt.docker, rt.paths, 8800, rt.host, db=rt.db, registry=rt.registry)
    return edge.check_edge_running(ctx)


def on_domain(rt, app_id="web"):
    records.upsert_app(rt.db, app_id, options={}, exposure="domain", auth_mode="sso")
    records.mark_installed(rt.db, app_id, 1)


def test_the_check_is_ok_when_nothing_is_routed(rt):
    records.upsert_app(rt.db, "web", options={}, exposure="lan", auth_mode="sso")
    records.mark_installed(rt.db, "web", 1)
    res = run_check(rt)
    assert res.status == "ok" and "nothing is routed" in res.summary
    no_domain(rt)
    on_domain(rt)
    res = run_check(rt)
    assert res.status == "ok" and "edge.domain is not set" in res.summary


def test_the_check_fails_when_a_routed_app_has_no_traefik(rt):
    on_domain(rt)
    res = run_check(rt)
    assert res.status == "fail" and "Traefik is not installed" in res.summary
    assert "hull edge repair" in res.hint
    assert res.data["routed_apps"] == ["web"] and res.data["state"] == "absent"


def test_the_check_fails_for_an_external_route_and_an_unhealthy_traefik(rt, monkeypatch):
    external_routes.create_route(rt, "nas", "http://192.0.2.10:5000", trigger=False)
    ping(monkeypatch, None)
    traefik(rt)
    res = run_check(rt)
    assert res.status == "fail" and res.data["external_routes"] == 1 and res.data["state"] == "unhealthy"


def test_the_check_is_ok_when_traefik_answers(rt, monkeypatch):
    on_domain(rt)
    ping(monkeypatch, (200, {}))
    traefik(rt)
    assert run_check(rt).status == "ok"


@pytest.mark.parametrize("kind", ["edge.apply", "edge.reconcile", "edge.set_app", "edge.recover_move", "app.close_ports"])
def test_the_check_waits_out_an_edge_job_in_flight(rt, kind):
    on_domain(rt)
    rt.db.connection().execute(
        "INSERT INTO jobs (kind, params_json, status, actor, created_at, log_path) "
        "VALUES (?, '{}', 'running', 'system', '2026-01-01T00:00:00Z', 'x.log')", (kind,))  # fmt: skip
    res = run_check(rt)
    assert res.status == "ok" and res.data["state"] == "busy"


@pytest.mark.parametrize("status", ["queued", "running"])
def test_the_check_waits_out_any_job_holding_traefik(rt, status):
    on_domain(rt)
    rt.db.connection().execute(
        "INSERT INTO jobs (kind, app_id, params_json, status, actor, created_at, log_path) "
        "VALUES ('app.redeploy', 'traefik', '{}', ?, 'operator', '2026-01-01T00:00:00Z', 'x.log')",
        (status,))  # fmt: skip
    res = run_check(rt)
    assert res.status == "ok" and res.data["state"] == "busy"


def test_the_check_is_not_busy_for_an_unrelated_job(rt):
    on_domain(rt)
    rt.db.connection().execute(
        "INSERT INTO jobs (kind, app_id, params_json, status, actor, created_at, log_path) "
        "VALUES ('app.redeploy', 'web', '{}', 'running', 'operator', '2026-01-01T00:00:00Z', 'x.log')")  # fmt: skip
    res = run_check(rt)
    assert res.status == "fail" and res.data["state"] == "absent"


def test_the_check_is_registered_for_the_doctor_with_a_fix_link():
    reg = checks._REGISTRY["edge.running"]
    assert "doctor" in reg.phases and "install" not in reg.phases
    assert checks.fix_link("edge.running") == "/settings/domain"
