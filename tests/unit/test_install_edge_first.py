"""``app.install`` brings the edge up first for an app routed on the domain, or refuses before any write."""

from __future__ import annotations

from contextlib import contextmanager

import pytest
from _lifecycle_helpers import StubCtx

from stackhull.apps.registry import Registry
from stackhull.docker.controller import MANAGED_LABEL
from stackhull.lifecycle import edge, health, install, records, watchers
from stackhull.lifecycle.redeploy import LifecycleError
from stackhull.links import reconcile

TRAEFIK_MAIN = health.container_name("traefik", "main")
DOMAIN_APP = """
id: {id}
name: {id}
group: manage
manifest_version: 1
containers:
  main: {{ image: example.com/{id}, tag: "1", runs_as: image, web_port: 8080 }}
exposure: {{ default: domain, allowed: [lan, domain] }}
own_login: true
auth: {{ default: sso, allowed: [sso] }}
health: {{ tcp: {{ container: main, port: 8080 }} }}
requires: {requires}
"""
LAN_APP = """
id: {id}
name: {id}
group: manage
manifest_version: 1
containers:
  main: {{ image: example.com/{id}, tag: "1", runs_as: image, web_port: 8080 }}
exposure: {{ default: lan, allowed: [lan] }}
own_login: true
auth: {{ default: sso, allowed: [sso] }}
health: {{ tcp: {{ container: main, port: 8080 }} }}
requires: {requires}
"""


class RecCtx(StubCtx):
    """A stub job context that records each lock set as it is taken and released, and each step."""

    def __init__(self, runtime):
        super().__init__(runtime)
        self.events: list[tuple] = []

    def locked(self, *names):
        inner = super().locked(*names)
        events = self.events

        @contextmanager
        def wrap():
            with inner:
                events.append(("lock", tuple(sorted(names))))
                yield
                events.append(("unlock", tuple(sorted(names))))

        return wrap()

    def step(self, name):
        super().step(name)
        self.events.append(("step", name))


@pytest.fixture
def rt(life, tmp_path, monkeypatch):
    rt = life.build(web={})
    root = tmp_path / "apps"
    for app_id, requires in (("site", []), ("blog", ["site"])):
        (root / app_id).mkdir()
        (root / app_id / "app.yml").write_text(DOMAIN_APP.format(id=app_id, requires=requires), encoding="utf-8")
    (root / "zlan").mkdir()
    (root / "zlan" / "app.yml").write_text(LAN_APP.format(id="zlan", requires=[]), encoding="utf-8")
    rt.registry = Registry.load(root)
    monkeypatch.setattr(edge, "_ports_held", lambda rt: None)
    monkeypatch.setattr(edge, "trigger_apply", lambda rt, **kw: None)
    monkeypatch.setattr(reconcile, "on_app_installed", lambda ctx, app_id: None)
    monkeypatch.setattr(watchers, "after_change", lambda ctx, before=None: None)
    monkeypatch.setattr(health, "http_get", lambda rt, name, port, path, host=None:
                        (200, {}) if rt.docker.inspect_container(name) else None)  # fmt: skip
    return rt


@pytest.fixture
def seen(rt, monkeypatch):
    """Record the edge bring-up and the app install; the bring-up leaves a running Traefik behind."""
    out: list[tuple] = []

    def ensure(ctx):
        out.append(("ensure_traefik",))
        ctx.events.append(("ensure_traefik",))
        if rt.docker.inspect_container(TRAEFIK_MAIN) is None:
            rt.docker.add_container(TRAEFIK_MAIN, status="running")
        else:
            rt.docker.start_container(TRAEFIK_MAIN)
        return edge.EdgeResult()

    def fake_install(ctx, app_id, **kw):
        out.append(("install_app", app_id))
        ctx.events.append(("install_app", app_id))

    monkeypatch.setattr(edge, "ensure_traefik", ensure)
    monkeypatch.setattr(install, "install_app", fake_install)
    return out


def run(rt, app="site", **params):
    ctx = RecCtx(rt)
    install._install_job(ctx, {"app": app, **params})
    return ctx


def test_an_absent_edge_is_installed_first_under_its_own_locks(rt, seen):
    ctx = run(rt)
    assert seen == [("ensure_traefik",), ("install_app", "site")]
    edge_locks = ("app:traefik", "edge", "network")
    assert ctx.events == [
        ("lock", edge_locks), ("step", "install edge (Traefik)"),  # the state is read again under the edge locks
        ("ensure_traefik",), ("unlock", edge_locks),  # released before the app's locks
        ("lock", ("app:site", "network")), ("install_app", "site"), ("unlock", ("app:site", "network")),
    ]  # fmt: skip


