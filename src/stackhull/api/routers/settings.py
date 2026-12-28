"""``settings`` routes: one GET and PUT per group, plus the storage routes.

No ``from __future__ import annotations`` here: the per-group routes are built in a loop and
FastAPI must see their model classes as real annotations, not strings.
"""

import logging
from types import SimpleNamespace
from typing import Annotated, Any, Optional

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, ValidationError, create_model

from stackhull.api.auth import client_ip, require_recent_reauth
from stackhull.api.deps import get_runtime
from stackhull.api.errors import ApiError, ErrorCode, field_errors
from stackhull.api.routers.apps import JobAccepted, accepted
from stackhull.api.routers.system import Doctor
from stackhull.apps.registry import VIEW_FOLDER, virtual_names
from stackhull.certs import swap
from stackhull.core import activity, naming, remote_access
from stackhull.core.checks import checks_document, run_checks
from stackhull.core.setup import domain_step_ever_done
from stackhull.core.settings import AUTH_CAPS, GROUPS, RemoteAccessSettings
from stackhull.docker.controller import DockerUnavailable
from stackhull.lifecycle import media_needs, records
from stackhull.lifecycle.edge import edge_apps
from stackhull.net.ipam import gateway_for
from stackhull.net.network import _live_pools
from stackhull.net.probe_v6 import target_error
from stackhull.render.compose import virtual_root_problems
from stackhull.render.traefik import EdgeRenderError, check_raw_route_ports
from stackhull.storage import layout_job as _layout_job  # noqa: F401  (registers the kind)
from stackhull.storage import ownership
from stackhull.storage.layout import create_layout, validate_segment, virtual_root_path_problem
from stackhull.storage.ownership import Budget, Chown
from stackhull.updates.selfupdate import install_root

router = APIRouter(prefix="/api")  # the full path lives on the router; see app.ROUTERS
Runtime = Annotated[Any, Depends(get_runtime)]
log = logging.getLogger(__name__)
# the route walk in tests/unit/test_reauth.py checks the tag against the dependency, so they travel together
_SENSITIVE: dict[str, Any] = {"dependencies": [Depends(require_recent_reauth)], "openapi_extra": {"x-sensitive": True}}

STORAGE_CHECKS = (
    "storage.roots", "storage.free_space", "storage.fs_type", "storage.same_device",
    "storage.hardlink", "storage.root_squash", "storage.layout", "storage.ownership",
    "storage.app_mountpoint", "storage.data_usage", "storage.virtual_mount",
    "storage.virtual_library", "storage.copy_tag", "storage.copy_prepare",
)  # fmt: skip
READY = ("virtual_ready_tag", "virtual_ready_collection", "virtual_ready_daily")
_chown: Chown | None = None  # tests inject one; the daemon runs as root and uses os.chown
# fixed once the network exists; the manager listens on the stored gateways, so they must stay the live bridge's
NETWORK_FIXED = ("name", "v4_subnet", "v4_gateway", "v6_mode", "v6_subnet", "v6_gateway")
OWN_ROUTES = {  # fields with their own sensitive route: the generic PUT can't change them
    "backups": ("encrypt", "Change it with the encryption switch; it needs re-auth."),
    "registries": ("entries", "Use Settings → Registries; it keeps the password and the Docker login in step."),
    # an agent's push tokens must go with it: only the agents routes add or remove one, revoking in the same step
    "observe": ("agents", "Use Observe → Agents (or `hull observe agent`); removing an agent revokes its tokens."),
}


