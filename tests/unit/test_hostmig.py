"""The one-time host rename: planning, the journal, its ordering and its resume."""

from __future__ import annotations

import contextlib
import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from _lifecycle_helpers import cut_off_rollback

from stackhull.core import hostmig, naming
from stackhull.core.db import Database
from stackhull.core.paths import StatePaths
from stackhull.core.settings import EdgeSettings, NetworkSettings, Settings
from stackhull.docker.controller import LEGACY_MANAGED_LABEL, MANAGED_LABEL, UnmanagedRefused
from stackhull.docker.fake import FakeDocker


class Runner:
    """Record the jobs the startup path submits; startup must never run the pass inline."""

    def __init__(self, failure: Exception | None = None) -> None:
        self.submitted: list[tuple[str, dict[str, Any]]] = []
        self.inline: list[tuple[str, dict[str, Any]]] = []
        self.failure = failure

    def submit(self, kind: str, params: dict[str, Any], *, app_id: str | None = None,
               actor: str | None = None) -> int:  # fmt: skip
        if self.failure is not None:
            raise self.failure
        self.submitted.append((kind, params))
        return 1

    def run_inline(self, kind: str, params: dict[str, Any], actor: str | None = None) -> None:
        self.inline.append((kind, params))


class RT:
    """The minimal runtime the executor reads."""

    def __init__(self, docker: Any, paths: StatePaths, db: Any, settings: Settings | None = None) -> None:
        self.docker = docker
        self.paths = paths
        self.db = db
        self.settings = settings or Settings()
        self.runner = Runner()


class LockedCtx:
    """A job context that records the scopes the body takes."""

    def __init__(self) -> None:
        self.scopes: list[list[str]] = []

    def log(self, message: str) -> None:
        pass

    @contextlib.contextmanager
    def locked(self, *names: str):
        self.scopes.append(list(names))
        yield


class RecordingOps:
    """Record actions; optionally fail one to simulate a crash between steps."""

    def __init__(self, fail_on: str | None = None, problems: list[str] | None = None) -> None:
        self.ran: list[str] = []
        self.fail_on = fail_on
        self.problems = problems or []

    def run(self, action: hostmig.Action) -> None:
        if action.id == self.fail_on:
            raise RuntimeError("simulated crash")
        self.ran.append(action.id)

    def verify(self, plan: hostmig.Plan, baseline: dict[str, int]) -> list[str]:
        return self.problems


class ConvergingOps(RecordingOps):
    """Remove the old Docker objects and deploy the apps so a second plan is empty."""

    def __init__(self, docker: FakeDocker) -> None:
        super().__init__()
        self.docker = docker

    def run(self, action: hostmig.Action) -> None:
        super().run(action)
        if action.kind == hostmig.KIND_REMOVE:
            self._drop_project(action.key.split(":", 1)[1])
        elif action.kind == hostmig.KIND_NETREMOVE:
            try:
                self.docker.network_remove(action.key)
            except UnmanagedRefused:
                self.docker.v1_network_remove(action.key)
        elif action.kind in (hostmig.KIND_APP, hostmig.KIND_VPN):
            project = naming.project(action.key)
            self.docker.add_container(project, project=project, labels={MANAGED_LABEL: "true"})

    def _drop_project(self, project: str) -> None:
        for container in self.docker.list_containers(
            {hostmig.PROJECT_LABEL: project}, all=True
        ):
            self.docker.remove_container(container.name, force=True)


@pytest.fixture
def paths(tmp_path: Path) -> StatePaths:
    root = tmp_path / "state"
    root.mkdir()
    return StatePaths(root)


@pytest.fixture
def db(paths: StatePaths) -> Any:
    database = Database(paths.root / naming.DB_FILE)
    database.migrate()
    yield database
    database.close()


def _install(database: Any, *apps: str) -> None:
    for app in apps:
        database.connection().execute(
            "INSERT OR IGNORE INTO apps(id, installed, created_at, updated_at) VALUES (?,1,'x','x')",
            (app,),
        )


def _stack_network(database: Any, stack: str, network: str) -> None:
    database.connection().execute(
        "INSERT INTO stack_networks(stack, network, v4_subnet, v4_gateway, created_at) "
        "VALUES (?,?,'10.0.0.0/24','10.0.0.1','x')",
        (stack, network),
    )


def _old_host(paths: StatePaths, db: Any, *, apps: tuple[str, ...] = ("sonarr",)) -> FakeDocker:
    docker = FakeDocker()
    docker.add_container("cognitivesystems", project="cognitivesystems")
    for app in apps:
        docker.add_container(
            f"{naming.OLD_TAG}-{app}", project=f"{naming.OLD_TAG}-{app}",
            labels={MANAGED_LABEL: "true"},
        )  # fmt: skip
    docker.add_network(hostmig.OLD_PACKAGE, labels={MANAGED_LABEL: "true"})
    for app in apps:
        docker.add_network(f"{naming.OLD_TAG}-{app}", labels={MANAGED_LABEL: "true"})
    _install(db, *apps)
    for app in apps:
        _stack_network(db, app, f"{naming.OLD_TAG}-{app}")
    return docker


def _old_settings(panel: str = naming.OLD_TAG) -> Settings:
    return Settings(
        network=NetworkSettings(name=hostmig.OLD_PACKAGE),
        edge=EdgeSettings(panel_host=panel),
    )