def test_the_edge_lock_is_never_taken_under_an_app_lock(rt, seen):
    ctx = run(rt)
    held: set[str] = set()
    for ev in ctx.events:
        if ev[0] == "lock":
            assert "edge" not in ev[1] or not any(n.startswith("app:") and n != "app:traefik" for n in held)
            held |= set(ev[1])
        elif ev[0] == "unlock":
            held -= set(ev[1])


def test_a_stopped_edge_is_started_first(rt, seen):
    rt.docker.add_container(TRAEFIK_MAIN, status="exited", labels={MANAGED_LABEL: "true"})
    ctx = run(rt)
    assert seen == [("ensure_traefik",), ("install_app", "site")]
    assert any("starting it first" in line for line in ctx.lines)


def test_a_running_edge_adds_no_step(rt, seen):
    rt.docker.add_container(TRAEFIK_MAIN, status="running")
    ctx = run(rt)
    assert seen == [("install_app", "site")]
    assert "install edge (Traefik)" not in ctx.steps


def test_a_lan_install_never_touches_the_edge(rt, seen):
    ctx = run(rt, choices={"exposure": "lan"})
    assert seen == [("install_app", "site")] and ctx.steps == []


def test_a_domain_requirement_brings_the_edge_up_for_a_with_requires_install(rt, seen):
    run(rt, app="blog", with_requires=True, choices={"exposure": "lan"})
    assert seen[0] == ("ensure_traefik",)  # site, the requirement, lands on the domain


def test_missing_requirements_without_with_requires_leave_the_refusal_to_the_install(rt, seen):
    run(rt, app="blog", choices={"exposure": "lan"})
    assert seen == [("install_app", "blog")]


def test_an_installed_app_is_a_redeploy_and_never_waits_for_the_edge(rt, seen):
    records.upsert_app(rt.db, "site", options={}, exposure="domain", auth_mode="sso")
    records.mark_installed(rt.db, "site", 1)
    run(rt)
    assert seen == [("install_app", "site")]


def nothing_written(rt):
    assert records.get_app(rt.db, "site") is None
    assert not (rt.paths.stacks / "site").exists()


def test_an_unhealthy_edge_stops_the_install_before_anything_is_written(rt, seen, monkeypatch):
    rt.docker.add_container(TRAEFIK_MAIN, status="running")
    monkeypatch.setattr(health, "http_get", lambda *a, **kw: None)
    ctx = RecCtx(rt)
    with pytest.raises(LifecycleError, match="cannot come up: Traefik is running but its health check") as exc:
        install._install_job(ctx, {"app": "site"})
    assert "hull edge repair" in str(exc.value) and "on the LAN instead" in str(exc.value)
    edge_locks = ("app:traefik", "edge", "network")
    assert seen == [] and ctx.events == [("lock", edge_locks), ("unlock", edge_locks)]  # read again, no step run
    nothing_written(rt)


def test_held_edge_ports_stop_the_install_with_the_holder(rt, seen, monkeypatch):
    monkeypatch.setattr(edge, "_ports_held", lambda rt: "443/tcp held by nginx")
    with pytest.raises(LifecycleError, match="443/tcp held by nginx"):
        run(rt)
    assert seen == []
    nothing_written(rt)


def test_a_failed_bring_up_stops_the_install_with_its_reason(rt, seen, monkeypatch):
    def boom(ctx):
        raise LifecycleError("traefik: health check timed out")

    monkeypatch.setattr(edge, "ensure_traefik", boom)
    with pytest.raises(LifecycleError, match="cannot come up: traefik: health check timed out"):
        run(rt)
    assert seen == []
    nothing_written(rt)


def test_a_bring_up_that_leaves_traefik_down_stops_the_install(rt, seen, monkeypatch):
    monkeypatch.setattr(edge, "ensure_traefik", lambda ctx: edge.EdgeResult())  # nothing came up
    with pytest.raises(LifecycleError, match="Traefik is not installed"):
        run(rt)
    assert seen == []
    nothing_written(rt)


def test_traefik_itself_never_waits_for_the_edge(rt):
    assert install.edge_plan_needed(rt, "traefik", {"exposure": "domain"}) is False


class StackRunner:
    """A stub runner recording the ``app.install`` jobs a stack plan submits."""

    accepting = True

    def __init__(self):
        self.submitted: list[tuple[str, dict]] = []

    def submit(self, kind, params, *, app_id=None, actor):
        self.submitted.append((kind, dict(params)))
        return len(self.submitted)