def _check_virtual_root(rt: Any, patch: dict[str, Any], current: Any) -> None:
    """Refuse a virtual media folder that a deploy would refuse later, or that holds somebody's files."""
    try:
        paths = type(current).model_validate(current.model_dump(exclude=set(type(current).model_computed_fields)) | patch)
    except ValidationError:
        return  # the store refuses it with the same errors
    apps = [records.get_app(rt.db, a) for a in records.installed_apps(rt.db)]
    sources = [p for a in apps if a for p in (a.options.get("mount_sources") or {}).values()]
    problems = virtual_root_problems(paths, state_root=rt.paths.root.as_posix(), install_root=install_root().as_posix(),
                                     sources=sources, resolve=True)  # fmt: skip
    if not problems and (why := virtual_root_path_problem(paths.virtual_root, owned=virtual_names())):
        problems = [why]
    if problems:
        raise field_errors({"virtual_root": problems}, "invalid paths settings")


def read_only_reasons(rt: Any, group: str) -> dict[str, str]:
    """Fields of ``group`` that can't change right now (derived ones always), each with the reason."""
    model = GROUPS[group]
    fixed = {name: "Worked out from other settings, so it can't be edited." for name in model.model_computed_fields}
    if group == "paths" and records.installed_apps(rt.db):
        fixed |= dict.fromkeys(model.model_fields, "Apps are installed, so this can't change; remove them first.")
        # no installed app depends on the virtual folder but one that streams into it; a consumer follows a change
        # with its next redeploy
        if not (virtual_names() - {VIEW_FOLDER}) & set(records.installed_apps(rt.db)):
            del fixed["virtual_root"]
        for name in ("virtual_library", *READY):  # no container is rendered with them
            del fixed[name]
    elif group == "network" and _network_may_exist(rt):
        why = "The Docker network already exists (or Docker can't say), so this can't change."
        fixed |= dict.fromkeys(NETWORK_FIXED, why)
    return fixed


def own_route_reasons(group: str) -> dict[str, str]:
    """Fields of ``group`` changed only through their own route, each with where to change it.

    They are not read-only (their own route changes them at any time), so they are reported apart from
    ``read_only``; the generic PUT still refuses a changed value for them.
    """
    if group not in OWN_ROUTES:
        return {}
    field, why = OWN_ROUTES[group]
    return {field: why}


def read_only_fields(rt: Any, group: str) -> list[str]:
    """Fields of ``group`` the generic PUT can't change right now: the read-only ones and the own-route ones."""
    return [*read_only_reasons(rt, group), *own_route_reasons(group)]


def _gateway_corrections(rt: Any, patch: dict[str, Any], net: Any) -> set[str]:
    """Return the gateway fields whose new value is the live network's own gateway (null means the default one).

    A wrong value stored before the fields were locked can be put right this way; nothing else unlocks. Without an
    answer from Docker, or without a live pool for the stored subnet, the fields stay locked.
    """
    asked = [(f, s) for f, s in (("v4_gateway", net.v4_subnet), ("v6_gateway", net.v6_subnet)) if f in patch and s]
    if not asked:
        return set()
    try:
        live = rt.docker.network_inspect(net.name)
    except DockerUnavailable:
        return set()
    gateways = {str(subnet): str(gateway) for subnet, gateway, _ in _live_pools(live or {})}
    return {f for f, subnet in asked if gateways.get(str(subnet)) == str(patch[f] or gateway_for(subnet))}


def _mounts_patch_is_safe(rt: Any, patch: dict[str, Any]) -> bool:
    """Say whether a ``paths.mounts`` patch only adds or edits app binds of apps not installed.

    Root declarations stay locked with the other root fields. An app bind may be declared at any
    time for an app that is not installed; changing one whose app is installed would re-point a
    live container's bind behind its back, so it stays locked until the app is removed.
    """
    from stackhull.core.mountinfo import MountRequirement, split_app_key

    now = getattr(rt.settings.paths, "mounts", None) or {}
    new = patch.get("mounts") or {}

    def normalized(value: Any) -> Any:
        try:  # both sides are validated requirements; compare them as plain values
            return MountRequirement.model_validate(value).model_dump()
        except ValidationError:
            return value  # unvalidatable: never equal to a valid declaration, so it counts as changed

    installed = set(records.installed_apps(rt.db))
    changed = {k for k in set(now) | set(new) if normalized(now.get(k)) != normalized(new.get(k))}
    for key in changed:
        parts = split_app_key(key)
        if parts is None or parts[0] in installed:
            return False
    return True


