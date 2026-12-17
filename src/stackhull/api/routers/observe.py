"""Observe routes: the target list with credential presence, a target's stored credential, an on-demand scrape sync and a target check.

Notes
-----
The target list itself is the ``observe`` settings group (``/api/settings/observe``). These routes
hold what settings never do: a target's credential (a basic-auth password, a bearer value or a PVE
API token value), stored as ``secrets/observe-target-<id>`` and never returned by any route.

``POST /api/observe/targets/{id}/test`` first builds the target's scrape file (and its pve-exporter
module) offline, exactly as the sync would, then probes the target once from this host: one GET, a
short timeout, no redirects and a bounded read. Its ``detail`` is built from fixed phrases and the
HTTP status, never from the credential or the target's body text.
"""

from __future__ import annotations

import base64
import http.client
import json
import logging
import re
import socket
import ssl
import urllib.error
import urllib.request
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, field_validator

from stackhull.api.deps import get_runtime
from stackhull.api.errors import ApiError, ErrorCode
from stackhull.core.jobs import JobConflict
from stackhull.lifecycle import records
from stackhull.lifecycle.observe_sync import SECRET_PREFIX
from stackhull.links import observe as obs

router = APIRouter(prefix="/api")  # the full path lives on the router; see app.ROUTERS
Runtime = Annotated[Any, Depends(get_runtime)]
log = logging.getLogger(__name__)

PROBE_TIMEOUT_S = 5.0  # one connect and one read; the route answers within about twice this
PROBE_READ_MAX = 64 * 1024  # bytes of the answer read: enough to see an exposition header or a JSON version
PVE_VERSION_PATH = "/api2/json/version"
_VERSION = re.compile(r"[A-Za-z0-9.+~-]{1,32}")  # a PVE version as the target reports it, or nothing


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


class ObserveTestResult(BaseModel):
    """One target check: ``status`` is the probe's HTTP status (absent when it never got one)."""

    ok: bool
    status: int | None = None
    detail: str  # fixed phrases and the status only: never the credential, never the target's body text


def secret_name(target_id: str) -> str:
    """Return the secret store name of a target's credential."""
    return f"{SECRET_PREFIX}{target_id}"


def _target(rt: Any, target_id: str) -> Any:
    """Return the configured target ``target_id``, or a 404 that never echoes the id."""
    for target in rt.settings.observe.targets:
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
                             needs_secret=t.needs_secret, secret_present=rt.secrets.exists(secret_name(t.id)))
            for t in rt.settings.observe.targets]  # fmt: skip


@router.put("/observe/targets/{target_id}/secret", response_model=ObserveSecretStored)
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


@router.delete("/observe/targets/{target_id}/secret", response_model=ObserveSecretDeleted)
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


def _http_get(url: str, headers: dict[str, str], verify: bool) -> tuple[int, bytes]:
    """GET ``url`` once (no redirect, ``PROBE_TIMEOUT_S``) and return the status and at most ``PROBE_READ_MAX`` bytes.

    An HTTP error status is returned, not raised; anything else that fails raises. The credential only ever
    travels in ``headers``, so no exception message can carry it.
    """
    opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=_tls_context(verify)))
    request = urllib.request.Request(url, method="GET", headers=headers)
    try:
        with opener.open(request, timeout=PROBE_TIMEOUT_S) as response:
            return getattr(response, "status", 200), response.read(PROBE_READ_MAX)
    except urllib.error.HTTPError as exc:
        exc.close()
        return exc.code, b""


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
        text = obs.observe_scrape(target, rt.settings.observe.scrape_interval_s)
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
    if isinstance(reason, ssl.SSLCertVerificationError):
        return "the TLS certificate was not trusted"
    if isinstance(reason, ssl.SSLError):
        return "the TLS handshake failed"
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return f"no answer within {PROBE_TIMEOUT_S:g} s"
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


@router.post("/observe/targets/{target_id}/test", response_model=ObserveTestResult)
def observe_target_test(target_id: str, rt: Runtime) -> ObserveTestResult:
    """Check one target: build its scrape configuration offline, then probe it once from this host.

    ``node``: GET ``<scheme>://<address><metrics_path>`` with its credential. ``pve``: GET
    ``https://<address>/api2/json/version`` with ``Authorization: PVEAPIToken=<user>!<id>=<value>``.
    No redirect is followed, the read is bounded and the answer never carries the credential.
    """
    target = _target(rt, target_id)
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
