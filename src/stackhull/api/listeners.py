"""The manager's listeners: loopback always, the bridge gateway once it exists, and remote access when enabled.

No wildcard address is ever bound. A LAN address is bound only for remote access (``edge.remote_access``,
off by default): the operator names the address, and that listener serves the configured edge addresses
only (``api.remote_access``). The gateway listener follows the configured network: it is closed again when
the network goes away (a migration rollback resets an adopted v1 network) or moves to a new gateway. The
remote access listener follows its setting the same way. Loopback is never touched.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import logging
import os
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import uvicorn

from stackhull.cli.output import warn
from stackhull.core import remote_access
from stackhull.core.runtime import BootstrapError, bridge_endpoint, load_bootstrap_config

log = logging.getLogger(__name__)

LOOPBACK = "127.0.0.1"
BRIDGE_RETRY_SECONDS = 30


def bind_socket(host: str, port: int) -> socket.socket:
    """Bind a non-blocking TCP socket; ``OSError`` when the address is unavailable."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "posix":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        sock.set_inheritable(True)
    except OSError:
        sock.close()
        raise
    return sock


class _Server(uvicorn.Server):
    """A uvicorn server whose exit also stops its peers (one signal handler for all)."""

    peers: list[uvicorn.Server]

    def __init__(self, config: uvicorn.Config, *, owns_signals: bool = True) -> None:
        super().__init__(config)
        self.peers, self._owns_signals = [], owns_signals

    def handle_exit(self, sig: int, frame: Any) -> None:
        """Stop this server and every peer."""
        for peer in self.peers:
            peer.should_exit = True
        super().handle_exit(sig, frame)

    def capture_signals(self):  # type: ignore[override]
        """Only the loopback server installs signal handlers."""
        return super().capture_signals() if self._owns_signals else contextlib.nullcontext()


@dataclass
class ListenOpts:
    """What the lifespan needs to run the bridge listener (injectable for tests)."""

    port: int
    sock_factory: Callable[[str, int], socket.socket] = bind_socket
    server_factory: Callable[[Any, socket.socket], Any] | None = None
    retry: float = BRIDGE_RETRY_SECONDS
    peers: list[uvicorn.Server] = field(default_factory=list)
    remote_server_factory: Callable[[Any, socket.socket], Any] | None = None


def _bridge_server(app: Any, sock: socket.socket) -> uvicorn.Server:
    config = uvicorn.Config(app, lifespan="off", log_config=None)
    return _Server(config, owns_signals=False)