def _network_may_exist(rt: Any) -> bool:
    """Say whether the network may exist: only Docker can say no, so settings read without it."""
    try:
        return rt.docker.network_inspect(rt.settings.network.name) is not None
    except DockerUnavailable:
        return True  # can't tell: keep the subnets fixed


def _auth_sensitive(patch: dict[str, Any], current: Any) -> bool:
    """Say whether the patch needs a re-auth: the shell turning on or a session-policy change."""
    if patch.get("shell_enabled") and not current.shell_enabled:
        return True
    return any(k in patch and patch[k] != getattr(current, k) for k in AUTH_CAPS)


def _remote_access_changes(value: Any, current: Any) -> bool:
    """Whether a patch changes ``edge.remote_access`` (an unparsable value is a change: validation answers it)."""
    try:
        wanted = RemoteAccessSettings.model_validate(value).model_dump(mode="json")
    except ValidationError:
        return True
    return wanted != current.remote_access.model_dump(mode="json")


def _remote_access_conflict(rt: Any, request: Request, value: Any) -> None:
    """Refuse (422) a remote access address or port that clashes with the manager's own listeners."""
    try:
        ra = RemoteAccessSettings.model_validate(value)
    except ValidationError:
        return  # the group validation below answers it with the field errors
    if not ra.enabled:
        return  # turning it off (or keeping it off) never clashes
    port = getattr(request.app.state, "port", None) or rt.bootstrap.port
    settings = SimpleNamespace(edge=SimpleNamespace(remote_access=ra), network=rt.settings.network)
    why = remote_access.conflict(settings, port, nets=remote_access.stackhull_subnets(rt.settings, rt.db),
                                 addrs=remote_access.host_v4(rt.host))  # fmt: skip
    if why:
        raise ApiError(ErrorCode.VALIDATION_ERROR, f"edge.remote_access: {why}", {"fields": ["remote_access"]})


def _ra_audit(ra: Any) -> dict[str, Any]:
    """Return the audited fields of ``edge.remote_access`` (addresses only; nothing secret)."""
    return {"enabled": ra.enabled, "bind": str(ra.bind) if ra.bind else None, "port": ra.port,
            "allow": [str(a) for a in ra.allow], "allow_public": ra.allow_public}  # fmt: skip


def _domain_choice_changes(patch: dict[str, Any], now: dict[str, Any]) -> bool:
    """Say whether an ``edge`` patch changes the domain or reopens a skipped domain step."""
    return ("domain" in patch and patch["domain"] != now["domain"]) or (
        "domain_skipped" in patch and not patch["domain_skipped"] and bool(now["domain_skipped"]))


def _self_update_sensitive(patch: dict[str, Any], now: dict[str, Any]) -> bool:
    """Say whether an ``updates`` patch needs a re-auth: auto self-update turning on, or a new window.

    Turning the automatic self-update off never needs one. The window decides when it may install.
    """
    turning_on = bool(patch.get("self_update_auto")) and not now["self_update_auto"]
    return turning_on or ("window" in patch and patch["window"] != now["window"])


EDGE_PORT_FIELDS = ("tcp_entrypoints", "raw_tcp", "http_port", "https_port")  # what a raw route's host port depends on


