"""Observe routes: the target list with credential presence, a target's stored credential, an on-demand scrape sync and a target check.

Notes
-----
The target list itself is the ``observe`` settings group (``/api/settings/observe``). These routes
hold what settings never do: a target's credential (a basic-auth password, a bearer value or a PVE
API token value), stored as ``secrets/observe-target-<id>`` and never returned by any route. Storing or
removing a credential and the target check (which sends it) need a recent re-auth from a panel session;
the local token (the CLI) passes.

``POST /api/observe/targets/{id}/test`` first builds the target's scrape file (and its pve-exporter
module) offline, exactly as the sync would, then probes the target once from this host: one GET, no
proxy from the environment, no redirects, a bounded read and one deadline (``PROBE_DEADLINE_S``) for
the connect and every read together, so a target that answers a byte at a time cannot hold the
request. Name resolution runs in the same worker, so the deadline bounds it too.

The probe never reaches this host or a link-local service: every address the target's name resolves to is
checked first (loopback, link-local, unspecified and multicast addresses, also IPv4-mapped, are refused), and
the connection goes to one of exactly those checked addresses, never to a second lookup, so a name that
answers differently the next time (DNS rebinding) cannot move the probe afterwards. TLS still verifies the
certificate against the name and the ``Host`` header carries the name.
Its ``detail`` is built from fixed phrases and the HTTP status, never from the credential or the
target's body text.
"""

from __future__ import annotations

import base64
import http.client
import ipaddress
import json
import logging
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, field_validator

from stackhull.api.auth import require_recent_reauth
from stackhull.api.deps import get_runtime
from stackhull.api.errors import ApiError, ErrorCode
from stackhull.core.jobs import JobConflict
from stackhull.lifecycle import records
from stackhull.observe.legacy import observe_secret_name
from stackhull.links import observe as obs

router = APIRouter(prefix="/api")  # the full path lives on the router; see app.ROUTERS
Runtime = Annotated[Any, Depends(get_runtime)]
log = logging.getLogger(__name__)

PROBE_TIMEOUT_S = 5.0  # the socket timeout of one connect or one read, never past the deadline
PROBE_DEADLINE_S = 10.0  # the whole probe: connect, TLS, request and every read of the answer
PROBE_READ_MAX = 64 * 1024  # bytes of the answer read: enough to see an exposition header or a JSON version
PROBE_CHUNK = 8 * 1024  # one read of the answer; the deadline is checked between reads
_clock = time.monotonic  # a seam for the tests
PVE_VERSION_PATH = "/api2/json/version"
_VERSION = re.compile(r"[A-Za-z0-9.+~-]{1,32}")  # a PVE version as the target reports it, or nothing
# the target ids with a check in flight, one at a time per target: None while the route runs, then the probe's
# worker thread while that outlives a passed deadline (it may still be in a name lookup or a connect)
_probing: dict[str, threading.Thread | None] = {}
_probing_lock = threading.Lock()  # guards ``_probing`` only; never held while a probe runs
_straggler = threading.local()  # ``worker``: the probe thread this request thread left running at its deadline
PROBE_BUSY = "a check of this target is already running; wait for it to finish"


class ObserveSecretIn(BaseModel):
    """One target's credential as the operator stores it; written to the secret store, never returned."""

    value: str

    @field_validator("value")
    @classmethod
    def _value(cls, value: str) -> str:
        """Refuse what the scrape credential file (or the pve-exporter module) cannot hold; never echo it."""
        return obs.credential(value)


class ObserveSecretStored(BaseModel):
    """The answer to storing a target's credential; the value itself is never returned."""

    target: str
    present: bool = True


class ObserveSecretDeleted(BaseModel):
    """The answer to deleting a target's credential; ``removed`` says whether anything existed."""

    target: str
    present: bool = False
    removed: bool


class ObserveSyncQueued(BaseModel):
    """The answer to a requested observe sync; a queued sync makes a second one redundant."""

    queued: bool
    job_id: int | None = None


class ObserveTargetRow(BaseModel):
    """One configured target and whether its credential is stored; the value itself is never read back."""

    id: str
    kind: str
    address: str
    name: str | None = None
    enabled: bool
    needs_secret: bool  # whether the target is scraped with a credential at all
    secret_present: bool  # whether ``secrets/observe-target-<id>`` exists
    credential_over_http: bool = False  # a node target with basic/bearer auth over plain http: shown as a warning