class BridgeSupervisor:
    """Keeps the gateway listener in step with the network: at start, after a setup or rollback, every 30 s."""

    POKE_KINDS = frozenset({"system.setup", "migrate.rollback"})

    def __init__(self, app: Any, runtime: Any, opts: ListenOpts) -> None:
        self.app, self.runtime, self.opts = app, runtime, opts
        self.server: Any = None
        self._sock: socket.socket | None = None
        self._endpoint: tuple[str, int] | None = None
        self._serving: asyncio.Task | None = None
        self._tasks: list[asyncio.Task] = []
        self._warned = False

    def start(self) -> None:
        """Start supervising on the running loop."""
        self._loop = asyncio.get_running_loop()
        self._poke = asyncio.Event()
        self.runtime.runner.add_listener(self._on_job)
        self._tasks.append(asyncio.create_task(self._run()))

    def _on_job(self, event: Any) -> None:  # runs in a job thread
        if event.type != "status" or event.data.get("status") != "succeeded":
            return
        if self.runtime.runner.get(event.job_id).kind in self.POKE_KINDS:
            self._loop.call_soon_threadsafe(self._poke.set)

    def try_bind(self) -> bool:
        """Try once; True when the bridge listener is up."""
        if self.server is not None:
            return True
        endpoint = self._target()
        if endpoint is None:
            return False  # no network yet
        try:
            sock = self.opts.sock_factory(*endpoint)
        except OSError as exc:
            level = logging.DEBUG if self._warned else logging.WARNING
            self._warned = True
            self._bind_failed(endpoint, exc)
            log.log(level, "%s %s:%s not bound: %s", self.NAME, *endpoint, self._hint(exc))
            return False
        self.server, self._sock, self._endpoint = self._make_server(sock), sock, endpoint
        self._serving = asyncio.create_task(self.server.serve(sockets=[sock]))
        self._tasks.append(self._serving)
        self.opts.peers.append(self.server)  # the one signal handler stops it too
        self._set_up(True)
        log.info("%s bound on %s:%s", self.NAME, *endpoint)
        return True

    NAME = "bridge listener"

    def _target(self) -> tuple[str, int] | None:
        """Where this listener should be bound now, or ``None`` for nowhere."""
        return bridge_endpoint(self.runtime, self.opts.port)

    def _make_server(self, sock: socket.socket) -> Any:
        return (self.opts.server_factory or _bridge_server)(self.app, sock)

    def _set_up(self, up: bool) -> None:
        self.app.state.bridge_up = up

    def _bind_failed(self, endpoint: tuple[str, int], exc: OSError) -> None:
        """Note a failed bind (the bridge only logs it)."""

    @staticmethod
    def _hint(exc: OSError) -> Any:
        return "Docker has not brought the bridge up yet" if exc.errno == errno.EADDRNOTAVAIL else exc

    async def drop(self) -> None:
        """Close the gateway listener (only it): stop its server, then close its socket."""
        server, sock, task, endpoint = self.server, self._sock, self._serving, self._endpoint
        if server is None:
            return
        self.server = self._sock = self._serving = self._endpoint = None
        self._set_up(False)
        with contextlib.suppress(ValueError):
            self.opts.peers.remove(server)
        server.should_exit = True
        if task is not None:
            done, _ = await asyncio.wait([task], timeout=5)
            if not done:
                task.cancel()
        if sock is not None:
            sock.close()
        self._warned = False
        log.info("%s on %s:%s closed: %s", self.NAME, *endpoint, self.CLOSED_WHY)

    CLOSED_WHY = "the network no longer has that gateway"

    async def reconcile(self) -> bool:
        """Drop a listener whose gateway is no longer configured, then bind; True when one is up."""
        if self.server is not None and self._target() != self._endpoint:
            await self.drop()
        return self.try_bind()

    async def _run(self) -> None:
        while True:
            self._poke.clear()
            try:
                await self.reconcile()
            except Exception:  # a settings read that fails must not end the supervision
                log.exception("%s check failed", self.NAME)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._poke.wait(), self.opts.retry)

    async def stop(self) -> None:
        """Stop the supervisor and the bridge server."""
        if self.server is not None:
            self.server.should_exit = True
        if self._tasks:
            self._tasks[0].cancel()  # the supervisor loop; the server drains on should_exit
            _, pending = await asyncio.wait(self._tasks, timeout=5)
            for task in pending:
                task.cancel()
        self._set_up(False)
        if self._sock is not None:
            self._sock.close()


def _remote_server(app: Any, sock: socket.socket, allowed: Callable[[], frozenset[str]]) -> uvicorn.Server:
    from uvicorn.protocols.http.auto import AutoHTTPProtocol

    from stackhull.api.remote_access import RemoteAccessGuard, guarded_protocol

    guarded = RemoteAccessGuard(app, allowed, app.state.host_policy)
    config = uvicorn.Config(guarded, lifespan="off", log_config=None, proxy_headers=False,
                            http=guarded_protocol(AutoHTTPProtocol, allowed))  # fmt: skip
    return _Server(config, owns_signals=False)


