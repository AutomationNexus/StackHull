"""``edge`` routes: where the edge (Traefik) stands, and an operator's repair (an ``edge.apply`` job).

Admin session and CSRF like every router. A repair renders the edge files again and installs, starts or redeploys
Traefik; it changes nothing the operator chose, so it needs no re-auth.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from stackhull.api.deps import get_runtime
from stackhull.api.errors import ApiError, ErrorCode
from stackhull.api.routers.apps import EdgeAction, EdgeStateName, JobAccepted, _not_migrating, accepted
from stackhull.core import remote_access
from stackhull.lifecycle import edge
from stackhull.lifecycle.redeploy import LifecycleError

router = APIRouter(prefix="/api")  # the full path lives on the router; see app.ROUTERS
Runtime = Annotated[Any, Depends(get_runtime)]


class EdgeStatus(BaseModel):
    """The edge as ``hull edge status`` shows it.

    ``state`` is ``not_needed`` without ``edge.domain``. ``required``: something is routed through the edge (an
    installed app on the domain or an enabled external route); the ``edge.running`` doctor check fails when it is
    and ``state`` is not ``running``. ``action`` is what a repair would do about it; ``ports_blocked`` says the edge
    ports are held by something else (``reason`` names it).
    """

    domain: str | None
    state: EdgeStateName
    reason: str | None = None
    ports_blocked: bool = False
    action: EdgeAction
    required: bool
    http_port: int
    https_port: int
    routed_apps: list[str] = []
    external_routes: int = 0


@router.get("/edge/status", response_model=EdgeStatus)
def edge_status(rt: Runtime) -> dict[str, Any]:
    """Return where the edge stands, what is routed through it and its ports."""
    found = edge.edge_state(rt)
    apps, external = edge.routed(rt)
    settings = rt.settings.edge
    return {"domain": settings.domain or None, "state": found.state, "reason": found.reason,
            "ports_blocked": found.ports_blocked, "action": found.action, "required": bool(apps or external),
            "http_port": settings.http_port, "https_port": settings.https_port,
            "routed_apps": apps, "external_routes": external}  # fmt: skip


class RemoteAccessStatus(BaseModel):
    """The built-in remote access listener as ``hull edge remote-access status`` shows it.

    ``enabled``/``bind``/``port``/``allow``/``allow_public`` are ``edge.remote_access`` (change them with ``PUT /api/settings/edge``
    and a full ``remote_access`` object; a change needs a recent re-auth from a browser session). ``bound`` says the
    listener is up now and ``error`` why not (``None`` when off or bound). ``hosts`` are the public names the panel
    answers on through it (``<panel_host>.<domain>`` and ``edge.panel_hosts``). ``suggested_bind`` is this host's
    primary LAN IPv4 (the default route's source address), for a form's default. ``route_hints`` are the
    ``hull routes add`` lines to run on the edge site, one per ``edge.panel_hosts`` entry.
    """

    enabled: bool
    bind: str | None = None
    port: int
    allow: list[str] = []
    allow_public: bool = False
    hosts: list[str] = []
    bound: bool = False
    error: str | None = None
    suggested_bind: str | None = None
    route_hints: list[str] = []


@router.get("/edge/remote-access", response_model=RemoteAccessStatus)
def edge_remote_access(rt: Runtime, request: Request) -> dict[str, Any]:
    """Return the remote access setting, whether its listener is bound, and the edge site's route line."""
    settings = rt.settings
    ra = settings.edge.remote_access
    state = getattr(request.app.state, "remote_access", None) or {}
    same = state.get("bind") == (str(ra.bind) if ra.bind else None) and state.get("port") == ra.port
    bound = bool(ra.enabled and same and state.get("bound"))
    error = None
    if ra.enabled and not bound:
        error = (state.get("error") if same else None) or "not bound yet"
    suggested = remote_access.suggest_bind()
    return {"enabled": ra.enabled, "bind": str(ra.bind) if ra.bind else None, "port": ra.port,
            "allow": [str(a) for a in ra.allow], "allow_public": ra.allow_public, "hosts": remote_access.panel_names(settings), "bound": bound,
            "error": error, "suggested_bind": suggested,
            "route_hints": remote_access.route_hints(settings, None if ra.bind else suggested)}  # fmt: skip


@router.post("/edge/repair", response_model=JobAccepted, status_code=202)
def edge_repair(rt: Runtime, response: Response) -> dict[str, int]:
    """Queue ``edge.apply``: render the edge files again, then install, start or redeploy Traefik.

    A host with no ``edge.domain`` has no edge to repair (409), and neither does one in the middle of a migration.
    """
    _not_migrating(rt)
    if not rt.settings.edge.domain:
        raise ApiError(ErrorCode.CONFLICT, "edge.domain is not set, so there is no edge to repair; set a domain first")
    try:
        job_id = edge.queue_repair(rt)
    except LifecycleError as exc:
        raise ApiError(ErrorCode.UNAVAILABLE, str(exc)) from None
    return accepted(response, job_id)