class ObserveTestResult(BaseModel):
    """One target check: ``status`` is the probe's HTTP status (absent when it never got one)."""

    ok: bool
    status: int | None = None
    detail: str  # fixed phrases and the status only: never the credential, never the target's body text


secret_name = observe_secret_name  # the secret store name of a target's credential


def _target(rt: Any, target_id: str) -> Any:
    """Return the configured target ``target_id``, or a 404 that never echoes the id."""
    for target in getattr(rt.settings.observe, "targets", ()):  # 2.0 stopgap: the setting is gone, read as empty until this module goes
        if target.id == target_id:
            return target
    raise ApiError(ErrorCode.NOT_FOUND, "unknown observe target")


def _sync_after_secret_change(rt: Any) -> None:
    """Queue a links sync so a stored, rotated or removed credential reaches the scrape files at once."""
    try:
        from stackhull.api.routers.settings import _request_observe_sync

        _request_observe_sync(rt)
    except Exception as exc:  # a queued sync is a convenience; the write already succeeded
        log.warning("observe credential change not synced now: %s", type(exc).__name__)


@router.get("/observe/targets", response_model=list[ObserveTargetRow])
def observe_targets(rt: Runtime) -> list[ObserveTargetRow]:
    """List the configured targets in settings order, each with whether its credential is stored."""
    return [ObserveTargetRow(id=t.id, kind=t.kind, address=t.address, name=t.name, enabled=t.enabled,
                             needs_secret=t.needs_secret, secret_present=rt.secrets.exists(secret_name(t.id)),
                             credential_over_http=t.credential_over_http)
            for t in getattr(rt.settings.observe, "targets", ())]  # fmt: skip  # 2.0 stopgap: read as empty


@router.put("/observe/targets/{target_id}/secret", response_model=ObserveSecretStored,
            dependencies=[Depends(require_recent_reauth)], openapi_extra={"x-sensitive": True})  # fmt: skip
def observe_target_secret_set(target_id: str, body: ObserveSecretIn, rt: Runtime) -> ObserveSecretStored:
    """Store one target's credential; the value is never returned.

    It is written as ``observe-target-<id>`` (source ``operator``); a second call rotates it. A ``node``
    target with ``auth: none`` takes no credential, which is a conflict.
    """
    target = _target(rt, target_id)
    if not target.needs_secret:
        raise ApiError(ErrorCode.CONFLICT, "this target is scraped without a credential (auth is none)")
    kind = "password" if target.kind == "node" and target.auth == "basic" else "api_key"
    rt.secrets.set(secret_name(target.id), body.value, kind=kind, source="operator")
    _sync_after_secret_change(rt)
    return ObserveSecretStored(target=target.id)


@router.delete("/observe/targets/{target_id}/secret", response_model=ObserveSecretDeleted,
               dependencies=[Depends(require_recent_reauth)], openapi_extra={"x-sensitive": True})  # fmt: skip
def observe_target_secret_delete(target_id: str, rt: Runtime) -> ObserveSecretDeleted:
    """Remove one target's stored credential; deleting an absent one is not an error (``removed`` false)."""
    target = _target(rt, target_id)
    removed = rt.secrets.delete(secret_name(target.id))
    if removed:
        _sync_after_secret_change(rt)
    return ObserveSecretDeleted(target=target.id, removed=removed)


@router.post("/observe/sync", response_model=ObserveSyncQueued)
def observe_sync(rt: Runtime) -> ObserveSyncQueued:
    """Queue one links sync so the targets' scrape files, ``pve.yml`` and the alert rules follow settings now.

    Only an install with Prometheus has scrape files to write; without it this is a conflict. A sync
    already queued makes this one redundant, which is a 200 with ``queued`` false, not an error.
    """
    if "prometheus" not in records.installed_apps(rt.db):
        raise ApiError(ErrorCode.CONFLICT, "prometheus is not installed")
    from stackhull.links import reconcile  # inside: links imports lifecycle

    try:
        job_id = reconcile.request_sync(rt, actor="operator")
    except JobConflict:
        return ObserveSyncQueued(queued=False)
    if job_id is None:
        return ObserveSyncQueued(queued=False)
    return ObserveSyncQueued(queued=True, job_id=job_id)


_ZERO_NET_V4 = ipaddress.IPv4Network("0.0.0.0/8")  # "this network": never a probe destination


class ProbeRefused(OSError):
    """The target's name resolved to an address the probe never connects to (the message holds no address)."""