def test_retired_path_keeps_the_directory() -> None:
    from stackhull.links import observe

    assert observe.retired_path("scrape/hull-daemon.yml") == "scrape/cs-daemon.yml"
    assert observe.retired_path("datasources/hull-prometheus.yml") == "datasources/cs-prometheus.yml"


def test_a_clean_host_plans_nothing(paths: StatePaths, tmp_path: Path) -> None:
    plan = hostmig.plan_host(FakeDocker(), paths, Settings(), None, bin_dir=tmp_path / "bin")
    assert plan.actions == ()
    assert plan.summary() == "no pre-rename objects found"


def test_the_cli_report_plans_through_the_read_only_wrapper(paths: StatePaths, db: Any) -> None:
    from stackhull.migrate.readonly import ReadOnlyDocker

    docker = _old_host(paths, db)
    plan = hostmig.plan_host(
        ReadOnlyDocker(docker), paths, _old_settings(), db, bin_dir=paths.root / "bin"
    )
    assert plan.actions  # the wrapper exposes every read the report needs (compose_ls included)


def test_a_mixed_host_plans_the_ordered_work(paths: StatePaths, db: Any) -> None:
    docker = _old_host(paths, db)
    qbit = paths.stacks / "qbittorrent" / "files" / "webhooks.env"
    qbit.parent.mkdir(parents=True)
    qbit.write_text(f"{naming.OLD_ENV_PREFIX}SINK_ALPHA_KEY='value'\n", encoding="utf-8")
    grafana = paths.stacks / "grafana" / "files"
    (grafana / "dashboards" / "cs").mkdir(parents=True)
    (grafana / "dashboards" / "cs.yml").write_text("apiVersion: 1\n", encoding="utf-8")
    (grafana / "dashboards" / "cs" / "cs-overview.json").write_text("{}\n", encoding="utf-8")
    prom = paths.stacks / "prometheus" / "files" / "scrape"
    prom.mkdir(parents=True)
    (prom / "cs-daemon.yml").write_text("scrape_configs: []\n", encoding="utf-8")
    plan = hostmig.plan_host(docker, paths, _old_settings(), db, bin_dir=paths.root / "bin")
    kinds = [a.kind for a in plan.actions]
    assert hostmig.KIND_NETWORK in kinds
    assert hostmig.KIND_APP in kinds
    assert hostmig.KIND_DOCKERAPI in kinds
    assert hostmig.KIND_QBIT in kinds
    assert kinds.count(hostmig.KIND_FILE) == 3
    assert kinds.index(hostmig.KIND_QBIT) < kinds.index(hostmig.KIND_APP)  # before the hook rewrites the file
    assert hostmig.KIND_EDGE in kinds and hostmig.KIND_LINKS in kinds and hostmig.KIND_DNS in kinds
    setting_keys = {a.key for a in plan.actions if a.kind == hostmig.KIND_SETTING}
    assert {"network.name", "stack_networks"} <= setting_keys
    removed_nets = {a.key for a in plan.actions if a.kind == hostmig.KIND_NETREMOVE}
    assert hostmig.OLD_PACKAGE in removed_nets
    assert f"{naming.OLD_TAG}-sonarr" in removed_nets
    assert plan.blocked == ()


def _last(kinds: list[str], kind: str) -> int:
    return max(i for i, k in enumerate(kinds) if k == kind)


def _first(kinds: list[str], kind: str) -> int:
    return min(i for i, k in enumerate(kinds) if k == kind)


def test_every_old_object_goes_before_the_same_subnet_is_reused(paths: StatePaths, db: Any) -> None:
    # Old and new names carry the same subnets, so a container still attached to an old network
    # blocks that network's removal, and a network not yet removed clashes with the new one.
    docker = _old_host(paths, db)
    plan = hostmig.plan_host(docker, paths, _old_settings(), db, bin_dir=paths.root / "bin")
    kinds = [a.kind for a in plan.actions]
    assert _last(kinds, hostmig.KIND_REMOVE) < _first(kinds, hostmig.KIND_NETREMOVE)
    assert _last(kinds, hostmig.KIND_NETREMOVE) < _first(kinds, hostmig.KIND_NETWORK)
    assert _last(kinds, hostmig.KIND_NETWORK) < _first(kinds, hostmig.KIND_APP)
    assert {a.key for a in plan.actions if a.kind == hostmig.KIND_REMOVE} == {
        "project:cs-sonarr"
    }


def test_a_half_migrated_host_creates_the_network_before_its_apps(paths: StatePaths, db: Any) -> None:
    # An interrupted run may already have rewritten the stored names while the old objects live.
    docker = _old_host(paths, db)
    settings = Settings(network=NetworkSettings(name=naming.PACKAGE))
    plan = hostmig.plan_host(docker, paths, settings, db, bin_dir=paths.root / "bin")
    network = [a for a in plan.actions if a.kind == hostmig.KIND_NETWORK]
    assert [a.key for a in network] == [naming.PACKAGE]
    removed = {a.key for a in plan.actions if a.kind == hostmig.KIND_NETREMOVE}
    assert hostmig.OLD_PACKAGE in removed  # the stored name is no longer a reliable hint
    kinds = [a.kind for a in plan.actions]
    assert _last(kinds, hostmig.KIND_NETREMOVE) < _first(kinds, hostmig.KIND_NETWORK)
    assert _last(kinds, hostmig.KIND_NETWORK) < _first(kinds, hostmig.KIND_APP)


