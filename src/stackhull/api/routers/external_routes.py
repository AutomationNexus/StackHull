"""External route routes: operator-managed edge routes to backends that are not StackHull apps.

Admin session and CSRF like every router. A route served without the StackHull login (``auth: none``)
exposes a backend to the internet, so creating one, or any change whose result is ``auth: none``,
needs a recent re-auth; a delete or an ``sso`` route does not.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from stackhull.api.auth import require_recent_reauth
from stackhull.api.deps import get_runtime
from stackhull.api.errors import ApiError, ErrorCode, field_errors
from stackhull.lifecycle import external_routes as ext
from stackhull.lifecycle import external_routes_file as rfile

router = APIRouter(prefix="/api/edge/external-routes")  # the full path lives on the router; see app.ROUTERS
Runtime = Annotated[Any, Depends(get_runtime)]
Auth = Literal["sso", "none"]
HostLabel = Annotated[str, Field(max_length=63)]  # one DNS label


class ExternalRouteOut(BaseModel):
    """One route as the operator reads it; ``fqdn`` is null and ``pending`` true without ``edge.domain``."""

    host: str
    fqdn: str | None
    backend_url: str
    tls_verify: bool
    auth: Auth
    enabled: bool
    source: Literal["operator", "migrate"]
    pending: bool
    conflict: str | None  # who else serves this host (an enabled route is then not served), or null


class ExternalRouteCreate(BaseModel):
    """``POST`` body; a new route defaults to the StackHull login (SSO)."""

    model_config = ConfigDict(extra="forbid")

    host: str
    backend_url: str
    tls_verify: bool = True
    auth: Auth = "sso"
    enabled: bool = True


class ExternalRouteUpdate(BaseModel):
    """``PUT`` body: only the fields to change; the host is the identity (rename = delete + create)."""

    model_config = ConfigDict(extra="forbid")

    backend_url: str | None = None
    tls_verify: bool | None = None
    auth: Auth | None = None
    enabled: bool | None = None


class ExternalRoutesImport(BaseModel):
    """``POST /import`` body: a routes file (StackHull or Traefik YAML); ``apply`` false only previews."""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(max_length=256 * 1024)
    on_existing: Literal["skip", "update"] = "skip"
    apply: bool = False
    hosts: list[HostLabel] | None = Field(default=None, max_length=500)  # None: every importable row


class ImportRowOut(BaseModel):
    """One route of the file and what the import does (or did) with it."""

    host: str
    backend_url: str | None
    tls_verify: bool
    auth: Auth
    enabled: bool
    status: str
    reason: str | None
    owner: str | None
    no_login: bool
    ref: str = ""  # where in the file the route is (``routes[3]``, ``tcp router ssh``); shown when there is no host


class ExternalRoutesImportOut(BaseModel):
    """The rows; ``applied``, ``failed`` and ``counts`` are set only after an apply."""

    rows: list[ImportRowOut]
    applied: list[str] | None = None
    failed: list[str] | None = None
    counts: dict[str, int] | None = None


def _out(rt: Any, r: ext.ExternalRoute, owners: dict[str, str]) -> dict[str, Any]:
    domain = rt.settings.edge.domain
    return {"host": r.host, "fqdn": f"{r.host}.{domain}" if domain else None, "backend_url": r.backend_url,
            "tls_verify": r.tls_verify, "auth": r.auth, "enabled": r.enabled, "source": r.source,
            "pending": not domain, "conflict": ext.conflict(r, owners)}  # fmt: skip


def _invalid(exc: ext.ExternalRouteError) -> ApiError:
    return field_errors({f"body.{exc.field}": [str(exc)]}, "invalid external route")


@router.get("", response_model=list[ExternalRouteOut])
def list_external_routes(rt: Runtime) -> list[dict[str, Any]]:
    """Return every external route, by host."""
    owners = ext.host_owners(rt)
    return [_out(rt, r, owners) for r in ext.list_routes(rt.db)]


@router.post("", response_model=ExternalRouteOut, status_code=201)
def create_external_route(body: ExternalRouteCreate, rt: Runtime, request: Request) -> dict[str, Any]:
    """Create a route; 409 when the host is taken. Always needs a recent re-auth (a new backend target)."""
    require_recent_reauth(request)
    try:
        r = ext.create_route(rt, body.host, body.backend_url, tls_verify=body.tls_verify, auth=body.auth,
                             enabled=body.enabled)  # fmt: skip
    except ext.ExternalRouteError as exc:
        raise _invalid(exc) from None
    except ext.RouteConflict as exc:
        raise ApiError(ErrorCode.CONFLICT, str(exc), {"field": "host"}) from None
    return _out(rt, r, ext.host_owners(rt))


@router.put("/{host}", response_model=ExternalRouteOut)
def update_external_route(host: str, body: ExternalRouteUpdate, rt: Runtime, request: Request) -> dict[str, Any]:
    """Change a route's backend, verification, login or enabled flag.

    A new backend URL or a result with ``auth: none`` needs a recent re-auth.
    """
    old = ext.get_route(rt.db, host)
    if old is None:
        raise ApiError(ErrorCode.NOT_FOUND, "no such external route")
    moved = body.backend_url is not None and body.backend_url != old.backend_url
    if moved or (body.auth or old.auth) == "none":
        require_recent_reauth(request)
    try:
        r = ext.update_route(rt, host, backend_url=body.backend_url, tls_verify=body.tls_verify, auth=body.auth,
                             enabled=body.enabled)  # fmt: skip
    except ext.ExternalRouteError as exc:
        raise _invalid(exc) from None
    except ext.RouteNotFound:
        raise ApiError(ErrorCode.NOT_FOUND, "no such external route") from None
    return _out(rt, r, ext.host_owners(rt))


@router.delete("/{host}", status_code=204)
def delete_external_route(host: str, rt: Runtime) -> Response:
    """Remove a route."""
    try:
        ext.delete_route(rt, host)
    except ext.RouteNotFound:
        raise ApiError(ErrorCode.NOT_FOUND, "no such external route") from None
    return Response(status_code=204)


@router.post("/import", response_model=ExternalRoutesImportOut)
def import_external_routes(body: ExternalRoutesImport, rt: Runtime, request: Request) -> dict[str, Any]:
    """Preview a routes file, or with ``apply`` write its importable rows (recent re-auth, one edge apply)."""
    if body.apply:
        require_recent_reauth(request)
    try:
        if body.apply:
            res = rfile.apply(rt, body.content, body.hosts, body.on_existing)
            return {"rows": [r.as_dict() for r in res.rows], "applied": res.applied, "failed": res.failed,
                    "counts": res.counts}  # fmt: skip
        rows = rfile.plan(rt, rfile.parse(body.content, rt.settings.edge.domain), body.on_existing)
    except rfile.RoutesFileError as exc:  # its messages never carry the file's text
        raise field_errors({"body.content": [str(exc)]}, "invalid routes file") from None
    return {"rows": [r.as_dict() for r in rows]}


@router.get("/export")
def export_external_routes(rt: Runtime) -> Response:
    """Download every route as a StackHull routes file."""
    return Response(rfile.export(rt), media_type="application/yaml",
                    headers={"Content-Disposition": "attachment; filename=external-routes.yml",
                             "Cache-Control": "no-store"})  # fmt: skip