def _blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Say whether the probe must not connect to ``ip``: loopback, link-local, unspecified, 0.0.0.0/8 or multicast.

    An IPv4-mapped IPv6 address is judged by its IPv4 part as well. RFC 1918 and other private addresses are
    the normal targets and pass.
    """
    mapped = getattr(ip, "ipv4_mapped", None)
    return any(x is not None and (x.is_loopback or x.is_link_local or x.is_unspecified or x.is_multicast
                                  or (x.version == 4 and x in _ZERO_NET_V4))
               for x in (ip, mapped))  # fmt: skip


def _checked_addresses(host: str, port: int) -> list[tuple[Any, ...]]:
    """Resolve ``host`` and return every stream address, or raise ``ProbeRefused`` if ANY of them is ``_blocked``.

    One refused answer refuses them all: a name with one LAN and one loopback answer is not a target to probe.
    An answer that is not an IP address at all is refused too (fail closed).
    """
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not infos:
        raise socket.gaierror("the host name did not resolve")
    for info in infos:
        try:
            ip = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])  # judged without an IPv6 scope (%eth0)
        except ValueError:
            raise ProbeRefused("the target resolved to an address that is not an IP address") from None
        if _blocked(ip):
            raise ProbeRefused("the target resolved to a refused address")
    return infos


def _pinned_connection(address: tuple[str, int], timeout: Any = socket._GLOBAL_DEFAULT_TIMEOUT,
                       source_address: Any = None) -> socket.socket:  # fmt: skip
    """Connect to one of the addresses ``_checked_addresses`` returned for ``address``; never resolve a second time.

    It stands in for ``socket.create_connection`` on the probe's connections: ``http.client`` keeps the name as
    ``host`` for the ``Host`` header and the TLS server name (so certificate checks are unchanged), and only the
    TCP connect goes to the checked address.
    """
    host, port = address
    error: OSError | None = None
    for family, kind, proto, _canon, sockaddr in _checked_addresses(host, port):
        sock = socket.socket(family, kind, proto)
        try:
            if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                sock.settimeout(timeout)
            if source_address is not None:
                sock.bind(source_address)
            sock.connect(sockaddr)
            return sock
        except OSError as exc:
            error = exc
            sock.close()
    raise error if error is not None else OSError("no address to connect to")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect: a 3xx becomes an ``HTTPError`` rather than a silently followed fetch."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """Return ``None`` so urllib raises instead of following the redirect."""
        return None


def _tls_context(verify: bool) -> ssl.SSLContext:
    """Return the system-trust TLS context, or one that skips the check when the target says so."""
    context = ssl.create_default_context()
    if not verify:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


def _left(end: float) -> float:
    """Return the socket timeout for the next step: what is left of the deadline, at most ``PROBE_TIMEOUT_S``."""
    left = end - _clock()
    if left <= 0:
        raise TimeoutError("the probe deadline passed")
    return min(PROBE_TIMEOUT_S, left)


def _set_timeout(response: Any, seconds: float) -> None:
    """Shorten the answer's socket timeout to ``seconds`` (best effort: a response without a socket is left alone)."""
    sock = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
    if sock is not None and callable(getattr(sock, "settimeout", None)):
        sock.settimeout(seconds)


def _read_bounded(response: Any, end: float) -> bytes:
    """Read at most ``PROBE_READ_MAX`` bytes in chunks, checking the deadline before every read."""
    read = getattr(response, "read1", None) or response.read  # read1: return what arrived, never wait to fill
    chunks: list[bytes] = []
    size = 0
    while size < PROBE_READ_MAX:
        _set_timeout(response, _left(end))
        chunk = read(min(PROBE_CHUNK, PROBE_READ_MAX - size))
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)


class _HttpHandler(urllib.request.HTTPHandler):
    """``HTTPHandler`` that keeps each connection it opens, so a passed deadline can close its socket."""

    def __init__(self, conns: list[Any]) -> None:
        super().__init__()
        self._conns = conns

    def http_open(self, req: Any) -> Any:
        def make(host: str, **kw: Any) -> Any:
            conn = http.client.HTTPConnection(host, **kw)
            conn._create_connection = _pinned_connection  # connect only to the checked addresses
            self._conns.append(conn)
            return conn

        return self.do_open(make, req)


