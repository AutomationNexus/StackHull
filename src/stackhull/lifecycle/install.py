"""Install one app; re-installing an installed app is an idempotent redeploy."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from stackhull.apps.registry import RegistryError
from stackhull.core import activity, naming
from stackhull.core.checks import run_checks
from stackhull.apps import vpn
from stackhull.apps.switch import group_conflict
from stackhull.core.jobs import JobCancelled, JobContext, register_kind
from stackhull.core.secrets import api_key_conforms
from stackhull.docker.controller import ProjectName
from stackhull.lifecycle import (
    alloc,
    app_import,
    exposure_default,
    external_routes,
    gpu,
    media_needs,
    records,
    route_takeover,
    switch_names,
)
from stackhull.lifecycle.order import install_plan
from stackhull.lifecycle.redeploy import LifecycleError, reconcile_mounts, redeploy_app
from stackhull.links import reconcile
from stackhull.render.traefik import app_hosts
from stackhull.updates.policy import install_default

SYS_MODULE_DIR = Path("/sys/module")  # tests point this at a fake tree


def missing_kernel_modules(rt: Any, app_ids: Iterable[str]) -> list[tuple[str, str]]:
    """Return each ``(app, module)`` whose ``preflight.kernel_modules`` entry is not loaded, in order."""
    return [(app_id, name) for app_id in app_ids
            for name in rt.registry.get(app_id).preflight.kernel_modules
            if not (SYS_MODULE_DIR / name).is_dir()]  # fmt: skip


def kernel_modules_message(missing: Sequence[tuple[str, str]]) -> str:
    """Name every ``app: module`` pair and the ``modprobe`` hint (the batch and the install route refuse with it)."""
    pairs = ", ".join(f"{app_id}: {name}" for app_id, name in missing)
    names = list(dict.fromkeys(name for _, name in missing))
    load = " and ".join(f"`modprobe {name}`" for name in names)
    return (f"kernel modules are not loaded ({pairs}): load them with {load} "
            "and add them to `/etc/modules-load.d/`")  # fmt: skip


def modules_detail(missing: Sequence[tuple[str, str]]) -> dict[str, Any]:
    """Return the refusal's ``detail``: ``{"kernel_modules": [{"app": ..., "module": ...}, ...]}``."""
    return {"kernel_modules": [{"app": app_id, "module": name} for app_id, name in missing]}


def _kernel_modules(ctx: JobContext, app_ids: list[str]) -> None:
    """Fail before any write when an app's ``preflight.kernel_modules`` entry is not loaded."""
    if missing := missing_kernel_modules(ctx.runtime, app_ids):
        app_id, name = missing[0]
        raise LifecycleError(
            f"{app_id} needs the kernel module {name}: load it with `modprobe {name}` "
            "and add it to `/etc/modules-load.d/`"
        )


def one_shot_inputs(rt: Any, m: Any) -> list[Any]:
    """Return the one-shot secret specs an install of ``m`` asks for; one whose ``unless_secret`` exists is met."""
    return [s for s in m.secrets
            if s.one_shot and not (s.unless_secret and rt.secrets.exists(f"{m.id}.{s.unless_secret}"))]  # fmt: skip


def _preflight(ctx: JobContext) -> None:
    ctx.step("preflight")
    failed = [r for r in run_checks(ctx.runtime.check_context, phase="install") if r.status == "fail"]
    if failed:
        for r in failed:
            ctx.log(f"preflight failed: {r.summary}")
        raise LifecycleError("preflight failed; run `hull doctor`")