def test_the_shared_vpn_is_recreated_before_its_members(paths: StatePaths, db: Any) -> None:
    docker = _old_host(paths, db, apps=("vpn", "sonarr"))
    plan = hostmig.plan_host(docker, paths, _old_settings(), db, bin_dir=paths.root / "bin")
    kinds = [a.kind for a in plan.actions]
    assert kinds.index(hostmig.KIND_VPN) < kinds.index(hostmig.KIND_APP)
    assert kinds.index(hostmig.KIND_VPN) < kinds.index(hostmig.KIND_DOCKERAPI)


def test_a_resumed_host_finds_old_networks_its_rewritten_rows_no_longer_name(
    paths: StatePaths, db: Any,
) -> None:  # fmt: skip
    # The settings rewrite replaces cs-* rows with hull-* before the networks are touched; the
    # networks themselves keep the old spelling, so the plan must recover it from the stored names.
    docker = FakeDocker()
    docker.add_network(f"{naming.OLD_TAG}-arr", labels={LEGACY_MANAGED_LABEL: "true"})
    docker.add_network(hostmig.OLD_PACKAGE, labels={hostmig.PROJECT_LABEL: hostmig.OLD_PACKAGE})
    _stack_network(db, "arr", f"{naming.TAG}-arr")
    settings = Settings(network=NetworkSettings(name=naming.PACKAGE))
    plan = hostmig.plan_host(docker, paths, settings, db, bin_dir=paths.root / "bin")
    removed = {a.key for a in plan.actions if a.kind == hostmig.KIND_NETREMOVE}
    assert removed == {f"{naming.OLD_TAG}-arr", hostmig.OLD_PACKAGE}
    network = [a for a in plan.actions if a.kind == hostmig.KIND_NETWORK]
    assert [a.key for a in network] == [naming.PACKAGE] and not network[0].blocked


def test_an_app_left_down_by_an_interrupted_pass_is_deployed_again(paths: StatePaths, db: Any) -> None:
    # The pass may have removed the old project before deploying the new one; the old project
    # list is then empty while the journal and the stored app state still record the work.
    journal = hostmig.Journal(
        hostmig.journal_path(paths), {"schema": hostmig.JOURNAL_SCHEMA, "steps": {}}
    )
    journal.set("remove:project:cs-sonarr", "done", "removed")
    journal.set("network:stackhull", "blocked", "create", "failed earlier")
    _install(db, "sonarr")
    plan = hostmig.plan_host(FakeDocker(), paths, Settings(), db, bin_dir=paths.root / "bin")
    assert [a.key for a in plan.actions if a.kind == hostmig.KIND_APP] == ["sonarr"]


def test_a_second_interruption_still_creates_the_default_network(
    paths: StatePaths, db: Any,
) -> None:  # fmt: skip
    # A pass that removed every old network and then died before creating the new one leaves no old
    # object for the planner to see; the unfinished journal alone must keep the creation in the plan,
    # or every compose render would resume against a network that does not exist.
    journal = hostmig.Journal(
        hostmig.journal_path(paths), {"schema": hostmig.JOURNAL_SCHEMA, "steps": {}}
    )
    journal.set("netremove:cs-arr", "done", "removed")
    journal.set("network:stackhull", "blocked", "create", "failed earlier")
    _install(db, "sonarr")
    plan = hostmig.plan_host(FakeDocker(), paths, Settings(), db, bin_dir=paths.root / "bin")
    network = [a for a in plan.actions if a.kind == hostmig.KIND_NETWORK]
    assert [a.key for a in network] == [naming.PACKAGE] and not network[0].blocked


def test_a_renamed_host_missing_an_app_project_does_not_start_a_migration(
    paths: StatePaths, db: Any,
) -> None:  # fmt: skip
    # Deriving deploys from stored state is only right while a rename is under way; on have-not
    # hosts a missing project must not pin the journal (and the stack reconcile) open forever.
    _install(db, "sonarr")
    plan = hostmig.plan_host(FakeDocker(), paths, Settings(), db, bin_dir=paths.root / "bin")
    assert plan.actions == ()


def test_every_app_recreate_takes_its_locks(paths: StatePaths, db: Any, monkeypatch) -> None:
    from stackhull.lifecycle import redeploy

    seen: dict[str, str] = {}
    monkeypatch.setattr(redeploy, "redeploy_app", lambda ctx, app, **kw: seen.setdefault("app", app))
    ctx = LockedCtx()
    ops = hostmig.LiveOps(RT(FakeDocker(), paths, db), ctx)
    ops._do_app(hostmig.Action(hostmig.KIND_APP, "sonarr", "deploy"))
    assert seen == {"app": "sonarr"}
    assert ctx.scopes == [hostmig._redeploy_locks("sonarr", ops.rt)]
    assert {"network", "app:sonarr"} <= set(ctx.scopes[0])


def test_the_edge_step_takes_the_locks_a_traefik_recreate_asserts(
    paths: StatePaths, db: Any, monkeypatch,
) -> None:  # fmt: skip
    from stackhull.lifecycle import edge

    applied: list[bool] = []
    monkeypatch.setattr(edge, "apply_edge", lambda ctx: applied.append(True))
    ctx = LockedCtx()
    ops = hostmig.LiveOps(RT(FakeDocker(), paths, db), ctx)
    ops._do_edge(hostmig.Action(hostmig.KIND_EDGE, "edge", "re-render Traefik and apply it"))
    assert applied == [True]
    assert ctx.scopes == [["network", "edge", f"app:{edge.TRAEFIK}"]]