def _check_edge_ports(rt: Any, patch: dict[str, Any]) -> None:
    """Refuse an ``edge`` patch whose raw TCP host port collides with another edge listener (the render's own rule).

    Without this the save answers 200 and only the later apply job fails. An invalid patch is left to the store's
    validation, which names the field. The check also runs when a patch carries a domain choice (``domain`` or
    ``domain_skipped``): ports stored while nothing was rendered can collide once the domain makes the render real.
    """
    keys = [k for k in EDGE_PORT_FIELDS if k in patch]
    if not keys and "domain" not in patch and "domain_skipped" not in patch:
        return
    try:
        new = rt.store.merged("edge", patch)[1]  # the store's own merge, so both see the same settings
    except ValidationError:
        return
    if not new.domain:
        return  # without a domain the render does nothing, so there is no conflict to refuse
    try:
        check_raw_route_ports(rt.settings.model_copy(update={"edge": new}), edge_apps(rt))
    except EdgeRenderError as exc:
        field = keys[0] if keys else "domain"
        raise field_errors({field: [str(exc)]}, str(exc)) from None


def _patch_model(model: type[BaseModel]) -> type[BaseModel]:
    """Every field optional (keeping its validators), unknown fields refused."""
    fields = {}
    for name, info in model.model_fields.items():
        ann = Annotated[(info.annotation, *info.metadata)] if info.metadata else info.annotation
        fields[name] = (Optional[ann], None)  # noqa: UP045
    return create_model(f"{model.__name__}Patch", __config__=ConfigDict(extra="forbid"), **fields)


def _response_model(name: str, model: type[BaseModel], *, put: bool = False) -> type[BaseModel]:
    extra = {"created": (list[str], []), "left_in_place": (list[str], [])} if put and name == "media" else {}
    return create_model(f"{model.__name__}{'Put' if extra else ''}Response", values=(model, ...),
                        read_only=(list[str], ...), read_only_reasons=(dict[str, str], {}),
                        own_route=(dict[str, str], {}), **extra)  # fmt: skip


def _media_apply(rt: Any, old: Any) -> dict[str, list[str]]:
    """Create the folders of new categories/libraries, queue the torrent-client sync; never delete.

    The work is ``lifecycle.media_needs.apply_change`` (an install of an app that needs a category shares it);
    this module's ``create_layout`` and ``_chown`` are passed in, so a test can still replace them here.
    """
    try:
        return media_needs.apply_change(rt, old, create=create_layout, chown=_chown)
    except media_needs.MediaApplyError as exc:
        raise ApiError(ErrorCode.CONFLICT, str(exc)) from None


def _request_observe_sync(rt: Any) -> None:
    """Queue a links sync after an observe change; a failure here never fails the settings write.

    The sync is what writes the retention and the alert rules, so a change is applied at once instead of at the
    nightly sync.
    """
    try:
        from stackhull.links import reconcile  # inside: links imports lifecycle

        reconcile.request_sync(rt, actor="operator")
    except Exception as exc:  # a queued sync is a convenience; the settings write already succeeded
        log.warning("observe change not synced now: %s", type(exc).__name__)


PROMETHEUS = "prometheus"


def _prometheus_running(rt: Any) -> bool:
    """Whether Prometheus' container runs; a Docker error reads as "not running" (a stopped app is never started)."""
    try:
        info = rt.docker.inspect_container(naming.container(PROMETHEUS, "main"))
    except Exception:
        return False
    return bool(((info or {}).get("State") or {}).get("Running"))


def _request_prometheus_redeploy(rt: Any) -> None:
    """Queue a Prometheus redeploy: its remote-write receiver flag (a hub's only) is set when its compose renders.

    Nothing when Prometheus is not installed (its install renders the flag). A stopped Prometheus is re-rendered
    and created but not started (``create_only``), so the role change never starts an app its operator stopped. A
    redeploy queues behind any other job of the app; a failure here never fails the settings write (the next
    redeploy or update renders it).
    """
    try:
        if PROMETHEUS not in records.installed_apps(rt.db):
            return
        params = {"app": PROMETHEUS} if _prometheus_running(rt) else {"app": PROMETHEUS, "create_only": True}
        rt.runner.submit("app.redeploy", params, app_id=PROMETHEUS, actor="operator")
    except Exception as exc:  # the settings write already succeeded
        log.warning("role change: Prometheus redeploy not queued: %s", type(exc).__name__)