def _host_conflicts(ctx: JobContext, app_id: str) -> None:
    """Refuse an app whose host labels collide with the panel, an installed app or an external route."""
    rt = ctx.runtime
    owners = {rt.settings.edge.panel_host: "the panel"}
    for other in records.installed_apps(rt.db):
        if other != app_id:
            try:
                hosts = app_hosts(rt.registry.get(other))
            except RegistryError:  # a removed custom app holds no host (certs.jobs.required_names does the same)
                continue
            for h in hosts:
                owners.setdefault(h, other)
    routes = set(external_routes.stored_hosts(rt.db))
    for h in sorted(routes):  # an external route holds its host, enabled or not
        owners.setdefault(h, f"the external route {h}")
    own = app_hosts(rt.registry.get(app_id))
    for h, who in switch_names.held_hosts(rt, own).items():  # a group name or alias; an alias the app owns is released
        owners.setdefault(h, who)
    for h in own:
        if h in owners:
            hint = f"; install with take_over_route {h} to replace it" if h in routes and owners[h].startswith("the external") else ""
            raise LifecycleError(f"{app_id}: host {h!r} is already used by {owners[h]}{hint}")
    # a TCP SNI label would shadow an external route as well
    for h in external_routes.manifest_hosts(rt.registry.get(app_id)):
        if h in routes:
            raise LifecycleError(f"{app_id}: host {h!r} is already used by the external route {h}; "
                                 f"install with take_over_route {h} to replace it")


def _seed_secrets(ctx: JobContext, app_id: str, *, first: bool = False) -> set[str]:
    """Generate every missing ``preseed`` secret; return the names of the values it replaced.

    ``first`` (the app is not installed now): a kept ``format: api_key_alnum`` key in a shape its exporter refuses
    is replaced too. A removed app keeps its secrets, so the reinstalled exporter would crash-loop on the old key
    (an ``essential: false`` sidecar no longer fails the install, but its metrics would be dead until a manual
    rotation). An installed app's key is never replaced here: its metrics link asks for a rotation instead.
    """
    rt = ctx.runtime
    replaced: set[str] = set()
    for spec in rt.registry.get(app_id).secrets:
        name = f"{app_id}.{spec.name}"
        if spec.harvest != "preseed":
            continue
        if not rt.secrets.exists(name):
            rt.secrets.generate(name, kind=spec.kind, owner_app=app_id)
            ctx.log(f"generated secret {name}")
        elif first and spec.format == "api_key_alnum" and not api_key_conforms(rt.secrets.get(name).reveal()):
            rt.secrets.generate(name, kind=spec.kind, owner_app=app_id)
            replaced.add(name)
            ctx.log(f"replaced secret {name}: its metrics exporter refuses the kept key (20-32 letters or digits)")
            activity.record(rt.db, actor="system", action="secret.replaced", target=app_id,
                            detail={"name": spec.name, "reason": "api_key_alnum"})  # fmt: skip
    return replaced


def first_exposure(rt: Any, m: Any, existing: Any, choices: dict[str, Any] | None) -> str:
    """Return the exposure a row gets when ``_install_one`` writes it.

    The operator's explicit choice wins, then the stored row's (a re-install keeps it). A new row takes the
    manifest default, or, on a host with no domain, the LAN fallback of ``exposure_default``; an app with no such
    fallback is refused here ("needs a domain"), before anything is written.
    """
    found, _, _ = exposure_default.placement(m, rt.settings, existing, choices)
    if found is None:
        raise LifecycleError(exposure_default.needs_domain_message(m))
    return found


def _media_names(ctx: JobContext, m: Any) -> None:
    """Add the categories/libraries ``m``'s ``media`` block names to the stored settings, before the app is written.

    Append-only, then the follow-up ``PUT /api/settings/media`` runs (folders, torrent-client re-sync). The app's own
    ``configure`` hook reads the lists afterwards, so a root folder and a download-client category find them.
    """
    if not (m.media.categories or m.media.libraries):
        return
    try:
        done = media_needs.ensure(ctx.runtime, m)
    except media_needs.MediaApplyError as exc:
        raise LifecycleError(f"{m.id}: {exc}") from None
    if done is not None:
        ctx.log(f"{m.id}: added to the media settings {', '.join(done['created']) or 'no new folders'}")