def test_an_app_already_deployed_onto_the_new_networks_is_not_deployed_twice(
    paths: StatePaths, db: Any,
) -> None:  # fmt: skip
    docker = FakeDocker()
    docker.add_container("hull-sonarr", project="hull-sonarr", labels={MANAGED_LABEL: "true"})
    _install(db, "sonarr")
    plan = hostmig.plan_host(docker, paths, Settings(), db, bin_dir=paths.root / "bin")
    assert [a for a in plan.actions if a.kind == hostmig.KIND_APP] == []


def test_an_old_vpn_sidecar_network_is_removed_before_its_subnet_is_reused(
    paths: StatePaths, db: Any,
) -> None:  # fmt: skip
    docker = FakeDocker()
    docker.add_network(f"{naming.OLD_TAG}-sonarr-vpn", labels={LEGACY_MANAGED_LABEL: "true"})
    _install(db, "sonarr")
    plan = hostmig.plan_host(docker, paths, Settings(), db, bin_dir=paths.root / "bin")
    assert {a.key for a in plan.actions if a.kind == hostmig.KIND_NETREMOVE} == {
        f"{naming.OLD_TAG}-sonarr-vpn"
    }


def test_the_adopted_v1_network_is_removed_with_its_own_guard(paths: StatePaths, db: Any) -> None:
    docker = FakeDocker()
    docker.add_network(hostmig.OLD_PACKAGE, labels={hostmig.PROJECT_LABEL: hostmig.OLD_PACKAGE})
    ops = hostmig.LiveOps(RT(docker, paths, db), None)
    ops._do_netremove(hostmig.Action(hostmig.KIND_NETREMOVE, hostmig.OLD_PACKAGE, "remove"))
    assert docker.network_inspect(hostmig.OLD_PACKAGE) is None


def test_an_unmanaged_foreign_network_blocks_the_new_one(paths: StatePaths, db: Any) -> None:
    docker = FakeDocker()
    docker.add_network(hostmig.OLD_PACKAGE, labels={})
    plan = hostmig.plan_host(docker, paths, Settings(), db, bin_dir=paths.root / "bin")
    report = [a for a in plan.actions if a.kind == hostmig.KIND_REPORT and a.key.startswith("net:")]
    assert [a.key for a in report] == [f"net:{hostmig.OLD_PACKAGE}"]
    network = [a for a in plan.actions if a.kind == hostmig.KIND_NETWORK]
    assert network and network[0].blocked and hostmig.OLD_PACKAGE in (network[0].blocked or "")


def test_the_panel_host_is_written_before_the_edge_reads_it(paths: StatePaths, db: Any) -> None:
    plan = hostmig.plan_host(
        _old_host(paths, db), paths, _old_settings(), db,
        bin_dir=paths.root / "bin", resolve=lambda host: True,
    )  # fmt: skip
    kinds = [a.kind for a in plan.actions]
    assert _first(kinds, hostmig.KIND_PANEL) < _first(kinds, hostmig.KIND_EDGE)


def test_an_unfinished_journal_on_a_clean_host_must_pass_verification(paths: StatePaths, db: Any) -> None:
    journal = hostmig.Journal(
        hostmig.journal_path(paths), {"schema": hostmig.JOURNAL_SCHEMA, "steps": {}}
    )
    journal.set("app:sonarr", "done", "deployed")
    with pytest.raises(hostmig.HostMigrationError, match="verification failed"):
        hostmig.execute(RT(FakeDocker(), paths, db), ops=RecordingOps(problems=["sonarr is down"]))
    assert hostmig.journal_path(paths).exists()


def test_startup_verifies_an_unfinished_journal_instead_of_dropping_it(
    paths: StatePaths, db: Any,
) -> None:  # fmt: skip
    journal = hostmig.Journal(
        hostmig.journal_path(paths), {"schema": hostmig.JOURNAL_SCHEMA, "steps": {}}
    )
    journal.set("app:sonarr", "pending", "deployed")
    rt = RT(FakeDocker(), paths, db)
    hostmig.start_host_migration(rt)
    assert [kind for kind, _ in rt.runner.submitted] == [hostmig.KIND]
    assert rt.runner.inline == []


def test_startup_queues_the_pass_instead_of_holding_the_startup(paths: StatePaths, db: Any) -> None:
    # Inline, the pass holds application startup for its whole run and the self-update health
    # gate rolls the new version back; the job must be queued for the worker pool instead.
    settings = Settings(network=NetworkSettings(name=hostmig.OLD_PACKAGE))
    rt = RT(_old_host(paths, db), paths, db, settings)
    assert hostmig.start_host_migration(rt) is True  # later startup hooks must wait for the pass
    assert [kind for kind, _ in rt.runner.submitted] == [hostmig.KIND]
    assert rt.runner.submitted[0][1] == {"source": "startup"}
    assert rt.runner.inline == []


def test_the_pending_marker_exists_before_the_pass_is_queued(paths: StatePaths, db: Any) -> None:
    # A job that reads migration_pending between the submit and the pass start must see the
    # journal, or it races the pass with the old networks still in place.
    settings = Settings(network=NetworkSettings(name=hostmig.OLD_PACKAGE))
    rt = RT(_old_host(paths, db), paths, db, settings)
    seen: list[bool] = []
    submit = rt.runner.submit

    def spy(kind, params, *, app_id=None, actor=None):
        seen.append(hostmig.migration_pending(paths))
        return submit(kind, params, app_id=app_id, actor=actor)  # fmt: skip

    rt.runner.submit = spy
    hostmig.start_host_migration(rt)
    assert seen == [True]


