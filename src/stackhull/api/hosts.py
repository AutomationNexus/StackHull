"""The ``Host`` allowlist against DNS rebinding."""

from __future__ import annotations

import logging
from typing import Any

from starlette.types import ASGIApp, Receive, Scope, Send

from stackhull.api.errors import ErrorCode, error_response
from stackhull.core import naming
from stackhull.core.logsetup import warn_limited
from stackhull.core.redaction import redact

log = logging.getLogger(__name__)

LOOPBACK_ADDR = "127.0.0.1"
LOOPBACK_NAMES = frozenset({"127.0.0.1", "localhost", "[::1]"})
ACME_PREFIX = "/.well-known/acme-challenge/"
# The observe push ingest routes: public (a per-agent bearer token, no session), and the only paths an ingest
# host (``observe.ingest_hosts``) answers.
INGEST_METRICS_PATH = "/api/observe/ingest/metrics"
INGEST_LOGS_PATH = "/api/observe/ingest/logs"
INGEST_PATHS = frozenset({INGEST_METRICS_PATH, INGEST_LOGS_PATH})


def split_host(value: str) -> tuple[str, str]:
    """Split a ``Host`` header into a lower-case name and a port ('' when absent)."""
    value = value.strip().lower()
    if value.startswith("["):  # an IPv6 literal keeps its brackets
        name, _, rest = value.partition("]")
        return name + "]", rest.lstrip(":")
    name, _, port = value.partition(":")
    return name, port


def is_loopback(scope: Scope) -> bool:
    """Return True when the request arrived on the loopback listener (any non-loopback is the bridge)."""
    server = scope.get("server")
    return bool(server) and server[0] == LOOPBACK_ADDR


class HostPolicy:
    """What the bridge listener accepts; refreshed from the ``edge`` settings."""

    def __init__(self) -> None:
        self.domain: str | None = None
        self.panel_host = naming.PANEL_HOST_DEFAULT
        self.panel_hosts: frozenset[str] = frozenset()
        self.ingest_hosts: frozenset[str] = frozenset()

    def refresh(self, settings: Any) -> None:
        """Re-read the edge domain, panel host, extra panel hostnames and the observe ingest hostnames."""
        edge = settings.edge
        self.domain = edge.domain
        self.panel_host = getattr(edge, "panel_host", None) or naming.PANEL_HOST_DEFAULT
        self.panel_hosts = frozenset(getattr(edge, "panel_hosts", None) or ())
        observe = getattr(settings, "observe", None)
        self.ingest_hosts = frozenset(str(h).lower() for h in (getattr(observe, "ingest_hosts", None) or ()))

    def _panel_name(self, name: str) -> bool:
        return bool(self.domain and name == f"{self.panel_host}.{self.domain}") or name in self.panel_hosts

    def panel_name(self, header: str | None) -> bool:
        """Return True when a ``Host`` header names the panel (the panel host or an ``edge.panel_hosts`` entry)."""
        return bool(header) and self._panel_name(split_host(header)[0])

    def ingest_only(self, header: str | None, scope: Scope) -> bool:
        """Return True when the request names an ingest host (bridge listener only) that is not a panel name.

        Such a request may reach the ingest paths and nothing else. A name that is both wins as a panel name, so a
        misconfiguration can never lock the panel out.
        """
        if not header or is_loopback(scope) or not self.ingest_hosts:
            return False
        name, _ = split_host(header)
        return name in self.ingest_hosts and not self._panel_name(name)

    def allows(self, header: str | None, scope: Scope) -> bool:
        """Decide for one request from its ``Host`` header, listener and path."""
        if not header:
            return False
        name, port = split_host(header)
        if is_loopback(scope):
            return name in LOOPBACK_NAMES
        server = scope.get("server") or ("", 0)
        domain = self.domain
        if header.strip().lower() == f"{server[0]}:{server[1]}":
            return True
        if self._panel_name(name):  # incl. a hostname a reverse proxy forwards (edge.panel_hosts)
            return True
        if name in self.ingest_hosts:  # the ingest paths only (HostAllowlist)
            return True
        return bool(
            domain and scope.get("path", "").startswith(ACME_PREFIX)
            and (name == domain or name.endswith("." + domain))
        )


def ingest_host_path(scope: Scope) -> bool:
    """Whether an ingest host may reach this path: the ingest routes, and a GET/HEAD of an ACME http-01 challenge.

    The challenge stays reachable so a certificate for the ingest hostname can still be issued and renewed.
    """
    if scope["type"] != "http":
        return False
    path = scope.get("path", "")
    if path in INGEST_PATHS:
        return True
    return path.startswith(ACME_PREFIX) and scope.get("method", "") in ("GET", "HEAD")


class HostAllowlist:
    """Pure ASGI middleware: answer 400 ``bad_host`` before routing, and 404 off the ingest paths (and ACME) on an ingest host."""

    def __init__(self, app: ASGIApp, policy: HostPolicy) -> None:
        self.app, self.policy = app, policy

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass allowed requests on; reject the rest."""
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        header = next((v.decode("latin-1") for k, v in scope["headers"] if k == b"host"), None)
        if self.policy.allows(header, scope):
            if self.policy.ingest_only(header, scope) and not ingest_host_path(scope):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                response = error_response(ErrorCode.NOT_FOUND, "not found")
                await response(scope, receive, send)
                return
            await self.app(scope, receive, send)
            return
        shown = redact((header or "")[:100])
        warn_limited(log, f"host:{shown}", "rejected Host %r", shown)
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        response = error_response(ErrorCode.BAD_HOST, "unexpected Host header")
        await response(scope, receive, send)