def _risk_row(rt: Any, app_id: str, choices: dict[str, Any] | None
              ) -> tuple[Any, str | None, str | None, dict[str, Any]] | None:  # fmt: skip
    """Return the ``(manifest, exposure, auth_mode, options)`` a FIRST install of ``app_id`` takes, or ``None`` if installed.

    An installed app keeps what it has and is never asked again; a row that is not installed (a stale one)
    still decides where a new install lands, as in ``first_exposure``. The options are the merge the install will
    store, so the risk gate judges the ports it would publish.
    """
    existing = records.get_app(rt.db, app_id)
    if existing is not None and existing.installed:
        return None
    m = rt.registry.get(app_id)
    return (m, *exposure_default.placement(m, rt.settings, existing, choices))


# The manager's own proxy (``edge.TRAEFIK``), installed by the edge apply: a system install, not an operator's
# placement, so there is nobody to show a warning to. Named here (edge imports this module); a test pins the two.
SYSTEM_INSTALLS = frozenset({"traefik"})


def require_risk_acknowledged(rt: Any, plan: Iterable[tuple[str, dict[str, Any] | None]], acknowledged: Iterable[str]) -> None:
    """Refuse a first install on a risky placement that ``acknowledged`` does not cover (SEC-W1b LOW-1/LOW-2).

    The job is the enforcement point: the API gate answers a 422 up front, but a stale row, a plan retry or skip, a
    cleared domain and the switch reach the job without it. ``plan`` is ``(app id, choices)`` of each app that could be
    installed new (``SYSTEM_INSTALLS`` are never asked). The message is the one of the 422 (``LanRiskUnacknowledged``),
    so the job's error reads the same.
    """
    rows = [row for app_id, choices in plan
            if app_id not in SYSTEM_INSTALLS and (row := _risk_row(rt, app_id, choices)) is not None]
    try:
        exposure_default.require_acknowledged(rows, acknowledged, settings=rt.settings)
    except exposure_default.LanRiskUnacknowledged as exc:
        raise LifecycleError(str(exc)) from None


def _move_taken_default_ports(ctx: JobContext, app_id: str, m: Any) -> None:
    """Move a lan web port that something already holds to the next free one, on a first install.

    A stack or setup plan has no screen to choose a port, so two apps on the same web port (qBittorrent and SABnzbd
    both serve 8080 on a LAN port) would dead-end the second. The move is stored in the app's ``network.binds`` (the
    stored options are the base, so ``pcd_state`` and the rest stay) and the line is logged; a retry picks again.
    Only that port moves: an operator's bind, or a manifest default port, that clashes still fails with its hint at
    the allocation step.
    """
    rt = ctx.runtime
    app = records.get_app(rt.db, app_id)
    if app is None:
        return
    options, lines = alloc.auto_default_ports(rt, m, app.options, app.exposure)
    if not lines and options == dict(app.options or {}):
        return  # nothing moved, and no `auto` entry of an earlier try to drop
    records.upsert_app(rt.db, app_id, options=options, exposure=app.exposure, auth_mode=app.auth_mode)
    for line in lines:
        ctx.log(line)