def test_a_busy_runner_still_holds_the_startup_back(paths: StatePaths, db: Any) -> None:
    from stackhull.core.jobs import JobConflict

    settings = Settings(network=NetworkSettings(name=hostmig.OLD_PACKAGE))
    rt = RT(_old_host(paths, db), paths, db, settings)
    rt.runner = Runner(failure=JobConflict(f"a {hostmig.KIND} job is already queued or running"))
    # a pass is already queued or running: it still owns the host until its journal is gone
    assert hostmig.start_host_migration(rt) is True


def test_a_broken_runner_never_fails_the_start(paths: StatePaths, db: Any) -> None:
    settings = Settings(network=NetworkSettings(name=hostmig.OLD_PACKAGE))
    rt = RT(_old_host(paths, db), paths, db, settings)
    rt.runner = Runner(failure=RuntimeError("the job database is gone"))
    assert hostmig.start_host_migration(rt) is False  # no pass queued, so nothing waits for one
    assert hostmig.migration_pending(paths)  # the journal retries the pass on the next boot


def test_the_deferred_startup_hooks_run_when_the_pass_ends(
    paths: StatePaths, db: Any, monkeypatch,
) -> None:  # fmt: skip
    ran: list[str] = []
    monkeypatch.setattr(hostmig, "_DEFERRED", [])
    monkeypatch.setattr(hostmig, "execute", lambda rt, ctx=None: None)

    def broken(rt):
        raise RuntimeError("hook exploded")

    hostmig.defer_startup([lambda rt: ran.append("one"), broken, lambda rt: ran.append("two")])
    rt = RT(FakeDocker(), paths, db)
    hostmig._job(SimpleNamespace(runtime=rt, log=lambda message: None), {"source": "startup"})
    assert ran == ["one", "two"]  # in order, and a failing hook never stops the next
    assert hostmig._DEFERRED == []


def test_the_edge_and_links_jobs_stand_down_while_the_rename_is_pending(paths: StatePaths) -> None:
    # Both rewrite what the pass rewrites (the rendered edge, the managed link refs); a job that
    # ran mid-pass would fight it, so they no-op and the pass or the next tick catches up.
    from stackhull.certs import swap
    from stackhull.lifecycle import edge
    from stackhull.lifecycle import shared_vpn
    from stackhull.links import reconcile as links

    journal = hostmig.Journal(
        hostmig.journal_path(paths), {"schema": hostmig.JOURNAL_SCHEMA, "steps": {}}
    )
    journal.set("app:sonarr", "pending", "deployed")
    logs: list[str] = []
    ctx = SimpleNamespace(runtime=SimpleNamespace(paths=paths), log=logs.append)
    assert edge._apply_job(ctx, {}) == edge.EdgeResult()
    assert edge._reconcile_job(ctx, {}) == edge.EdgeResult()
    assert links._job(ctx, {}) is None
    assert shared_vpn._boot_check_job(ctx, {}) == {"fixed": [], "stopped": []}
    with pytest.raises(swap.SwapError):  # a cert swap fails clean and retries, it never half-applies
        swap.run(ctx, "default", b"", b"")
    assert all("host rename" in message for message in logs) and len(logs) == 4


def test_an_undeferred_hook_is_not_drained_with_the_pass(monkeypatch) -> None:
    # The lifespan defers before the submit and takes the deferral back when no pass was queued;
    # only the hooks still held run with the pass.
    monkeypatch.setattr(hostmig, "_DEFERRED", [])
    ran: list[str] = []
    first = lambda rt: ran.append("first")  # noqa: E731 - a hook is a lambda here on purpose
    second = lambda rt: ran.append("second")  # noqa: E731
    hostmig.defer_startup([first, second])
    hostmig.undefer_startup([first])
    hostmig._run_deferred(SimpleNamespace())
    assert ran == ["second"]


def test_two_databases_block_the_start(paths: StatePaths, db: Any) -> None:
    (paths.root / naming.OLD_DB_FILE).write_bytes(b"")
    plan = hostmig.plan_host(FakeDocker(), paths, Settings(), db, bin_dir=paths.root / "bin")
    assert any(a.blocked and a.kind == hostmig.KIND_STATE for a in plan.actions)


def test_an_unknown_database_blocks_the_start(paths: StatePaths, db: Any) -> None:
    (paths.root / "other.db").write_bytes(b"")
    plan = hostmig.plan_host(FakeDocker(), paths, Settings(), db, bin_dir=paths.root / "bin")
    state = [a for a in plan.actions if a.kind == hostmig.KIND_STATE]
    assert state and "other.db" in state[0].detail


def test_a_custom_network_name_blocks_the_start(paths: StatePaths, db: Any) -> None:
    settings = Settings(network=NetworkSettings(name=f"{naming.OLD_TAG}-private"))
    plan = hostmig.plan_host(FakeDocker(), paths, settings, db, bin_dir=paths.root / "bin")
    assert any(a.blocked and a.key == "network.name" for a in plan.actions)