def test_a_stack_install_runs_the_edge_step_before_its_first_routed_member(rt, seen):
    """A stack install is the same ``app.install`` jobs: the first routed member brings the edge up first."""
    from stackhull.lifecycle import setup_install

    runner = StackRunner()
    rt.runner = runner
    setup_install.start(rt, ["site", "zlan"], source=setup_install.stack_source("manage"))
    assert [(kind, params["app"]) for kind, params in runner.submitted] == [("app.install", "site")]
    ctx = RecCtx(rt)
    install._install_job(ctx, runner.submitted[0][1])
    assert seen == [("ensure_traefik",), ("install_app", "site")]
    assert "install edge (Traefik)" in ctx.steps


def test_a_stack_install_fails_the_routed_member_before_writing_and_continues_to_the_lan_member(rt, monkeypatch):
    """With the edge unavailable the routed member stops before any write (the real bring-up renders the edge
    files and leaves Traefik running) and the plan moves on to the LAN member."""
    from types import SimpleNamespace

    from stackhull.core.jobs import JobEvent
    from stackhull.lifecycle import setup_install

    runner = StackRunner()
    rt.runner = runner
    rt.bootstrap = SimpleNamespace(port=8800)
    installed: list[str] = []
    monkeypatch.setattr(install, "install_app", lambda ctx, app_id, **kw: installed.append(app_id))
    rt.docker.add_container(TRAEFIK_MAIN, status="exited", labels={MANAGED_LABEL: "true"})
    monkeypatch.setattr(edge, "start_app", lambda ctx, app_id: rt.docker.start_container(TRAEFIK_MAIN))
    monkeypatch.setattr(health, "http_get", lambda *a, **kw: None)  # Traefik started but /ping never answers
    setup_install.start(rt, ["site", "zlan"], source=setup_install.stack_source("manage"))
    assert [(kind, params["app"]) for kind, params in runner.submitted] == [("app.install", "site")]
    ctx = RecCtx(rt)
    with pytest.raises(LifecycleError, match="cannot come up: Traefik is running but its health check") as exc:
        install._install_job(ctx, runner.submitted[0][1])
    assert "install edge (Traefik)" in ctx.steps and installed == []
    assert records.get_app(rt.db, "site") is None and not (rt.paths.stacks / "site").exists()
    root = rt.paths.root / "traefik"
    assert (root / "static.yml").is_file() and (root / "dynamic").is_dir()
    assert rt.docker.inspect_container(TRAEFIK_MAIN)["State"]["Running"] is True
    error = f"LifecycleError: {exc.value}"
    setup_install.on_event(rt, JobEvent(1, "status", {"status": "failed", "error": error}))
    assert [(kind, params["app"]) for kind, params in runner.submitted] == [
        ("app.install", "site"), ("app.install", "zlan")]
    install._install_job(RecCtx(rt), runner.submitted[1][1])
    assert installed == ["zlan"]


def test_a_failure_after_the_edge_came_up_still_settles_the_edge(rt, monkeypatch):
    from types import SimpleNamespace

    applied, refreshed = [], []
    monkeypatch.setattr(edge, "trigger_apply", lambda rt, **kw: applied.append(rt))
    monkeypatch.setattr(watchers, "after_change", lambda ctx, before=None: refreshed.append(before))
    rt.bootstrap = SimpleNamespace(port=8800)
    rt.docker.add_container(TRAEFIK_MAIN, status="exited", labels={MANAGED_LABEL: "true"})
    monkeypatch.setattr(edge, "start_app", lambda ctx, app_id: ctx.runtime.docker.start_container(TRAEFIK_MAIN))
    monkeypatch.setattr(health, "http_get", lambda *a, **kw: None)  # Traefik started but /ping does not answer
    ctx = RecCtx(rt)
    with pytest.raises(LifecycleError, match="cannot come up: Traefik is running but its health check"):
        install._install_job(ctx, {"app": "site"})
    assert applied and len(refreshed) == 1
    root = rt.paths.root / "traefik"
    assert (root / "static.yml").is_file() and (root / "dynamic").is_dir()
    assert rt.docker.inspect_container(TRAEFIK_MAIN)["State"]["Running"] is True
    nothing_written(rt)


ONE_SHOT = '[{"name": "claim", "kind": "token", "harvest": "none", "env": "CLAIM_TOKEN", "one_shot": true}]'