def _install_one(ctx: JobContext, app_id: str, choices: dict[str, Any] | None,
                 pre_up: Callable[[JobContext], None] | None = None, import_tar: Path | None = None,
                 acknowledged: Iterable[str] = ()) -> None:  # fmt: skip
    """Install or redeploy one app; ``pre_up`` is the switch transfer seam of ``redeploy_app``.

    ``import_tar`` seeds the config dir before the first start of a new install. ``acknowledged`` are the app
    ids whose risk the operator was shown: a first install on a risky placement that is not in it is refused,
    here, whatever path led to this call.
    """
    rt = ctx.runtime
    m = rt.registry.get(app_id)
    existing = records.get_app(rt.db, app_id)
    exposure = first_exposure(rt, m, existing, choices)  # refuses a first install that needs a domain, before any write
    require_risk_acknowledged(rt, [(app_id, choices)], acknowledged)  # likewise before any write
    _host_conflicts(ctx, app_id)
    for label in switch_names.release_alias_for(rt, app_id):
        ctx.log(f"released the alias {label}")
    if not (existing and existing.installed):
        for spec in one_shot_inputs(rt, m):  # a one-shot input must be there before anything is written or pulled
            if not spec.optional and not rt.secrets.exists(f"{app_id}.{spec.name}"):
                raise LifecycleError(f"{app_id} needs a {spec.name} token; get a fresh one and retry")
    _media_names(ctx, m)
    if existing is None or choices:
        c = choices or {}
        chosen = (c.get("options", existing.options if existing else {})) or {}
        mode = chosen.get("gpu", "none")
        if mode != "none" and (mode not in gpu.GPU_MODES or "gpu" not in m.capabilities):
            raise LifecycleError(f"{app_id}: gpu must be none, dri or nvidia, and the app must support a GPU")
        if why := gpu.refusal(rt, mode):  # before anything is written
            raise LifecycleError(f"{app_id}: {why}")
        if bad := [k for k in records.PRIVATE_OPTIONS if k in (c.get("options") or {})]:
            raise LifecycleError(f"options {', '.join(bad)} are set by the manager and cannot be chosen")
        keep = {k: v for k, v in (existing.options if existing else {}).items() if k in records.PRIVATE_OPTIONS}
        auth_mode = c.get("auth_mode",
                          m.effective_auth_mode(existing.auth_mode) if existing else m.install_auth_mode)
        records.upsert_app(
            rt.db,
            app_id,
            options={**c["options"], **keep} if "options" in c else (existing.options if existing else {}),
            exposure=exposure,
            auth_mode=auth_mode,
        )
        if existing is None:  # first install only: a re-install keeps the operator's toggle
            records.set_auto_update(rt.db, app_id, install_default(m, rt.settings))
    if (existing is None or not existing.installed) and m.install_auth is not None:
        # This is a first-install rule, and a removed app's reinstall is a fresh install: its row survives removal, so
        # read the mode that is stored now (a reinstall with no choices kept the row it found).
        row = records.get_app(rt.db, app_id)
        if row is not None:
            from stackhull.lifecycle import login_policy  # login_policy imports edge, which imports this

            login_policy.stage_first_install(rt, m, row.auth_mode)
    if not (existing and existing.installed):  # an installed app's redeploy never moves a port
        _move_taken_default_ports(ctx, app_id, m)
        # a first install clears the grandfather flag before it allocates, so a reinstall publishes nothing
        records.set_publish_legacy(rt.db, app_id, 0)
    ctx.step(f"secrets ({app_id})")
    first = not (existing and existing.installed)
    new = {f"{app_id}.{x.name}" for x in m.secrets if not rt.secrets.exists(f"{app_id}.{x.name}")} if first else set()
    new |= _seed_secrets(ctx, app_id, first=first)
    if import_tar is None:
        redeploy_app(ctx, app_id, installing=True, pre_up=pre_up)
    else:
        app_import.import_into(ctx, app_id, import_tar)
        try:
            redeploy_app(ctx, app_id, installing=True, pre_up=pre_up)
        except BaseException as exc:
            _stop_quietly(ctx, app_id)  # a restarting container would write a fresh config into the emptied dir
            app_import.discard(rt, app_id)  # the config dir was empty before: a retry starts clean
            if isinstance(exc, Exception) and not isinstance(exc, JobCancelled):  # a cancel stays a cancel
                raise LifecycleError(f"{exc}; the imported files were removed, the import file is kept at "
                                     f"{import_tar}") from exc  # fmt: skip
            raise
        app_import.finish(import_tar)  # deployed and healthy: the tar has done its job
    _settle_generated(rt, new)