class _HttpsHandler(urllib.request.HTTPSHandler):
    """``HTTPSHandler`` that keeps each connection it opens (see ``_HttpHandler``)."""

    def __init__(self, conns: list[Any], context: ssl.SSLContext) -> None:
        super().__init__(context=context)
        self._conns, self._ctx = conns, context

    def https_open(self, req: Any) -> Any:
        def make(host: str, **kw: Any) -> Any:
            conn = http.client.HTTPSConnection(host, **kw)
            conn._create_connection = _pinned_connection  # the TLS server name stays ``host``
            self._conns.append(conn)
            return conn

        return self.do_open(make, req, context=self._ctx)


def _abort(conns: list[Any]) -> None:
    """Close the probe's sockets so a worker still waiting on the status line or a header returns at once."""
    for conn in conns:
        sock = getattr(conn, "sock", None)
        try:
            if sock is not None:
                sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            conn.close()
        except Exception:  # noqa: S110 - best effort; the worker is a daemon thread either way
            pass


def _http_get(url: str, headers: dict[str, str], verify: bool) -> tuple[int, bytes]:
    """GET ``url`` once and return the status and at most ``PROBE_READ_MAX`` bytes, all within ``PROBE_DEADLINE_S``.

    No proxy from the environment is used (``ProxyHandler({})``: the credential goes to the target, never to a
    proxy) and no redirect is followed. The connection goes only to an address the name resolved to that is not
    loopback, link-local, unspecified or multicast (``_pinned_connection``). An HTTP error status is returned,
    not raised; anything else that fails raises, a passed deadline as ``TimeoutError``. The credential only ever
    travels in ``headers``, so no exception message can carry it.

    The request runs in a daemon thread joined with what is left of the deadline: a socket timeout bounds one
    read only, so a target that sends its status line or headers a byte at a time would otherwise hold the probe
    as long as it likes. When the deadline passes first, the probe's sockets are closed and ``TimeoutError`` raised;
    a worker still blocked where closing a socket cannot reach (the system resolver) is left in
    ``_straggler.worker`` so the route keeps the target's slot until it ends.
    """
    end = _clock() + PROBE_DEADLINE_S
    conns: list[Any] = []
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect(), _HttpHandler(conns),
                                         _HttpsHandler(conns, _tls_context(verify)))  # fmt: skip
    request = urllib.request.Request(url, method="GET", headers=headers)
    box: dict[str, Any] = {}

    def fetch() -> None:
        try:
            try:
                with opener.open(request, timeout=_left(end)) as response:
                    conns.append(response)  # the body's socket: the connection hands it over to the response
                    box["result"] = (getattr(response, "status", 200), _read_bounded(response, end))
            except urllib.error.HTTPError as exc:
                exc.close()
                box["result"] = (exc.code, b"")
        except BaseException as exc:  # handed to the caller below
            box["error"] = exc

    worker = threading.Thread(target=fetch, name="observe-probe", daemon=True)
    worker.start()
    worker.join(max(0.0, end - _clock()))
    if worker.is_alive():
        _abort(conns)
        _straggler.worker = worker
        raise TimeoutError("the probe deadline passed")
    if "error" in box:
        raise box["error"]
    return box["result"]


def _offline(rt: Any, target: Any) -> str | None:
    """Return the stored credential the probe sends (None for none), after building the target as the sync would.

    Raises ``ValueError`` with a fixed phrase when the scrape file or the pve-exporter module cannot be built.
    """
    value = None
    if target.needs_secret:
        name = secret_name(target.id)
        if not rt.secrets.exists(name):
            raise ValueError("no credential is stored for this target")
        try:
            value = obs.credential(rt.secrets.get(name).reveal())
        except (OSError, ValueError, KeyError):
            raise ValueError("the stored credential cannot be sent in a header; store it again") from None
    try:
        text = obs.observe_scrape(target, getattr(rt.settings.observe, "scrape_interval_s", 60))
        if not obs.observe_scrape_ok(text, target.id):
            raise ValueError
        if target.kind == "pve" and not obs.pve_modules_ok(obs.pve_modules([target], {target.id: value}), [target.id]):
            raise ValueError
    except ValueError:
        raise ValueError("the scrape configuration for this target could not be built") from None
    return value


def _probe_request(target: Any, value: str | None) -> tuple[str, dict[str, str], bool]:
    """Return the probe's URL, headers and whether TLS is verified."""
    if target.kind == "pve":
        auth = f"PVEAPIToken={target.pve_user}!{target.pve_key_name}={value}"
        return f"https://{target.address}{PVE_VERSION_PATH}", {"Authorization": auth}, bool(target.verify_ssl)
    headers: dict[str, str] = {}
    if target.auth == "basic":
        pair = base64.b64encode(f"{target.auth_user}:{value}".encode()).decode("ascii")
        headers["Authorization"] = f"Basic {pair}"
    elif target.auth == "bearer":
        headers["Authorization"] = f"Bearer {value}"
    url = f"{target.scheme}://{target.address}{target.metrics_path}"
    return url, headers, target.scheme != "https" or bool(target.tls_verify)