@pytest.mark.parametrize("panel", [naming.OLD_TAG, hostmig.OLD_PACKAGE])
def test_every_pre_rename_panel_host_default_is_migrated(panel: str, paths: StatePaths, db: Any) -> None:
    plan = hostmig.plan_host(
        FakeDocker(), paths, _old_settings(panel), db, bin_dir=paths.root / "bin",
        resolve=lambda host: True,
    )  # fmt: skip
    panels = [a for a in plan.actions if a.kind == hostmig.KIND_PANEL]
    assert [a.key for a in panels] == ["panel_host"] and not panels[0].blocked


def test_an_unresolvable_panel_host_is_reported_not_changed(paths: StatePaths, db: Any) -> None:
    plan = hostmig.plan_host(
        FakeDocker(), paths, _old_settings(), db, bin_dir=paths.root / "bin",
        resolve=lambda host: False,
    )  # fmt: skip
    assert plan.blocked == ()
    assert any(a.kind == hostmig.KIND_REPORT and a.key == "panel_host" for a in plan.actions)


def test_a_custom_panel_host_with_the_old_tag_blocks_the_start(paths: StatePaths, db: Any) -> None:
    settings = Settings(edge=EdgeSettings(panel_host=f"{naming.OLD_TAG}-panel.example.com"))
    plan = hostmig.plan_host(FakeDocker(), paths, settings, db, bin_dir=paths.root / "bin")
    assert any(a.blocked and a.kind == hostmig.KIND_PANEL for a in plan.actions)


def test_the_journal_refuses_an_unknown_schema_and_a_newer_release(tmp_path: Path) -> None:
    path = tmp_path / "host-rename.json"
    path.write_text(json.dumps({"schema": 99, "steps": {}}), encoding="utf-8")
    with pytest.raises(hostmig.HostMigrationError, match="another release"):
        hostmig.Journal.load(path)
    path.write_text(
        json.dumps({"schema": 1, "release": "99.0", "steps": {}}), encoding="utf-8"
    )
    with pytest.raises(hostmig.HostMigrationError, match="newer"):
        hostmig.Journal.load(path)


def test_a_crash_between_steps_resumes_at_the_next_action(paths: StatePaths, db: Any) -> None:
    plan = hostmig.Plan(
        (
            hostmig.Action(hostmig.KIND_SETTING, "a", "first"),
            hostmig.Action(hostmig.KIND_SETTING, "b", "second"),
        )
    )
    rt = RT(FakeDocker(), paths, db)
    with pytest.raises(RuntimeError, match="simulated crash"):
        hostmig.execute(rt, plan=plan, ops=RecordingOps(fail_on="setting:b"))
    journal = hostmig.Journal.load(hostmig.journal_path(paths))
    assert journal is not None
    assert journal.data["steps"]["setting:a"]["state"] == "done"
    assert journal.data["steps"]["setting:b"]["state"] == "blocked"
    again = RecordingOps()
    hostmig.execute(rt, plan=plan, ops=again)
    assert again.ran == ["setting:b"]
    assert not hostmig.journal_path(paths).exists()


def test_merging_a_plan_drops_steps_it_no_longer_holds(paths: StatePaths) -> None:
    journal = hostmig.Journal(
        hostmig.journal_path(paths), {"schema": hostmig.JOURNAL_SCHEMA, "steps": {}}
    )
    journal.set("cleanup:net:cs-old", "pending", "from an older release")
    journal.set("verify", "done", "verified")
    journal.merge(hostmig.Plan((hostmig.Action(hostmig.KIND_NETREMOVE, "cs-old", "remove"),)))
    assert "cleanup:net:cs-old" not in journal.data["steps"]
    assert "verify" in journal.data["steps"]
    assert journal.data["steps"]["netremove:cs-old"]["state"] == "pending"


def test_a_blocked_step_is_retried_when_its_reason_is_gone(paths: StatePaths, db: Any) -> None:
    journal = hostmig.Journal(
        hostmig.journal_path(paths), {"schema": hostmig.JOURNAL_SCHEMA, "steps": {}}
    )
    journal.set("network:stackhull", "blocked", "create", "Address already in use")
    plan = hostmig.Plan((hostmig.Action(hostmig.KIND_NETWORK, naming.PACKAGE, "create"),))
    ops = RecordingOps()
    hostmig.execute(RT(FakeDocker(), paths, db), plan=plan, ops=ops)
    assert ops.ran == ["network:stackhull"]
    assert not hostmig.journal_path(paths).exists()


def test_a_stale_journal_is_removed_once_the_host_is_clean(paths: StatePaths, db: Any) -> None:
    journal = hostmig.Journal(
        hostmig.journal_path(paths), {"schema": hostmig.JOURNAL_SCHEMA, "steps": {}}
    )
    journal.set("cleanup:net:cs-old", "pending", "from an older release")
    hostmig.execute(RT(FakeDocker(), paths, db), ops=RecordingOps())
    assert not hostmig.journal_path(paths).exists()


def test_a_second_start_performs_no_actions(paths: StatePaths, db: Any) -> None:
    docker = FakeDocker()
    docker.add_container("cs-sonarr", project="cs-sonarr", labels={MANAGED_LABEL: "true"})
    docker.add_network("cs-sonarr", labels={MANAGED_LABEL: "true"})
    _install(db, "sonarr")
    rt = RT(docker, paths, db)
    plan = hostmig.execute(rt, ops=ConvergingOps(docker))
    assert hostmig.KIND_APP in [a.kind for a in plan.actions]
    assert not hostmig.journal_path(paths).exists()
    second = RecordingOps()
    empty = hostmig.execute(rt, ops=second)
    assert empty.actions == ()
    assert second.ran == []
    assert not hostmig.journal_path(paths).exists()