def _stop_quietly(ctx: JobContext, app_id: str) -> None:
    """Stop a failed import's containers before its files go; a failure here is only logged."""
    rt = ctx.runtime
    stack = rt.paths.stacks / app_id
    if not stack.exists():
        return
    try:
        res = rt.docker.compose_stop(ProjectName.for_app(app_id), stack, on_line=ctx.log)
        if not res.ok:
            ctx.log(f"warning: stopping {naming.project(app_id)} before removing the imported files failed")
    except Exception as err:
        ctx.log(f"warning: stopping {naming.project(app_id)} before removing the imported files failed: {err}")


def _settle_generated(rt: Any, names: set[str]) -> None:
    """Mark a first install's freshly generated values in use: they went into the new app.

    Only values this install created and that no hook settled (``kept`` stays 0) are marked; a value
    that existed before (adopted, entered, an earlier install's) keeps its own state.
    """
    for name in sorted(names):
        rt.secrets.mark(name, True, only_unknown_generated=True)


def install_app(
    ctx: JobContext,
    app_id: str,
    *,
    with_requires: bool = False,
    choices: dict[str, Any] | None = None,
    import_tar: Path | None = None,
    acknowledged: Iterable[str] = (),
) -> None:
    """Preflight, install any missing ``requires`` (when allowed), then the app itself.

    ``acknowledged`` are the app ids whose risk (``exposure_default.exposure_risks``) the operator accepted; a NEW
    app of the plan on a risky placement that is not in it stops the batch before the first app is installed.

    The manager's mount invariant is reconciled first: any installed app already running
    against an absent declared mount is stopped and held, and a hold whose mount is back is
    released. That sweep never raises for one app, so it cannot abort the install it precedes.
    """
    rt = ctx.runtime
    rt.registry.get(app_id)  # RegistryError for an unknown app
    reconcile_mounts(ctx)
    installed = records.installed_apps(rt.db)
    if app_id in installed:
        _install_one(ctx, app_id, choices)
        ctx.log(f"{app_id} already installed; redeployed")
        return
    plan = install_plan(rt.registry, app_id, installed)
    missing = plan[:-1]
    for new in plan:  # the backstop of the API refusal: a late port clash is the last resort
        if clash := group_conflict(rt, new):
            raise LifecycleError(clash.message)
    if missing and not with_requires:
        raise LifecycleError(f"{app_id} requires: {', '.join(missing)}")
    acknowledged = list(acknowledged)
    for new in plan:  # a required app that needs a domain stops the batch before the first app is installed
        first_exposure(rt, rt.registry.get(new), records.get_app(rt.db, new), choices if new == app_id else None)
    require_risk_acknowledged(rt, [(new, choices if new == app_id else None) for new in plan], acknowledged)
    _preflight(ctx)
    _kernel_modules(ctx, [*missing, app_id])
    for dep in missing:
        ctx.log(f"installing required app {dep}")
        _install_one(ctx, dep, None, acknowledged=acknowledged)
    _install_one(ctx, app_id, choices, import_tar=import_tar, acknowledged=acknowledged)


def _locks(params: dict[str, Any], runtime: Any) -> list[str]:
    ids = [params["app"]]
    if params.get("with_requires"):
        installed = records.installed_apps(runtime.db)
        ids = install_plan(runtime.registry, params["app"], installed)
    from stackhull.lifecycle import shared_vpn

    joining = vpn.is_shared(((params.get("choices") or {}).get("options") or {}).get("vpn"))
    return ["network", *(f"app:{i}" for i in ids), *shared_vpn.lock_names(runtime, ids, joining=joining)]