def test_an_api_install_refused_for_the_edge_deletes_the_one_shot_input_it_stored(cli, tmp_path, monkeypatch):
    import json

    from _api_helpers import make_api

    api = make_api(cli, apps={"solo": {}})
    root = tmp_path / "routed"
    (root / "site").mkdir(parents=True)
    (root / "site" / "app.yml").write_text(DOMAIN_APP.format(id="site", requires=[]) + f"secrets: {ONE_SHOT}\n",
                                           encoding="utf-8")  # fmt: skip
    rt = api.rt
    rt.registry = Registry.load(root)
    rt.secrets.set("site.other", "kept", kind="token", owner_app="site")  # not a one-shot input of this request
    r = api.client().post("/api/apps/site/install", json={"secrets": {"claim": "synthetic-claim"}})
    assert r.status_code == 202, r.text
    assert rt.secrets.exists("site.claim")
    row = rt.db.connection().execute("SELECT params_json FROM jobs WHERE id = ?", (r.json()["job_id"],)).fetchone()
    params = json.loads(row["params_json"])
    assert params["one_shot"] == ["claim"] and "synthetic-claim" not in row["params_json"]
    assert set(params["one_shot_stamps"]) == {"claim"}  # value-free: the file identity, never the value
    rt.docker.add_container(TRAEFIK_MAIN, status="running")
    monkeypatch.setattr(edge, "_ports_held", lambda rt: None)
    monkeypatch.setattr(health, "http_get", lambda *a, **kw: None)  # Traefik runs but does not answer /ping
    ctx = RecCtx(rt)
    ctx.job_id = r.json()["job_id"]  # this job's own row is not "another install"
    with pytest.raises(LifecycleError, match="Nothing was installed"):
        install._install_job(ctx, params)
    assert not rt.secrets.exists("site.claim")
    assert rt.secrets.exists("site.other")
    assert any("deleted the one-shot input(s) claim" in line for line in ctx.lines)
    nothing_written(rt)


def test_a_refused_install_keeps_one_shot_inputs_while_another_install_of_the_app_is_queued(rt, tmp_path):
    root = tmp_path / "routed1"
    (root / "site").mkdir(parents=True)
    (root / "site" / "app.yml").write_text(DOMAIN_APP.format(id="site", requires=[]) + f"secrets: {ONE_SHOT}\n",
                                           encoding="utf-8")  # fmt: skip
    rt.registry = Registry.load(root)
    rt.secrets.set("site.claim", "v", kind="token", owner_app="site")
    ctx = RecCtx(rt)
    ctx.job_id = -5
    install._drop_one_shots(ctx, {"app": "site", "one_shot": ["claim"]})
    assert not rt.secrets.exists("site.claim")  # alone: the stored input is deleted
    rt.secrets.set("site.claim", "v2", kind="token", owner_app="site")
    rt.db.connection().execute(
        "INSERT INTO jobs (kind, params_json, app_id, actor, status, created_at, log_path) "
        "VALUES ('app.install', '{}', 'site', 'operator', 'queued', '2026-01-01T00:00:00Z', 'jobs/x.log')")
    install._drop_one_shots(ctx, {"app": "site", "one_shot": ["claim"]})
    assert rt.secrets.exists("site.claim")  # another install of the app may own the value now


def test_a_refused_install_keeps_a_one_shot_value_stored_after_its_own(rt, tmp_path):
    root = tmp_path / "routed2"
    (root / "site").mkdir(parents=True)
    (root / "site" / "app.yml").write_text(DOMAIN_APP.format(id="site", requires=[]) + f"secrets: {ONE_SHOT}\n",
                                           encoding="utf-8")  # fmt: skip
    rt.registry = Registry.load(root)
    mine = rt.secrets.set("site.claim", "synthetic-mine-1", kind="token", owner_app="site")
    theirs = rt.secrets.set("site.claim", "synthetic-their1", kind="token", owner_app="site")  # same length, before
    ctx = RecCtx(rt)  # the second request's job row exists: the queued-job guard cannot see it
    ctx.job_id = -5
    install._drop_one_shots(ctx, {"app": "site", "one_shot": ["claim"], "one_shot_stamps": {"claim": mine}})
    assert rt.secrets.get("site.claim").reveal() == "synthetic-their1"
    assert not any("deleted the one-shot" in line for line in ctx.lines)
    install._drop_one_shots(ctx, {"app": "site", "one_shot": ["claim"], "one_shot_stamps": {}})
    assert rt.secrets.exists("site.claim")  # stamps recorded but none for this name: never deleted blind
    install._drop_one_shots(ctx, {"app": "site", "one_shot": ["claim"], "one_shot_stamps": {"claim": theirs}})
    assert not rt.secrets.exists("site.claim")  # its own write is still deleted