def _failure(exc: BaseException) -> str:
    """Return a fixed phrase for a probe that got no HTTP answer (the exception text is never used)."""
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, ProbeRefused):
        return "the host resolves to a loopback, link-local, unspecified or multicast address; it is not probed"
    if isinstance(reason, ssl.SSLCertVerificationError):
        return "the TLS certificate was not trusted"
    if isinstance(reason, ssl.SSLError):
        return "the TLS handshake failed"
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return f"no complete answer within {PROBE_DEADLINE_S:g} s"
    if isinstance(reason, socket.gaierror):
        return "the host name did not resolve"
    if isinstance(reason, ConnectionRefusedError):
        return "the connection was refused"
    return "the target could not be reached"


def _verdict(target: Any, status: int, body: bytes) -> ObserveTestResult:
    """Judge one HTTP answer of the probe."""
    if status in (401, 403):
        return ObserveTestResult(ok=False, status=status, detail=f"the target refused the credential (HTTP {status})")
    if 300 <= status < 400:
        return ObserveTestResult(ok=False, status=status, detail=f"the target redirected (HTTP {status}); "
                                 "redirects are not followed")  # fmt: skip
    if not 200 <= status < 300:
        return ObserveTestResult(ok=False, status=status, detail=f"the target answered HTTP {status}")
    if target.kind == "pve":
        try:
            version = json.loads(body.decode("utf-8"))["data"]["version"]
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            return ObserveTestResult(ok=False, status=status, detail="the answer was not a PVE version document")
        shown = f" {version}" if isinstance(version, str) and _VERSION.fullmatch(version) else ""
        return ObserveTestResult(ok=True, status=status, detail=f"Proxmox VE{shown} answered")
    text = body.decode("utf-8", "replace")
    if "# TYPE " in text or "# HELP " in text:
        return ObserveTestResult(ok=True, status=status, detail="metrics were read")
    return ObserveTestResult(ok=False, status=status, detail="the answer did not look like Prometheus metrics")


@router.post("/observe/targets/{target_id}/test", response_model=ObserveTestResult,
             dependencies=[Depends(require_recent_reauth)], openapi_extra={"x-sensitive": True})  # fmt: skip
def observe_target_test(target_id: str, rt: Runtime) -> ObserveTestResult:
    """Check one target: build its scrape configuration offline, then probe it once from this host.

    ``node``: GET ``<scheme>://<address><metrics_path>`` with its credential. ``pve``: GET
    ``https://<address>/api2/json/version`` with ``Authorization: PVEAPIToken=<user>!<id>=<value>``.
    No redirect is followed, the read is bounded and the answer never carries the credential. One check per
    target runs at a time: a second one while the first is in flight is a 409 at once, never a queued wait. A
    probe thread that outlives its deadline keeps the slot until it ends, so timed-out checks never pile up.
    """
    target = _target(rt, target_id)
    with _probing_lock:
        if target.id in _probing:
            holder = _probing[target.id]
            if holder is None or holder.is_alive():
                raise ApiError(ErrorCode.CONFLICT, PROBE_BUSY)
        _probing[target.id] = None
    _straggler.worker = None
    try:
        return _check(rt, target)
    finally:
        worker, _straggler.worker = getattr(_straggler, "worker", None), None
        with _probing_lock:
            if worker is not None and worker.is_alive():
                _probing[target.id] = worker  # freed by the next check that finds it ended
            else:
                _probing.pop(target.id, None)


def _check(rt: Any, target: Any) -> ObserveTestResult:
    """Build ``target`` offline, then probe it once (the body of ``observe_target_test``)."""
    try:
        value = _offline(rt, target)
    except ValueError as exc:
        return ObserveTestResult(ok=False, detail=str(exc))
    url, headers, verify = _probe_request(target, value)
    try:
        status, body = _http_get(url, headers, verify)
    except (OSError, http.client.HTTPException, ValueError) as exc:
        log.info("observe target %s probe failed: %s", target.id, type(exc).__name__)
        return ObserveTestResult(ok=False, detail=_failure(exc))
    return _verdict(target, status, body)