def test_planning_changes_nothing(paths: StatePaths, db: Any) -> None:
    docker = _old_host(paths, db)
    (paths.root / "keep.txt").write_text("unchanged", encoding="utf-8")

    def snapshot() -> dict[Path, bytes]:
        return {
            p: p.read_bytes()
            for p in paths.root.rglob("*")
            if p.is_file() and not p.name.startswith(naming.DB_FILE)
        }

    before = snapshot()
    first = hostmig.plan_host(docker, paths, _old_settings(), db, bin_dir=paths.root / "bin")
    second = hostmig.plan_host(docker, paths, _old_settings(), db, bin_dir=paths.root / "bin")
    after = snapshot()
    assert first == second
    assert before == after
    assert not (paths.root / "migration").exists()
    assert not [c for c in docker.calls if c.method in ("network_create", "network_remove", "stop_container")]


def test_verification_allows_rows_to_grow_but_not_to_shrink(paths: StatePaths, db: Any) -> None:
    # Every redeploy the migration performs records a deployment; growth is expected, loss is not.
    baseline = hostmig._table_counts(db)
    ops = hostmig.LiveOps(RT(FakeDocker(), paths, db), None)
    db.connection().execute(
        "INSERT INTO apps(id, installed, created_at, updated_at) VALUES ('sonarr', 0, 'x', 'x')"
    )
    db.connection().execute(
        "INSERT INTO deployments(app_id, rev, image_refs_json, render_hash, status, created_at) "
        "VALUES ('sonarr',1,'{}','h','pending','x')"
    )
    assert ops.verify(hostmig.Plan(()), baseline) == []
    shrunk = dict(baseline, links=baseline.get("links", 0) + 1)
    assert any("lost rows in links" in p for p in ops.verify(hostmig.Plan(()), shrunk))


def test_a_failed_verification_keeps_the_journal(paths: StatePaths, db: Any) -> None:
    plan = hostmig.Plan((hostmig.Action(hostmig.KIND_SETTING, "a", "only"),))
    rt = RT(FakeDocker(), paths, db)
    with pytest.raises(hostmig.HostMigrationError, match="verification failed"):
        hostmig.execute(rt, plan=plan, ops=RecordingOps(problems=["not done"]))
    journal = hostmig.Journal.load(hostmig.journal_path(paths))
    assert journal is not None
    assert journal.data["steps"]["verify"]["state"] == "blocked"


def test_the_sink_env_renames_the_variable_and_keeps_its_value(tmp_path: Path) -> None:
    path = tmp_path / "webhooks.env"
    path.write_text(
        f"{naming.OLD_ENV_PREFIX}SINK_ALPHA_KEY='s3cret'\nsomething='else'\n", encoding="utf-8"
    )
    hostmig._rewrite_sink_env(path)
    assert path.read_text(encoding="utf-8") == (
        f"{naming.ENV_PREFIX}SINK_ALPHA_KEY='s3cret'\nsomething='else'\n"
    )


def test_the_sink_env_rewrite_keeps_the_files_mode(tmp_path: Path) -> None:
    path = tmp_path / "webhooks.env"
    path.write_text(f"{naming.OLD_ENV_PREFIX}SINK_ALPHA_KEY='s3cret'\n", encoding="utf-8")
    path.chmod(0o640)
    before = path.stat().st_mode & 0o7777
    hostmig._rewrite_sink_env(path)
    assert path.stat().st_mode & 0o7777 == before


def test_stored_names_are_rewritten_in_place(db: Any) -> None:
    _stack_network(db, "sonarr", f"{naming.OLD_TAG}-sonarr")
    db.connection().execute(
        "INSERT INTO links(consumer, provider, capability, managed_refs_json) VALUES ('a','b','c',?)",
        (json.dumps([{"kind": "datasource", "ref": f"{naming.OLD_TAG}-prometheus"}]),),
    )
    db.connection().execute(
        "INSERT INTO notify_channels(id, kind, config_json) VALUES ('n','ntfy',?)",
        (json.dumps({"topic": f"{naming.OLD_TAG}-alerts", "keep": "x"}),),
    )
    hostmig._rewrite_stack_networks(db)
    hostmig._rewrite_json(db, "links", "managed_refs_json", "1")
    hostmig._rewrite_json(db, "notify_channels", "config_json", "n")
    assert db.connection().execute(
        "SELECT network FROM stack_networks WHERE stack='sonarr'"
    ).fetchone()[0] == f"{naming.TAG}-sonarr"
    refs = db.connection().execute("SELECT managed_refs_json FROM links WHERE id=1").fetchone()[0]
    assert f"{naming.TAG}-prometheus" in refs
    config = db.connection().execute(
        "SELECT config_json FROM notify_channels WHERE id='n'"
    ).fetchone()[0]
    assert json.loads(config) == {"topic": f"{naming.TAG}-alerts", "keep": "x"}