def _options_check(ctx: JobContext, p: dict[str, Any]) -> tuple[str | None, Path | None]:
    """Check ``take_over_route`` and ``import`` before anything is written; return them."""
    rt = ctx.runtime
    host, name = p.get("take_over_route"), p.get("import")
    host = route_takeover.normalize_host(rt, host) if host else host
    if not (host or name):
        return None, None
    if p["app"] in records.installed_apps(rt.db):
        raise LifecycleError(f"{p['app']} is installed; take_over_route and import are for a new install only")
    if host and (why := route_takeover.check_request(rt, p["app"], host)):
        raise LifecycleError(why)
    path = None
    if name:
        path = route_takeover.check_import(rt, p["app"], name)
        ctx.step("check the import")
        found = app_import.validate(path, app_import.target_dir(rt, p["app"]))
        ctx.log(f"import archive ok: {found.files} files, {found.dirs} directories, {found.bytes} bytes")
    return host, path


def edge_plan_needed(rt: Any, app_id: str, choices: dict[str, Any] | None, *, with_requires: bool = True) -> bool:
    """Say whether a NEW install of ``app_id`` (and its missing ``requires``) puts an app on the domain edge.

    Each app's exposure is the one the install will store (``exposure_default.placement``); an installed app, a
    system install and an app that needs a domain on a host with none are left out (the install decides those).
    A plan with missing ``requires`` and no ``with_requires`` is refused by the install itself: nothing is needed.
    """
    from stackhull.lifecycle import edge  # edge imports this module

    installed = records.installed_apps(rt.db)
    if app_id in installed or app_id in SYSTEM_INSTALLS:
        return False
    plan = install_plan(rt.registry, app_id, installed)
    if len(plan) > 1 and not with_requires:
        return False
    for new in plan:
        m = rt.registry.get(new)
        exposure, _, _ = exposure_default.placement(m, rt.settings, records.get_app(rt.db, new),
                                                    choices if new == app_id else None)  # fmt: skip
        if new not in SYSTEM_INSTALLS and edge.edge_needed(rt, m, exposure):
            return True
    return False


def _settle_edge(ctx: JobContext) -> None:
    """Queue the edge apply and refresh watchers after a failed install that engaged the edge.

    A bring-up can write route files and start Traefik before it fails or is cancelled; the queued apply and the
    watcher refresh then settle the edge. Both are best effort: the install's own failure stands.
    """
    from stackhull.lifecycle import watchers  # watchers imports hookctx, which imports edge
    from stackhull.lifecycle.edge import trigger_apply

    with ctx.shielded():
        try:
            trigger_apply(ctx.runtime)
        except Exception as exc:
            ctx.log(f"warning: could not queue the edge apply: {type(exc).__name__}: {exc}")
        watchers.after_change(ctx)