class RemoteAccessSupervisor(BridgeSupervisor):
    """Keeps the remote access listener in step with ``edge.remote_access``: at start, on an edge change, every 30 s.

    A bind that fails (the address is not on this host, the port is taken) is logged once and retried; it never
    stops the panel. The state (bound, or why not) is on ``app.state.remote_access`` for the API and recorded in
    ``runtime_state`` for ``hull doctor``.
    """

    NAME = "remote access listener"
    CLOSED_WHY = "remote access was turned off or moved"

    def __init__(self, app: Any, runtime: Any, opts: ListenOpts) -> None:
        super().__init__(app, runtime, opts)
        self.allow: frozenset[str] = frozenset()
        self._state: dict[str, Any] | None = None
        self._recorded: dict[str, Any] | None = None
        self._recorded_at = float("-inf")
        self._error: str | None = None

    def allowed(self) -> frozenset[str]:
        """Return the edge addresses that may connect now (cached; refreshed on every edge settings change)."""
        return self.allow

    def start(self) -> None:
        """Start supervising on the running loop; an ``edge`` settings change pokes it."""
        self._loop = asyncio.get_running_loop()
        self._poke = asyncio.Event()
        self.allow = remote_access.allowed(self.runtime.settings)
        self.runtime.store.add_listener(self._on_settings)
        self._tasks.append(asyncio.create_task(self._run()))

    def _on_settings(self, group: str, changed: list[str], actor: str) -> None:  # any thread
        if group not in ("edge", "network"):
            return
        try:
            self.allow = remote_access.allowed(self.runtime.settings)
        except Exception:
            self.allow = frozenset()  # fail closed until the next read
        with contextlib.suppress(RuntimeError):  # the loop is gone at shutdown
            self._loop.call_soon_threadsafe(self._poke.set)

    def _target(self) -> tuple[str, int] | None:
        settings = self.runtime.settings
        clash = remote_access.conflict(settings, self.opts.port)
        if clash:
            self._error = clash
            return None
        return remote_access.endpoint(settings)

    def _make_server(self, sock: socket.socket) -> Any:
        if self.opts.remote_server_factory is not None:
            return self.opts.remote_server_factory(self.app, sock)
        return _remote_server(self.app, sock, self.allowed)

    def _set_up(self, up: bool) -> None:
        if up:
            self._error = None

    def _bind_failed(self, endpoint: tuple[str, int], exc: OSError) -> None:
        self._error = exc.strerror or str(exc) or type(exc).__name__

    @staticmethod
    def _hint(exc: OSError) -> Any:
        if exc.errno == errno.EADDRNOTAVAIL:
            return "the address is not on this host"
        return "the port is already in use" if exc.errno == errno.EADDRINUSE else exc

    async def reconcile(self) -> bool:
        """Follow the setting, then publish and record the state when it changed."""
        self._error = None
        self.allow = remote_access.allowed(self.runtime.settings)
        up = await super().reconcile()
        ra = remote_access.settings_of(self.runtime.settings)
        if ra is None or not ra.enabled:
            state = None
        else:
            state = {"bound": up, "bind": str(ra.bind), "port": int(ra.port), "error": None if up else self._error}
        self._state = state
        self.app.state.remote_access = state
        stale = state is not None and time.monotonic() - self._recorded_at >= remote_access.REFRESH_SECONDS
        if state != self._recorded or stale:  # re-recorded while on, so the doctor can tell a stopped process
            try:
                await asyncio.to_thread(remote_access.record, self.runtime.db, state)
                self._recorded, self._recorded_at = state, time.monotonic()
            except Exception:
                log.warning("could not record the remote access listener state")
        return up

    def _abort_connections(self) -> None:
        """Abort every connection the listener accepted (open event streams and WebSockets included)."""
        state = getattr(self.server, "server_state", None)
        for conn in list(getattr(state, "connections", None) or ()):
            transport = getattr(conn, "transport", None)
            if transport is not None:
                with contextlib.suppress(Exception):
                    transport.abort()

    async def drop(self) -> None:
        """Close the listener and every connection it accepted: a moved or disabled listener keeps no stream."""
        self._abort_connections()
        await super().drop()

    async def stop(self) -> None:
        """Stop the supervisor and the listener."""
        with contextlib.suppress(Exception):
            self.runtime.store.remove_listener(self._on_settings)
        self._abort_connections()
        await super().stop()
        self.app.state.remote_access = None
        if self._recorded is not None:  # a stopped process is not listening: the doctor must not say it is
            try:
                await asyncio.to_thread(remote_access.record, self.runtime.db, None)
            except Exception:
                log.warning("could not clear the remote access listener state")


def serve(
    port: int | None = None, *, sock_factory: Callable[[str, int], socket.socket] = bind_socket,
    server_factory: Callable[[uvicorn.Config, ListenOpts], Any] | None = None,
    bridge_server_factory: Callable[[Any, socket.socket], Any] | None = None,
) -> int:  # fmt: skip
    """Run ``hull serve``: bind loopback first, then serve until a signal. Returns an exit code."""
    from stackhull.api.app import create_app
    from stackhull.core.logsetup import configure_logging

    configure_logging()
    try:
        port = port if port is not None else load_bootstrap_config().port
    except BootstrapError as exc:
        warn(str(exc))
        return 1
    try:
        sock = sock_factory(LOOPBACK, port)
    except OSError as exc:
        warn(f"cannot bind {LOOPBACK}:{port}: {exc.strerror or type(exc).__name__}")
        return 1
    app = create_app()
    opts = ListenOpts(port, sock_factory, bridge_server_factory)
    app.state.port, app.state.listen = port, opts
    config = uvicorn.Config(app, lifespan="on", log_config=None)  # uvicorn's loggers propagate to our root handler
    server = server_factory(config, opts) if server_factory else _Server(config)
    if isinstance(server, _Server):
        server.peers = opts.peers
    try:
        server.run(sockets=[sock])
    finally:
        sock.close()
    return 0