def test_the_link_repair_keeps_a_foreign_command_of_the_same_name(tmp_path, monkeypatch):
    import os

    base = tmp_path / "usr/local/bin"
    (tmp_path / "opt/stackhull/current/bin").mkdir(parents=True)
    (tmp_path / "opt/stackhull/current/bin/stackhull").write_text("#!/bin/sh" + chr(10))
    base.mkdir(parents=True)
    probe = base / "probe"
    try:
        probe.symlink_to("/usr/bin/elsewhere")
    except OSError:
        pytest.skip("symlinks unavailable")
    probe.unlink()
    monkeypatch.setenv(naming.env("INSTALL_ROOT"), str(tmp_path))

    ours = base / naming.OLD_TAG
    ours.symlink_to(str(tmp_path / "opt/stackhull/current/bin" / naming.OLD_TAG))
    foreign = base / hostmig.OLD_PACKAGE
    foreign.symlink_to("/usr/bin/elsewhere")
    hijack = base / naming.CLI
    hijack.write_text("#!/bin/sh" + chr(10))  # a file, not ours: never replaced

    hostmig._repair_links()

    assert not ours.is_symlink() and not ours.exists()  # ours at an old entry point: removed
    assert foreign.is_symlink() and os.readlink(foreign) == "/usr/bin/elsewhere"
    assert hijack.is_file() and not hijack.is_symlink()


def test_a_foreign_command_at_every_link_name_plans_no_link_work(tmp_path, monkeypatch):
    base = tmp_path / "bin"
    base.mkdir()
    probe = base / "probe"
    try:
        probe.symlink_to("/usr/bin/elsewhere")
    except OSError:
        pytest.skip("symlinks unavailable")
    probe.unlink()
    monkeypatch.setenv(naming.env("INSTALL_ROOT"), "")
    for name in (naming.OLD_TAG, naming.LONG_CLI):  # ours by name, foreign by target / by kind
        (base / name).symlink_to("/usr/bin/elsewhere")
    (base / hostmig.OLD_PACKAGE).write_text("#!/bin/sh" + chr(10))
    (base / naming.CLI).symlink_to("/usr/bin/elsewhere")

    assert [a for a in hostmig._path_actions(base) if a.kind == hostmig.KIND_PATH] == []


def test_a_broken_install_keeps_a_working_old_link(tmp_path, monkeypatch):
    import os

    from stackhull.core import cli_link

    base = tmp_path / "usr/local/bin"
    base.mkdir(parents=True)
    probe = base / "probe"
    try:
        probe.symlink_to("/usr/bin/elsewhere")
    except OSError:
        pytest.skip("symlinks unavailable")
    probe.unlink()
    monkeypatch.setenv(naming.env("INSTALL_ROOT"), str(tmp_path))
    repointed: list[str] = []
    monkeypatch.setattr(cli_link, "repoint_links", lambda: repointed.append("called"))
    stale = base / naming.CLI
    stale.symlink_to(str(tmp_path / "opt/stackhull/current/bin" / naming.OLD_TAG))

    hostmig._repair_links()  # the entry point it would point at does not exist

    assert repointed == []  # a repoint would move the kept link onto the missing entry point
    assert stale.is_symlink() and os.readlink(stale).endswith(naming.OLD_TAG)
    assert not (base / naming.LONG_CLI).exists()


def test_a_ready_install_repoints_old_links(tmp_path, monkeypatch):
    import os

    from stackhull.core import cli_link

    base = tmp_path / "usr/local/bin"
    (tmp_path / "opt/stackhull/current/bin").mkdir(parents=True)
    (tmp_path / "opt/stackhull/current/bin/stackhull").write_text("#!/bin/sh" + chr(10))
    base.mkdir(parents=True)
    probe = base / "probe"
    try:
        probe.symlink_to("/usr/bin/elsewhere")
    except OSError:
        pytest.skip("symlinks unavailable")
    probe.unlink()
    monkeypatch.setenv(naming.env("INSTALL_ROOT"), str(tmp_path))
    repointed: list[str] = []
    monkeypatch.setattr(cli_link, "repoint_links", lambda: repointed.append("called"))
    stale = base / naming.CLI
    stale.symlink_to(str(tmp_path / "opt/stackhull/current/bin" / naming.OLD_TAG))

    hostmig._repair_links()

    assert repointed == ["called"]
    assert os.readlink(stale) == str(tmp_path) + naming.INSTALL_TARGET


@pytest.mark.parametrize("vpn", [False, True])
def test_an_app_whose_rollback_was_cut_off_blocks_the_rename_before_anything_stops(paths, db, vpn) -> None:
    app = "vpn" if vpn else "sonarr"
    docker = _old_host(paths, db, apps=("radarr", app))
    db.connection().execute("INSERT INTO deployments(app_id, rev, image_refs_json, render_hash, status, created_at) "
                            "VALUES (?, 1, '{}', 'h', 'active', 'x')", (app,))  # fmt: skip
    db.connection().execute("UPDATE apps SET desired_state = 'running'")
    rt = RT(docker, paths, db, _old_settings())
    snap = cut_off_rollback(rt, app)
    (blocked,) = hostmig.plan_host(docker, paths, rt.settings, db).blocked
    assert f"update of {app} was interrupted" in (blocked.blocked or "")
    ops = RecordingOps()
    with pytest.raises(hostmig.HostMigrationBlocked, match=app):
        hostmig.execute(rt, ops=ops)
    assert ops.ran == [] and not hostmig.start_host_migration(rt) and rt.runner.submitted == []
    shutil.rmtree(snap)
    assert hostmig.start_host_migration(rt) and len(rt.runner.submitted) == 1