def _edge_first(ctx: JobContext, p: dict[str, Any]) -> bool:
    """Bring the edge (Traefik) up before a new app that is routed on the domain, or refuse before any write.

    Runs before the app's own locks, as its own step under the ``edge.apply`` lock set (``network``, ``edge``,
    ``app:traefik``), taken and released here: the app's ``app:*`` locks are taken after it, never around it, so
    ``edge`` is never taken under ``app:*``. A Traefik that runs and answers ``/ping`` needs nothing. One that is
    absent or stopped is installed or started (``ensure_traefik``); edge ports held by something else, a Traefik that
    does not answer, or a bring-up that fails stop the job with the reason, before the app's row or files exist.
    The state is read again under the edge locks before anything is brought up or refused, so an edge job that was
    restarting Traefik finishes first; when one was in flight, a Traefik that does not answer yet gets a short wait
    (``EDGE_SETTLE_SECONDS``). Returns whether it engaged the edge (anything it changed or tried to bring up); a failure or cancel after that
    still queues the edge apply and refreshes the watchers.
    """
    from stackhull.core import hostmig
    from stackhull.lifecycle import edge  # edge imports this module

    rt = ctx.runtime
    app_id = p["app"]
    try:
        if not edge_plan_needed(rt, app_id, p.get("choices"), with_requires=bool(p.get("with_requires"))):
            return False
    except RegistryError:
        return False  # an unknown app or requirement: install_app reports it
    if hostmig.migration_pending(rt.paths):  # the rename renders and recreates the edge itself
        ctx.log("the edge is not checked while the host rename is unfinished")
        return False
    found = edge.edge_state(rt)  # a running edge needs no lock; anything else is read again under the locks
    if found.action == "none":
        return False
    if found.reason == edge.DOCKER_UNREADABLE:  # nothing to wait for or bring up
        raise LifecycleError(edge.blocked_message(app_id, found))
    busy = edge._edge_busy(rt.db)  # an edge job in flight may be restarting Traefik: give /ping a moment after it
    engaged = False

    def under_locks() -> Any:
        nonlocal engaged
        now = _settled_edge_state(rt, wait=busy, check_cancel=ctx.check_cancel)
        if now.action in ("none", "repair"):  # running by now, or it cannot come up: nothing is brought up
            return now
        ctx.step("install edge (Traefik)")
        ctx.log(f"{app_id} is served through the edge: {now.reason.lower() if now.reason else now.state}; "
                f"{'installing' if now.action == 'install' else 'starting'} it first")  # fmt: skip
        engaged = True
        edge.ensure_traefik(ctx)
        return edge.edge_state(rt)

    try:
        try:
            ok, after = ctx.run_locked(lambda: edge._edge_locks({}, rt), under_locks, label="edge")
        except JobCancelled:
            raise
        except Exception as exc:
            raise LifecycleError(edge.blocked_message(app_id, edge.EdgeState("absent", _bring_up_reason(exc)))) from exc
        if not ok:
            raise LifecycleError(f"{app_id}: {edge.EDGE_LOCK_CHURN}; nothing was installed, try again")
        if after.state not in ("running", "not_needed"):  # not_needed: the domain was cleared meanwhile
            raise LifecycleError(edge.blocked_message(app_id, after))
    except BaseException:
        if engaged:
            _settle_edge(ctx)
        raise
    return engaged


BRING_UP_REASON_MAX = 240  # characters of a failed bring-up's error shown in the job error


def _bring_up_reason(exc: BaseException) -> str:
    """Return a failed edge bring-up's error for the job error: secrets masked, one line, clipped."""
    from stackhull.core import redaction

    text = " ".join(redaction.redact(str(exc)).split()) or type(exc).__name__
    return text if len(text) <= BRING_UP_REASON_MAX else text[:BRING_UP_REASON_MAX - 1] + "…"


EDGE_SETTLE_SECONDS = 20.0  # how long an install waits under the edge locks for a Traefik an edge job just restarted
EDGE_SETTLE_POLL = 1.0


def _settled_edge_state(rt: Any, *, wait: bool, check_cancel: Any = None) -> Any:
    """Read the edge state; with ``wait``, a Traefik that runs but does not answer ``/ping`` yet is read again.

    Called under the edge locks, so no other edge job moves Traefik meanwhile: an edge job that held them (``wait``:
    one was in flight before the locks) may have just recreated it, and a fresh Traefik answers ``/ping`` a few
    seconds after it starts. Waits at most ``EDGE_SETTLE_SECONDS``; a Docker that cannot be read is not waited for.
    """
    import time

    from stackhull.lifecycle import edge  # edge imports this module

    found = edge.edge_state(rt)
    deadline = time.monotonic() + EDGE_SETTLE_SECONDS
    while (wait and found.state == "unhealthy" and found.reason != edge.DOCKER_UNREADABLE
           and time.monotonic() < deadline):  # fmt: skip
        if check_cancel is not None:
            check_cancel()
        time.sleep(EDGE_SETTLE_POLL)
        found = edge.edge_state(rt)
    return found