RESPONSES = {name: _response_model(name, m) for name, m in GROUPS.items()}
PUT_RESPONSES = {name: _response_model(name, m, put=True) for name, m in GROUPS.items()}
PATCHES = {name: _patch_model(m) for name, m in GROUPS.items()}
AllSettings = create_model("AllSettings", **{n: (r, ...) for n, r in RESPONSES.items()})


def _group_out(rt: Any, group: str) -> dict[str, Any]:
    reasons = read_only_reasons(rt, group)
    return {"values": rt.store.get(group), "read_only": list(reasons), "read_only_reasons": reasons,
            "own_route": own_route_reasons(group)}


@router.get("/settings", response_model=AllSettings)
def get_all(rt: Runtime) -> dict[str, Any]:
    """Return every group."""
    return {name: _group_out(rt, name) for name in GROUPS}


def _request_clyde_sync(rt: Any) -> None:
    """Queue Clyde's link sync, which tells Clyde whether to look for its titles in Plex; never fails the write.

    Until it ran, the virtual library holds still and says so.
    """
    if "clyde" not in records.installed_apps(rt.db):
        return
    from stackhull.links import reconcile

    try:
        reconcile.request_sync(rt, {"app": "clyde"}, actor="operator")
    except Exception:
        log.warning("the links sync of clyde could not be queued", exc_info=True)


