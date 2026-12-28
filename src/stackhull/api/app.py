"""ASGI app factory: ``/api`` plus the built SPA served at ``/``."""

from __future__ import annotations

import os
import pathlib
import threading
from typing import Any

import anyio
from fastapi import APIRouter, Depends, FastAPI
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import HTTPConnection
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from stackhull import __version__
from stackhull.api.deps import bind_runtime, require_admin, require_csrf
from stackhull.api.errors import SECURITY_HEADERS, ErrorCode, error_response, register_error_handlers
from stackhull.api.bridge import BridgeAllowlist
from stackhull.api.hosts import INGEST_PATHS, HostAllowlist, HostPolicy
from stackhull.api.lifespan import lifespan
from stackhull.api.reqid import RequestId
from stackhull.api.shell_sessions import ShellSessions
from stackhull.api.sse import StreamLimiter
from stackhull.api.auth import hsts_headers
from stackhull.core.auth import LoginLimiter
from stackhull.core.brand import PRODUCT_NAME
from stackhull.core.hoststats import HostStats
from stackhull.api.routers import (
    acme,
    activity,
    app_settings,
    apps,
    auth,
    backups,
    certs,
    cleanup,
    credentials,
    custom_apps,
    dns,
    edge,
    exec as exec_routes,
    external_routes,
    forwards,
    generation_upgrade,
    jobs,
    library_report,
    links,
    metrics,
    migrate,
    network,
    notifications,
    observe,
    observe_agents,
    observe_ingest,
    packs,
    registries,
    self_update,
    settings,
    setup,
    stacks,
    stalwart,
    switches,
    system,
    updates,
    vpn,
)

STATIC_DIR = pathlib.Path(__file__).resolve().parent.parent / "web" / "static"


class SpaStaticFiles(StaticFiles):
    """``StaticFiles(html=True)`` plus an ``index.html`` fallback for client routes."""

    async def get_response(self, path: str, scope: Scope):
        """Serve a static file, falling back to ``index.html`` for client routes.

        Parameters
        ----------
        path : str
            Requested path relative to the mount.
        scope : Scope
            The ASGI scope.

        Returns
        -------
        Response
            The file response, or the SPA index for unmatched non-asset routes.
        """
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            base = os.path.basename(path)
            if exc.status_code != 404 or path.replace(os.sep, "/").startswith(("assets/", "api/")) or (
                "." in base and base != "index.html"
            ):
                raise
            full_path, stat_result = await anyio.to_thread.run_sync(
                self.lookup_path, "index.html"
            )
            return self.file_response(full_path, stat_result, scope)


class SecurityHeaders:
    """Pure ASGI middleware: the fixed response headers; ``/api/`` is never cached."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Add the headers to every HTTP response start."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        api = scope.get("path", "").startswith("/api/")

        async def wrapped(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                present = {k.lower() for k, _ in headers}
                extra = {**SECURITY_HEADERS, **await hsts_headers(HTTPConnection(scope))}
                if api:
                    extra["Cache-Control"] = "no-store"
                for key, value in extra.items():
                    if key.lower().encode() not in present:
                        headers.append((key.lower().encode(), value.encode()))
            await send(message)

        await self.app(scope, receive, wrapped)


# The largest text a panel form sends is 256 KiB (a compose file or a routes file); JSON escaping can make that up to
# six times longer.
MAX_BODY = 4 * 1024 * 1024


class BodyLimit:
    """Pure ASGI middleware: 413 for a request body over ``MAX_BODY``, before any login check reads it.

    FastAPI reads the whole body into memory before it runs a route's login check. A body that names no length is
    counted while it arrives. The observe push routes check the caller first and have their own cap.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Refuse by ``Content-Length``, else pass the request on with a counted body."""
        if scope["type"] != "http" or scope.get("path", "") in INGEST_PATHS:
            await self.app(scope, receive, send)
            return
        length = HTTPConnection(scope).headers.get("content-length", "")
        if length.isdecimal() and int(length[:20]) > MAX_BODY:
            response = error_response(ErrorCode.TOO_LARGE, "the request body is too large")
            await response(scope, receive, send)
            return
        got = 0

        async def counted() -> Message:
            nonlocal got
            message = await receive()
            got += len(message.get("body") or b"")
            if got > MAX_BODY:
                raise StarletteHTTPException(413)  # the reader stops here; the error handler answers
            return message

        await self.app(scope, counted, send)


# Every API router, in include order; later WPs append. Each router carries its own `/api`
# prefix and is included without one: FastAPI 0.143 includes routers lazily, so `app.routes`
# no longer lists their routes and `scope["route"].path` is the router's own path, which
# PUBLIC_ROUTES must match in full.
ROUTERS: tuple[APIRouter, ...] = (
    system.router, activity.router, apps.router, jobs.router, settings.router, auth.router,
    setup.router, acme.router, certs.router, migrate.router, network.router, updates.router,
    backups.router, registries.router, packs.router, links.router, cleanup.router, library_report.router,
    notifications.router, credentials.router, app_settings.router,
    custom_apps.router, exec_routes.router, self_update.router, vpn.router, forwards.router,
    external_routes.router, dns.router, switches.router, stalwart.router, generation_upgrade.router,
    stacks.router, edge.router, metrics.router,
    observe.router, observe_agents.router, observe_ingest.router,
)


def api_routes() -> list[APIRoute]:
    """Every API route with its full path, whatever FastAPI does with `app.routes`."""
    return [r for router in ROUTERS for r in router.routes if isinstance(r, APIRoute)]


def create_app(runtime: Any = None) -> FastAPI:
    """Create the ASGI application; building it has no side effects.

    ``runtime`` is for tests (the lifespan then borrows it instead of opening one).
    """
    app = FastAPI(
        title=PRODUCT_NAME, version=__version__, lifespan=lifespan,
        docs_url=None, redoc_url=None, openapi_url=None,
        dependencies=[Depends(require_admin), Depends(require_csrf)],
    )  # fmt: skip
    app.state.runtime = None
    app.state.bridge_up = False
    app.state.remote_access = None  # the remote access listener's state (listeners.RemoteAccessSupervisor)
    app.state.listen = None
    app.state.port = None
    app.state.host_policy = HostPolicy()
    app.state.doctor_lock = threading.Lock()
    app.state.host_stats = HostStats()
    app.state.log_streams = StreamLimiter()
    app.state.shell_sessions = ShellSessions()
    app.state.stats_sampler = None  # made on the first stats poll
    app.state.limiter = LoginLimiter()
    register_error_handlers(app)
    for router in ROUTERS:
        app.include_router(router)
    app.add_middleware(BodyLimit)  # innermost: a refused host or bridge peer never gets this far
    app.add_middleware(BridgeAllowlist)  # the bridge listener serves three paths to a non-Traefik peer
    app.add_middleware(HostAllowlist, policy=app.state.host_policy)
    app.add_middleware(SecurityHeaders)
    app.add_middleware(RequestId)  # last added = outermost
    if runtime is not None:
        bind_runtime(app, runtime)
        app.state.owns_runtime = False
    if (STATIC_DIR / "index.html").is_file():
        app.mount("/", SpaStaticFiles(directory=str(STATIC_DIR), html=True), name="spa")
    return app