def _drop_one_shots(ctx: JobContext, p: dict[str, Any]) -> None:
    """Delete the one-shot inputs an install request stored (its ``one_shot`` names) when the job refuses up front.

    A one-shot value is spent by the app's first up; an install refused before any write never gets there, so the
    value would stay in the vault. Only names the manifest declares one-shot are touched, and an app that is
    installed by now keeps them.
    """
    rt = ctx.runtime
    app_id = p["app"]
    asked = {n for n in p.get("one_shot") or () if isinstance(n, str)}
    if not asked:
        return
    try:
        m = rt.registry.get(app_id)
    except RegistryError:
        return
    row = records.get_app(rt.db, app_id)
    if row is not None and row.installed:
        return
    other = rt.db.connection().execute(
        "SELECT 1 FROM jobs WHERE kind = 'app.install' AND app_id = ? AND id != ? "
        "AND status IN ('queued','running') LIMIT 1", (app_id, getattr(ctx, "job_id", -1))).fetchone()  # fmt: skip
    if other is not None:  # another install of this app may have stored the value now in the vault: keep it
        return
    names = sorted(asked & {x.name for x in m.secrets if x.one_shot})
    if isinstance(p.get("one_shot_stamps"), dict):  # each delete limited to the write this request made
        stamps = p["one_shot_stamps"]
        names = [n for n in names if isinstance(stamps.get(n), str)]  # no stamp for a name: never delete blind
    else:  # a job queued before the stamps existed
        stamps = {}
    if spent := [n for n in names if rt.secrets.delete(f"{app_id}.{n}", stamp=stamps.get(n))]:
        ctx.log(f"deleted the one-shot input(s) {', '.join(spent)}: nothing was installed")


def _install_job(ctx: JobContext, p: dict[str, Any]) -> None:
    from stackhull.lifecycle.edge import trigger_apply  # edge imports this module

    from stackhull.lifecycle import watchers  # keep the import graph as it is

    rt = ctx.runtime
    before = set(records.installed_apps(rt.db))
    host, tar = _options_check(ctx, p)
    try:
        brought = _edge_first(ctx, p)  # under its own edge locks, released before the app's: never `edge` under app:*
    except (LifecycleError, JobCancelled):
        try:  # refused or cancelled before any write: the inputs the request stored would stay in the vault
            _drop_one_shots(ctx, p)
        except Exception as exc:  # the refusal and its repair guidance matter more than the cleanup
            ctx.log(f"warning: could not delete the one-shot inputs: {type(exc).__name__}")
        raise
    try:
        def locked_install() -> None:  # released before step 10, which locks each link itself
            taken = route_takeover.begin(ctx, p["app"], host) if host else None
            try:
                install_app(ctx, p["app"], with_requires=bool(p.get("with_requires")), choices=p.get("choices"),
                            import_tar=tar, acknowledged=p.get("acknowledge") or ())  # fmt: skip
            except BaseException as exc:
                if taken is None:
                    raise
                if (failure := route_takeover.rollback(ctx, p["app"], host, exc, taken)) is not None:
                    raise failure from exc
                raise

        # the with_requires plan is read again under the locks; a dependency that appeared is locked too
        ok, _ = ctx.run_locked(lambda: _locks(p, rt), locked_install, label=f"install {p['app']}")
        if not ok:
            raise LifecycleError(f"{p['app']}: the set of required apps kept changing; nothing was installed, try again")
        trigger_apply(rt)  # a new app may need a route; it cannot take `edge` under app:*
        for app_id in sorted(set(records.installed_apps(rt.db)) - before | {p["app"]}):
            reconcile.on_app_installed(ctx, app_id)  # step 10: a link failure never fails the install
    except BaseException:
        if brought:  # the edge step changed files or Traefik: queue the apply and refresh watchers too
            _settle_edge(ctx)
        else:
            with ctx.shielded():  # a failed or cancelled install (and a takeover's rollback) may have changed the set
                watchers.after_change(ctx, before)
        raise
    watchers.after_change(ctx)  # a watcher's own tiles follow the installed set


register_kind("app.install", _install_job, locks=lambda p, rt: [])  # _install_job locks