def _routes(group: str) -> None:
    patch_model, response_model, put_model = PATCHES[group], RESPONSES[group], PUT_RESPONSES[group]

    def read(rt: Runtime) -> dict[str, Any]:
        return _group_out(rt, group)

    def write(body: patch_model, rt: Runtime, request: Request) -> dict[str, Any]:  # type: ignore[valid-type]
        patch = body.model_dump(exclude_unset=True)  # type: ignore[attr-defined]
        current = rt.store.get(group)
        now = current.model_dump()  # plain values, to compare with the plain patch
        if group == "auth" and _auth_sensitive(patch, current):
            require_recent_reauth(request)
        if group == "paths" and "virtual_root" in patch and patch["virtual_root"] != now["virtual_root"] and (
                records.installed_apps(rt.db)):  # fmt: skip
            require_recent_reauth(request)  # a host folder that installed apps get at their next redeploy
        if group == "paths" and patch.get("virtual_library", now.get("virtual_library")) != now.get("virtual_library"):
            require_recent_reauth(request)  # it changes what Plex shows and restarts Clyde, like the run by hand
        if group == "paths" and any(k in patch and patch[k] != now[k] for k in READY):
            require_recent_reauth(request)  # rules outside StackHull may delete local files by this tag
        if group == "dns" and any(v != now[k] for k, v in patch.items()):
            require_recent_reauth(request)  # every dns change can write or delete public records
        if group == "edge" and _domain_choice_changes(patch, now) and domain_step_ever_done(rt.db, current):
            require_recent_reauth(request)  # the domain names the zone; not in the first-run wizard
        if group == "edge" and any(k in patch and [str(v) for v in patch[k] or ()] != [str(v) for v in now[k]]
                                   for k in ("panel_proxies", "panel_hosts")):  # fmt: skip
            require_recent_reauth(request)  # a trusted proxy's forwarded headers are believed
        if group == "edge" and "remote_access" in patch and _remote_access_changes(patch["remote_access"], current):
            require_recent_reauth(request)  # a LAN listener whose edge addresses are trusted like panel proxies
            _remote_access_conflict(rt, request, patch["remote_access"])
        if group == "updates" and _self_update_sensitive(patch, now):
            require_recent_reauth(request)  # the manager installs its own code, like the manual POST
        if group == "federation" and any(v != now[k] for k, v in patch.items()):
            require_recent_reauth(request)  # the role and hub URL say where the push token and the logs are sent
        locked = set(read_only_fields(rt, group))
        if group == "paths" and "mounts" in patch and _mounts_patch_is_safe(rt, patch):
            locked.discard("mounts")  # an app bind for a not-installed app is not a root change
        if group == "network":
            locked -= _gateway_corrections(rt, patch, current)
        blocked = sorted(k for k, v in patch.items() if k in locked and v != now[k])
        if blocked:
            elsewhere = [why for k, why in own_route_reasons(group).items() if k in blocked]
            raise ApiError(ErrorCode.READ_ONLY, " ".join([f"{group}: {', '.join(blocked)} can't change now", *elsewhere]),
                           {"fields": blocked})  # fmt: skip
        names = [*patch.get("categories", []), *patch.get("libraries", [])] if group == "media" else []
        for n in names:
            try:
                validate_segment(n)
            except ValueError as exc:
                raise ApiError(ErrorCode.VALIDATION_ERROR, "invalid media settings", {"errors": [
                    {"loc": ["media"], "msg": str(exc), "type": "value_error"}]}) from None  # fmt: skip
        before = list(rt.settings.certs.consumers)
        if group == "certs" and "consumers" in patch:  # needs the registry and the certs table
            try:
                swap.validate_consumers(rt, patch["consumers"], before=before)
            except ValueError as exc:
                raise ApiError(ErrorCode.VALIDATION_ERROR, f"invalid certs settings: {exc}") from None
        if group == "edge":
            _check_edge_ports(rt, patch)
        if group == "network" and (target := patch.get("probe_target")) is not None and (
                target != now["probe_target"] and (why := target_error(target))):  # fmt: skip
            # here, not in the model: a value stored before this check must still load
            raise field_errors({"probe_target": [why]}, "invalid network settings")
        if group == "paths" and (folder := patch.get("virtual_root")) and folder != now["virtual_root"]:
            _check_virtual_root(rt, patch, current)
        try:
            rt.store.update(group, patch, actor="operator")
        except ValidationError as exc:  # never echo the input values
            errors = [{"loc": [str(p) for p in e["loc"]], "msg": e["msg"], "type": e["type"]}
                      for e in exc.errors()]  # fmt: skip
            raise ApiError(ErrorCode.VALIDATION_ERROR, f"invalid {group} settings",
                           {"errors": errors}) from None  # fmt: skip
        if group == "certs" and "consumers" in patch:
            swap.queue_membership(rt, before, list(rt.settings.certs.consumers))
        if group == "edge" and rt.settings.edge.remote_access != current.remote_access:
            activity.record(rt.db, actor="operator", action="edge.remote_access", detail={
                "ip": client_ip(request), "before": _ra_audit(current.remote_access),
                "after": _ra_audit(rt.settings.edge.remote_access)})  # fmt: skip
        if group == "auth" and current.shell_enabled and not rt.settings.auth.shell_enabled:
            request.app.state.shell_sessions.close_all("disabled")  # blocks briefly: joins the shells' threads
        extra = _media_apply(rt, current) if group == "media" and (
            list(current.categories), list(current.libraries)) != (
            list(rt.settings.media.categories), list(rt.settings.media.libraries)) else {}  # fmt: skip
        if (group == "observe" and rt.store.get(group).model_dump() != now) or (
                group == "federation" and any(getattr(rt.settings.federation, k) != getattr(current, k)
                                              for k in ("role", "hub_url"))):  # fmt: skip
            _request_observe_sync(rt)  # retention, the alert rules and the push follow the new settings
        if group == "paths" and rt.settings.paths.virtual_library != current.virtual_library:
            _request_clyde_sync(rt)
        if group == "federation" and (now.get("role") == "hub") != (rt.store.get(group).role == "hub"):
            _request_prometheus_redeploy(rt)  # to or from hub: the receiver flag follows the role
        return {**_group_out(rt, group), **extra}

    read.__doc__, write.__doc__ = f"Return the {group} group.", f"Patch the {group} group."
    router.add_api_route(f"/settings/{group}", read, methods=["GET"], response_model=response_model,
                         name=f"get_{group}_settings")  # fmt: skip
    router.add_api_route(f"/settings/{group}", write, methods=["PUT"],
                         response_model=put_model, name=f"put_{group}_settings")  # fmt: skip


