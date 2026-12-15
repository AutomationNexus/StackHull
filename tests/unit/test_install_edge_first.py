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
        ("step", "install edge (Traefik)"),
        ("lock", edge_locks), ("ensure_traefik",), ("unlock", edge_locks),  # released before the app's locks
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
    assert seen == [] and ctx.events == []  # no lock taken, no step run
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


def test_stack_installs_go_through_the_same_job():
    """A stack install submits one ordinary ``app.install`` job per member, so the edge step covers it."""
    import inspect

    from stackhull.lifecycle import setup_install

    assert setup_install.KIND == "app.install"
    assert "runner.submit(KIND" in inspect.getsource(setup_install)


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