def test_a_failed_bring_up_error_is_masked_and_clipped_in_the_refusal(rt, seen, monkeypatch):
    from stackhull.core import redaction

    redaction.register_secret_value("synthetic-bring-up-secret-value")

    def boom(ctx):
        raise RuntimeError("pull failed for https://user:pw@registry.example.com/x with synthetic-bring-up-secret-value\n"
                           + "y" * 2000)  # fmt: skip

    monkeypatch.setattr(edge, "ensure_traefik", boom)
    with pytest.raises(LifecycleError) as caught:
        run(rt)
    msg = str(caught.value)
    assert "synthetic-bring-up-secret-value" not in msg and "user:pw" not in msg and "\n" not in msg
    assert "pull failed" in msg and "…" in msg and len(msg) < 600
    assert seen == []
    nothing_written(rt)


def test_a_cleanup_failure_keeps_the_edge_refusal(rt, seen, monkeypatch):
    monkeypatch.setattr(install, "_edge_first",
                        lambda ctx, p: (_ for _ in ()).throw(LifecycleError("edge refused")))  # fmt: skip

    def boom(ctx, p):
        raise OSError("vault unavailable")

    monkeypatch.setattr(install, "_drop_one_shots", boom)
    with pytest.raises(LifecycleError, match="edge refused"):
        install._install_job(RecCtx(rt), {"app": "site", "one_shot": ["claim"]})


def test_a_refused_install_deletes_only_inputs_the_manifest_declares_one_shot(rt, seen, monkeypatch):
    rt.docker.add_container(TRAEFIK_MAIN, status="running")
    monkeypatch.setattr(health, "http_get", lambda *a, **kw: None)
    rt.secrets.set("site.claim", "v", kind="token", owner_app="site")
    with pytest.raises(LifecycleError):
        run(rt, one_shot=["claim"])  # the test manifest declares no one-shot input: nothing is deleted
    assert rt.secrets.exists("site.claim")


def flaky_ping(monkeypatch, misses):
    """/ping does not answer for the first ``misses`` probes, then answers 200."""
    calls = []

    def get(rt, name, port, path, host=None):
        calls.append(name)
        return None if len(calls) <= misses else (200, {})

    monkeypatch.setattr(health, "http_get", get)
    return calls


def test_an_install_waits_for_a_traefik_an_edge_job_is_restarting(rt, seen, monkeypatch):
    rt.docker.add_container(TRAEFIK_MAIN, status="running")
    calls = flaky_ping(monkeypatch, 3)  # the read before the locks, then two more under them
    monkeypatch.setattr(edge, "_edge_busy", lambda db: True)
    monkeypatch.setattr(install, "EDGE_SETTLE_POLL", 0)
    ctx = run(rt)
    assert seen == [("install_app", "site")] and len(calls) == 4
    assert "install edge (Traefik)" not in ctx.steps
    edge_locks = ("app:traefik", "edge", "network")
    assert ctx.events[:2] == [("lock", edge_locks), ("unlock", edge_locks)]  # settled under the edge locks only


def test_an_edge_that_came_back_while_the_install_waited_for_the_locks_is_used(rt, seen, monkeypatch):
    rt.docker.add_container(TRAEFIK_MAIN, status="running")
    flaky_ping(monkeypatch, 1)  # unhealthy when first read; the edge job holding the locks restarted it
    ctx = run(rt)
    assert seen == [("install_app", "site")] and "install edge (Traefik)" not in ctx.steps


def test_a_busy_edge_that_never_answers_is_still_refused_after_the_wait(rt, seen, monkeypatch):
    rt.docker.add_container(TRAEFIK_MAIN, status="running")
    calls = flaky_ping(monkeypatch, 10**6)
    monkeypatch.setattr(edge, "_edge_busy", lambda db: True)
    monkeypatch.setattr(install, "EDGE_SETTLE_POLL", 0)
    monkeypatch.setattr(install, "EDGE_SETTLE_SECONDS", 0.05)
    with pytest.raises(LifecycleError, match="cannot come up: Traefik is running but its health check"):
        run(rt)
    assert seen == [] and len(calls) > 2
    nothing_written(rt)


def test_an_idle_unhealthy_edge_is_refused_without_waiting(rt, seen, monkeypatch):
    rt.docker.add_container(TRAEFIK_MAIN, status="running")
    calls = flaky_ping(monkeypatch, 10**6)
    monkeypatch.setattr(install, "EDGE_SETTLE_SECONDS", 3600)  # would hang if it waited
    with pytest.raises(LifecycleError, match="cannot come up"):
        run(rt)
    assert len(calls) == 2  # once before the locks, once under them