for _group in GROUPS:
    _routes(_group)


class OwnershipRequest(BaseModel):
    """Options for the ownership preview and apply."""

    model_config = ConfigDict(extra="forbid")
    cross_mounts: bool = False


class RootScanOut(BaseModel):
    """One root's dry-run numbers."""

    root: str
    entries: int
    wrong: int
    wrong_bytes: int
    samples: list[str]


class OwnershipPreview(BaseModel):
    """The bounded dry run (10,000 entries or 5 s, whichever ends first)."""

    roots: list[RootScanOut]
    entries: int
    wrong: int
    skipped_mounts: int
    truncated: bool


@router.post("/settings/storage/check", response_model=Doctor)
def storage_check(rt: Runtime) -> dict[str, Any]:
    """Run the ``storage.*`` checks."""
    return checks_document(run_checks(rt.check_context, phase="doctor", ids=STORAGE_CHECKS))


@router.post("/settings/storage/layout", response_model=JobAccepted, status_code=202, **_SENSITIVE)
def storage_layout(rt: Runtime, response: Response) -> dict[str, int]:
    """Queue the job that creates the data tree (re-auth needed)."""
    return accepted(response, rt.runner.submit("storage.layout", {}, actor="operator"))


class VirtualLibraryRequest(BaseModel):
    """How the virtual library runs: ``preview`` changes nothing, ``accept`` lets one unusually large change pass."""

    model_config = ConfigDict(extra="forbid")
    preview: bool = False
    accept: bool = False


@router.post("/settings/storage/virtual-library", response_model=JobAccepted, status_code=202, **_SENSITIVE)
def storage_virtual_library(
    rt: Runtime, response: Response, body: VirtualLibraryRequest = VirtualLibraryRequest()
) -> dict[str, int]:  # fmt: skip
    """Queue one run of the virtual library (re-auth needed); a preview works while it is switched off."""
    paths = rt.settings.paths
    if not paths.virtual_root or not (paths.virtual_library or body.preview):
        raise ApiError(ErrorCode.CONFLICT, "the virtual library is switched off")
    return accepted(response, rt.runner.submit("storage.virtual_library", body.model_dump(), actor="operator"))


@router.post("/settings/storage/ownership/preview", response_model=OwnershipPreview)
def ownership_preview(
    rt: Runtime, body: OwnershipRequest = OwnershipRequest()
) -> dict[str, Any]:  # fmt: skip
    """Count wrong-owner entries within the scan budget."""
    s = rt.settings
    roots = ownership.resolve_roots(s, ownership.app_dirs())
    exclude = ownership.excluded_paths(s, ownership.app_excludes())
    report = ownership.scan(roots, s.media.puid, s.media.pgid, cross_mounts=body.cross_mounts,
                            budget=Budget(), exclude=exclude)  # fmt: skip
    return {"roots": [vars(r) for r in report.roots], "entries": report.entries,
            "wrong": report.wrong, "skipped_mounts": report.skipped_mounts,
            "truncated": report.truncated}  # fmt: skip


@router.post("/settings/storage/ownership", response_model=JobAccepted, status_code=202, **_SENSITIVE)
def storage_ownership(
    rt: Runtime, response: Response, body: OwnershipRequest = OwnershipRequest()
) -> dict[str, int]:  # fmt: skip
    """Queue the ownership job (re-auth needed); a second one while it runs is a 409 ``job_conflict``."""
    job_id = rt.runner.submit("storage.ownership", {"cross_mounts": body.cross_mounts},
                              actor="operator")  # fmt: skip
    return accepted(response, job_id)
