"""The remote access listener's guard: only the configured edge addresses, only the panel's host names.

Notes
-----
The remote access listener (``edge.remote_access``) serves the same ASGI app as the loopback and bridge listeners,
on a LAN address of this host. Two layers keep it to the configured edge proxies:

* the connection layer (``guarded_protocol``) aborts a TCP connection from any peer outside ``allow`` before a
  byte of HTTP is read (an empty ``allow`` drops everyone: fail closed);
* ``RemoteAccessGuard`` checks the peer again (a bare 403 / close, no detail), refuses any ``Host`` that is not a
  panel host name or an observe ingest host name (400), and rewrites the forwarded headers the way an edge
  route expects: ``X-Forwarded-Proto: https``; ``Host`` and ``X-Forwarded-Host`` keep a non-443 port (the edge's
  own ``https_port``) so the same-origin check matches the browser's ``Origin``; ``X-Forwarded-Port`` is the
  edge's (443 when it sent none); ``X-Forwarded-For`` becomes the last entry the edge sent when that parses as an
  address (the edge appends the client it saw), else the peer.

The allowed peers are trusted like an ``edge.panel_proxies`` entry, but on this listener only: the guard marks the
request scope (``auth.REMOTE_ACCESS_SCOPE``) after its peer check, and ``auth.trusted_peer`` believes that mark;
the same address reaching the bridge listener is not trusted. Every stream re-checks the peer on each message, so
an edge removed from ``allow`` (or remote access turned off) loses an open event stream or WebSocket at once.
The app's own middleware (bridge allowlist, Host allowlist, auth) then runs unchanged.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
from collections.abc import Callable
from typing import Any

from starlette.types import ASGIApp, Receive, Scope, Send

from stackhull.api.auth import REMOTE_ACCESS_SCOPE
from stackhull.api.hosts import split_host
from stackhull.core.logsetup import warn_limited

log = logging.getLogger(__name__)

_REWRITTEN = frozenset({b"host", b"x-forwarded-proto", b"x-forwarded-host", b"x-forwarded-port", b"x-forwarded-for"})


class _Revoked(Exception):
    """The peer of an open stream is no longer allowed: the stream ends."""


def _port(value: str) -> int | None:
    """Return a TCP port number, or ``None`` for anything else."""
    value = value.strip()
    return int(value) if value.isdigit() and 0 < int(value) < 65536 else None


def _last_hop(headers: list[tuple[bytes, bytes]]) -> str | None:
    """Return the last ``X-Forwarded-For`` entry over every such header line when it is an address, else ``None``."""
    joined = ",".join(v.decode("latin-1") for k, v in headers if k == b"x-forwarded-for")
    try:
        return str(ipaddress.ip_address(joined.rsplit(",", 1)[-1].strip()))
    except ValueError:
        return None


def _bare(status: int) -> Callable[[Receive, Send], Any]:
    async def respond(receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-length", b"0"), (b"connection", b"close")]})  # fmt: skip
        await send({"type": "http.response.body", "body": b""})

    return respond


class RemoteAccessGuard:
    """Pure ASGI wrapper for the remote access listener only (never the loopback or bridge listener)."""

    def __init__(self, app: ASGIApp, allowed: Callable[[], frozenset[str]], policy: Any) -> None:
        self.app, self.allowed, self.policy = app, allowed, policy

    def _host_ok(self, name: str) -> bool:
        return bool(name) and (self.policy.panel_name(name) or name in self.policy.ingest_hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Refuse a foreign peer or Host; rewrite the forwarded headers and pass the rest on."""
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)  # lifespan never reaches a peer listener (lifespan="off")
            return
        peer = (scope.get("client") or ("", 0))[0]
        if peer not in self.allowed():
            warn_limited(log, f"remote:{peer}", "remote access: refused a request from %s", peer)
            await self._refuse(scope, receive, send, 403)
            return
        header = next((v.decode("latin-1") for k, v in scope.get("headers", ()) if k == b"host"), "")
        name, port = split_host(header)
        if not self._host_ok(name):
            warn_limited(log, "remote:host", "remote access: refused an unknown Host from %s", peer)
            await self._refuse(scope, receive, send, 400)
            return
        try:
            await self.app(self._rewrite(scope, name, port, peer), self._receive(receive, peer, scope["type"]),
                           self._send(send, peer))  # fmt: skip
        except _Revoked:
            warn_limited(log, f"remote-cut:{peer}", "remote access: closed a stream from %s (no longer allowed)", peer)

    def _still_allowed(self, peer: str) -> bool:
        try:
            return peer in self.allowed()
        except Exception:  # a settings read that fails closes the stream
            return False

    def _receive(self, receive: Receive, peer: str, kind: str) -> Receive:
        async def checked() -> Any:
            message = await receive()
            if self._still_allowed(peer):
                return message
            return {"type": "websocket.disconnect", "code": 1008} if kind == "websocket" else {"type": "http.disconnect"}

        return checked

    def _send(self, send: Send, peer: str) -> Send:
        async def checked(message: Any) -> None:
            if not self._still_allowed(peer):
                raise _Revoked
            await send(message)

        return checked

    @staticmethod
    def _rewrite(scope: Scope, name: str, port: str, peer: str) -> Scope:
        headers = list(scope.get("headers", ()))
        kept = [(k, v) for k, v in headers if k not in _REWRITTEN]
        edge_port = _port(next((v for k, v in headers if k == b"x-forwarded-port"), b"").decode("latin-1"))
        host_port = _port(port) or edge_port
        host = (name if host_port in (None, 443) else f"{name}:{host_port}").encode("latin-1")
        kept += [(b"host", host), (b"x-forwarded-proto", b"https"), (b"x-forwarded-host", host),
                 (b"x-forwarded-port", str(edge_port or host_port or 443).encode()),
                 (b"x-forwarded-for", (_last_hop(headers) or peer).encode("latin-1"))]  # fmt: skip
        return {**scope, "headers": kept, REMOTE_ACCESS_SCOPE: True}

    @staticmethod
    async def _refuse(scope: Scope, receive: Receive, send: Send, status: int) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await _bare(status)(receive, send)


def guarded_protocol(base: type[asyncio.Protocol], allowed: Callable[[], frozenset[str]]) -> type[asyncio.Protocol]:
    """Return an HTTP protocol class that aborts a connection from a peer outside ``allowed()`` at once.

    The base class sets itself up first (so its ``connection_lost`` bookkeeping holds), then the transport is
    aborted before any request bytes are read; no response is ever written to a refused peer.
    """

    def connection_made(self: Any, transport: asyncio.Transport) -> None:
        base.connection_made(self, transport)
        peer = (transport.get_extra_info("peername") or ("",))[0]
        try:
            ok = peer in allowed()
        except Exception:  # a settings read that fails closes the door
            ok = False
        if not ok:
            warn_limited(log, f"remote-conn:{peer}", "remote access: dropped a connection from %s", peer)
            transport.abort()

    return type(f"RemoteAccess{base.__name__}", (base,), {"connection_made": connection_made})
