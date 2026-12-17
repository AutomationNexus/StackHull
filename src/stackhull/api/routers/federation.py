"""Federation routes: the spoke's metrics bearer, its token lifecycle, and a hub's read-only fleet view.

Notes
-----
Independence is the point: a spoke serves nothing unless federation is on and its own bearer is
present, and a hub only ever reads a spoke's ``/api/federation/metrics``. No route here writes to
another site: the hub sends one GET per site and nothing else. A hub stores each spoke's bearer
locally with ``PUT /api/federation/sites/{site_id}/token`` and forgets it with ``DELETE``; those
two routes only touch this site's secret store and never return the value.

The fleet fetch parses exactly five exposition samples, never a body's free text, and a failed
fetch keeps the last good reading marked stale for at most ``3 * scrape_interval_s``. A stale or
never-seen site is never reported as healthy: its counters stay null, not zero.
"""

from __future__ import annotations

import hmac
import http.client
import json
import logging
import math
import re
import ssl
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, field_validator

from stackhull.api.deps import FEDERATION_SECRET, get_runtime
from stackhull.api.errors import ApiError, ErrorCode
from stackhull.api.routers import metrics as metrics_router
from stackhull.core import naming
from stackhull.core.jobs import JobConflict
from stackhull.core.logsetup import warn_limited
from stackhull.core.redaction import redact
from stackhull.lifecycle import records

router = APIRouter(prefix="/api")  # the full path lives on the router; see app.ROUTERS
Runtime = Annotated[Any, Depends(get_runtime)]
log = logging.getLogger(__name__)

FLEET_TIMEOUT_S = 5.0  # one slow spoke costs at most this; the fetches run concurrently
STALE_MULTIPLE = 3  # a failed fetch inside this many scrape intervals reports the last good reading as stale
_MAX_WORKERS = 8
LOGS_PATH = "/api/federation/logs"  # a spoke's bounded, read-only log page
LOKI_QUERY_PATH = "/loki/api/v1/query_range"
LOKI_SELECTOR = '{container=~".+"}'  # every container Alloy shipped; Loki refuses an empty selector
LOGS_DEFAULT_LIMIT = 1000  # one page's entry limit, and its ceiling below
LOGS_MAX_LIMIT = 5000
LOGS_LINE_MAX = 8 * 1024  # bytes of one line's text; the rest is replaced by a marker
# Both byte caps are sized against the JSON encoding of a page: one text byte can become six in JSON
# (a control character as \u00XX), so a 4 MiB page is at most about 24 MiB on the wire. The read caps
# below leave room for that and the envelope, which is what stops a large answer being cut mid-string
# (cut JSON fails to parse, and a page that always fails to parse would pin a site's cursor forever).
LOGS_BODY_MAX = 4 * 1024 * 1024  # bytes of line text in one page; past it the page is truncated
LOGS_RESPONSE_MAX = 32 * 1024 * 1024  # bytes read from a spoke's answer, before JSON parsing
LOKI_READ_MAX = 32 * 1024 * 1024  # bytes read from this site's own Loki for one page
LOGS_TRUNCATED = " …[truncated]"

# {site_id: {"last_ok_at": iso, "facts": {...facts...}}}; in-process only, like the other caches.
_last_ok: dict[str, dict[str, Any]] = {}
_last_ok_lock = threading.Lock()

_SAMPLE = re.compile(r"([A-Za-z_:][A-Za-z0-9_:]*)(?:\{(.*)\})?\s+(\S+)$")
_LABEL = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)="((?:[^"\\]|\\.)*)"')
_ESCAPES = {"n": "\n", '"': '"', "\\": "\\"}


class FederationTokenStatus(BaseModel):
    """Whether a token exists; the value itself is never returned by a read."""

    present: bool
    rotated_hint: str | None = None  # when the token was last written, never the token


class SiteTokenIn(BaseModel):
    """One spoke's bearer as a hub stores it; the value is written to the secret store, never returned."""

    token: str

    @field_validator("token")
    @classmethod
    def _token(cls, value: str) -> str:
        """Refuse anything the scrape credential cannot hold.

        Printable ASCII without spaces, 1-512 characters: the same rule as ``links.observe.credential``,
        so a token stored here is one the sync can write.
        """
        if not value or len(value) > 512:
            raise ValueError("must be 1-512 characters")
        if any(not 33 <= ord(ch) <= 126 for ch in value):
            raise ValueError("must be printable ASCII without spaces")
        return value


class SiteTokenStored(BaseModel):
    """The answer to storing one site's token; the value itself is never returned."""

    site: str
    present: bool = True


class SiteTokenDeleted(BaseModel):
    """The answer to deleting one site's token; ``removed`` says whether anything existed."""

    site: str
    present: bool = False
    removed: bool


class FleetRow(BaseModel):
    """One site in a hub's fleet view."""

    site: str
    name: str
    target: str
    status: Literal["ok", "stale", "never", "error", "no-token", "disabled"]
    token_present: bool = False  # whether this hub holds the site's bearer; the value itself is never read back
    version: str | None = None
    reported_site_id: str | None = None
    apps_total: int | None = None
    apps_unhealthy: int | None = None
    updates_available: int | None = None
    checked_at: str
    error: str | None = None
    stale: bool = False


class FederationSyncQueued(BaseModel):
    """The answer to a requested federation scrape sync; a queued sync makes a second one redundant."""

    queued: bool
    job_id: int | None = None


class LogItem(BaseModel):
    """One log line a spoke exports: its Loki timestamp in nanoseconds, stream labels and capped text."""

    ts: str  # the nanosecond timestamp exactly as Loki returned it, so the hub can push it back unchanged
    site: str = ""  # this spoke's own site id, empty when the operator never set one
    stream: dict[str, str] = {}  # the container/app/service labels Alloy attached, never container env
    line: str


class LogPage(BaseModel):
    """A spoke's bounded answer: at most ``limit`` items and ``LOGS_BODY_MAX`` bytes of text."""

    items: list[LogItem]
    next_since: str  # the cursor the hub stores: the last item's time, or the window's end when not truncated
    truncated: bool  # whether more lines wait before ``until``


class FederationLogsQueued(BaseModel):
    """The answer to an operator's kick of the log pull; ``job_id`` is absent when one is already live."""

    queued: bool
    job_id: int | None = None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect: a 3xx becomes an ``HTTPError`` rather than a silently followed fetch."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """Return ``None`` so urllib raises instead of following the redirect."""
        return None


def _fetch_site(target: str, token: str, timeout: float) -> str:
    """GET one spoke's metrics with its bearer and return the exposition text.

    The opener refuses redirects and verifies TLS with the system trust store. Everything that
    can go wrong (connect, TLS, HTTP status) raises, and the caller turns that into a row; the
    token never enters an exception message because it only ever travels in a request header.
    """
    url = f"{target.rstrip('/')}/api/federation/metrics"
    request = urllib.request.Request(
        url, method="GET", headers={"Authorization": f"Bearer {token}"}
    )
    opener = urllib.request.build_opener(
        _NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context())
    )
    with opener.open(request, timeout=timeout) as response:
        status = getattr(response, "status", 200)
        if not 200 <= status < 300:
            raise OSError(f"unexpected HTTP status {status}")
        return response.read().decode("utf-8", "replace")


def _require_federation_bearer(request: Request, rt: Any) -> None:
    """Accept only this site's own federation bearer while federation is on; the answer never says why.

    The same gate guards the metrics and the logs routes: a constant-time compare against the cached
    ``secrets/federation-token`` file, a role other than ``off``, and a bearer scheme. A refusal is
    logged at a bounded rate per client; the token never enters a log line.
    """
    cache = getattr(request.app.state, "federation_cache", None)
    expected = cache.value() if cache is not None else b""
    scheme, _, presented = request.headers.get("authorization", "").partition(" ")
    role = rt.settings.federation.role
    if not (role != "off" and expected and scheme.lower() == "bearer"
            and hmac.compare_digest(presented.strip().encode(), expected)):  # fmt: skip
        client = (request.scope.get("client") or ("-",))[0]
        warn_limited(log, redact(f"federation:{client}")[:100], "rejected federation scrape")
        raise ApiError(ErrorCode.UNAUTHORIZED, "authentication required")
    request.state.principal = "federation"


def _parse_iso(value: str) -> datetime:
    """Parse an ISO-8601 stamp (a trailing ``Z`` allowed); a bad value is a 422, never a 500."""
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "not an ISO-8601 timestamp") from None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _ns(moment: datetime) -> int:
    """Return a datetime as Unix nanoseconds (integer arithmetic, no float)."""
    return int(moment.timestamp()) * 1_000_000_000 + moment.microsecond * 1000


def _iso_micro(moment: datetime) -> str:
    """ISO-8601 with microseconds and a trailing ``Z``: the cursor's precision."""
    return moment.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _ns_iso(ns: int) -> str:
    """Convert Loki's nanosecond timestamp to ISO-8601; sub-microsecond digits are dropped."""
    seconds, rest = divmod(ns, 1_000_000_000)
    return _iso_micro(datetime.fromtimestamp(seconds, UTC) + timedelta(microseconds=rest // 1000))


class _RouteJobContext:
    """The two attributes ``build_context`` wants from a job context; a route has no job."""

    def __init__(self, rt: Any) -> None:
        self.runtime = rt
        self.forwarded_port = None

    def log(self, message: str) -> None:
        log.debug("federation logs: %s", message)


def _loki_transport(method: str, url: str, headers: dict[str, str], body: bytes | None,
                    timeout: float) -> tuple[int, list[tuple[str, str]], bytes]:  # fmt: skip
    """Send the hook transport's plain-HTTP, no-redirect request and read up to ``LOKI_READ_MAX``.

    The shared hook transport stops at 8 MiB, which is smaller than one bounded log page may be; a
    response cut there is not valid JSON, so the page would fail every time.
    """
    u = urlsplit(url)
    conn = http.client.HTTPConnection(u.hostname, u.port, timeout=timeout)
    try:
        conn.request(method, u.path + (f"?{u.query}" if u.query else ""), body=body, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.getheaders(), resp.read(LOKI_READ_MAX)
    finally:
        conn.close()


def query_loki(rt: Any, since_ns: int, until_ns: int, limit: int) -> dict[str, Any]:
    """Read one bounded page from this site's own Loki through the app bridge, never a new socket layer.

    ``build_context`` is how a hook reaches a container (``ctx.http``), so the spoke route builds the
    same context for ``loki`` and GETs ``query_range`` (with the larger page transport above). Any
    failure (Loki not running, no bridge address, a non-2xx answer) raises; the route turns it into
    the same ``no log store`` conflict.
    """
    from stackhull.lifecycle.hookctx import build_context  # hookctx imports the lifecycle tree

    ctx = build_context(_RouteJobContext(rt), "loki", mode="reconcile", transport=_loki_transport)
    ctx.arm(FLEET_TIMEOUT_S)
    ctx.http.cap = FLEET_TIMEOUT_S
    try:
        query = urlencode({
            "query": LOKI_SELECTOR, "start": str(since_ns), "end": str(until_ns),
            "limit": str(limit), "direction": "forward",
        })  # fmt: skip
        response = ctx.http.get(f"{LOKI_QUERY_PATH}?{query}")
        if not 200 <= response.status < 300:
            raise OSError(f"loki answered {response.status}")
        return response.json()
    finally:
        ctx.revoke()


def fetch_site_logs(target: str, token: str, since: str, until: str, limit: int) -> dict[str, Any]:
    """GET one spoke's bounded log page with its bearer; the redirect and TLS policy matches ``_fetch_site``."""
    url = f"{target.rstrip('/')}{LOGS_PATH}?" + urlencode({"since": since, "until": until, "limit": limit})
    request = urllib.request.Request(
        url, method="GET", headers={"Authorization": f"Bearer {token}"}
    )
    opener = urllib.request.build_opener(
        _NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context())
    )
    with opener.open(request, timeout=FLEET_TIMEOUT_S) as response:
        status = getattr(response, "status", 200)
        if not 200 <= status < 300:
            raise OSError(f"unexpected HTTP status {status}")
        raw = response.read(LOGS_RESPONSE_MAX + 1)
    if len(raw) > LOGS_RESPONSE_MAX:
        raise OSError("the log page is too large")
    return json.loads(raw.decode("utf-8", "replace"))


def _unescape(raw: str) -> str:
    """Undo the exposition format's three label escapes."""
    return re.sub(r"\\(.)", lambda m: _ESCAPES.get(m.group(1), m.group(1)), raw)


def _labels(raw: str) -> dict[str, str]:
    """Parse ``k="v",k2="v2"`` into a dict (label names are ASCII, values may be escaped)."""
    return {m.group(1): _unescape(m.group(2)) for m in _LABEL.finditer(raw)}


def _gauge(text: str) -> int | None:
    """Parse a sample value as an int; a non-finite or malformed one yields ``None``."""
    try:
        return int(float(text))
    except (ValueError, OverflowError):
        return None


def parse_exposition(text: str) -> dict[str, Any]:
    """Return only this site's five fleet facts; every other line is ignored.

    Missing samples stay ``None`` so a hub never reads an absent ``apps_unhealthy`` as zero.
    """
    facts: dict[str, Any] = {
        "reported_site_id": None, "version": None,
        "apps_total": None, "apps_unhealthy": None, "updates_available": None,
    }
    wanted = {
        naming.metric("site_info"): "site_info",
        naming.metric("build_info"): "build_info",
        naming.metric("apps_total"): "apps_total",
        naming.metric("apps_unhealthy"): "apps_unhealthy",
        naming.metric("updates_available"): "updates_available",
    }
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = _SAMPLE.fullmatch(line)
        if match is None:
            continue
        kind = wanted.get(match.group(1))
        if kind is None:
            continue
        labels = _labels(match.group(2) or "")
        if kind == "site_info":
            facts["reported_site_id"] = labels.get("site") or None
            facts["version"] = labels.get("version") or facts["version"]
        elif kind == "build_info":
            facts["version"] = labels.get("version") or facts["version"]
        else:
            value = _gauge(match.group(3))
            if value is not None:
                facts[kind] = value
    return facts


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _age_seconds(stamp: str, now: datetime) -> float:
    """Return seconds since ``stamp``; an unparseable stamp counts as infinitely old."""
    try:
        then = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return math.inf
    return max(0.0, (now - then).total_seconds())


def _error_text(exc: Exception) -> str:
    """Return a short, value-free reason for a failed fetch."""
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    if isinstance(exc, urllib.error.URLError):
        return f"unreachable: {redact(str(exc.reason))[:80]}"
    return type(exc).__name__


def _row(site: Any, checked_at: str, *, status: str, facts: dict[str, Any] | None = None,
         error: str | None = None, stale: bool = False, token_present: bool = True) -> FleetRow:  # fmt: skip
    """Build one row; absent facts serialize as null, never as a healthy zero."""
    facts = facts or {}
    return FleetRow(
        site=site.id, name=site.name, target=site.target, status=status, token_present=token_present,
        version=facts.get("version"), reported_site_id=facts.get("reported_site_id"),
        apps_total=facts.get("apps_total"), apps_unhealthy=facts.get("apps_unhealthy"),
        updates_available=facts.get("updates_available"), checked_at=checked_at,
        error=error, stale=stale,
    )  # fmt: skip


def _failed_row(site: Any, checked_at: str, now: datetime, interval: int, error: str) -> FleetRow:
    """Build the row for a failed fetch: the last good reading while fresh, else never/error."""
    with _last_ok_lock:
        previous = _last_ok.get(site.id)
    if previous is not None and _age_seconds(previous["last_ok_at"], now) <= STALE_MULTIPLE * interval:
        return _row(site, checked_at, status="stale", facts=previous["facts"], error=error, stale=True)
    return _row(site, checked_at, status="error" if previous is not None else "never", error=error)


def _fetch_row(site: Any, token: str, checked_at: str, now: datetime, interval: int) -> FleetRow:
    """Fetch and check one site; only a matching site id updates the last-good cache."""
    try:
        facts = parse_exposition(_fetch_site(site.target, token, FLEET_TIMEOUT_S))
    except Exception as exc:  # any transport or parse failure becomes a row, never a 500
        return _failed_row(site, checked_at, now, interval, _error_text(exc))
    if (facts.get("reported_site_id") or "") != site.id:
        return _row(site, checked_at, status="error",
                    facts={"reported_site_id": facts.get("reported_site_id")},
                    error="the target reported a different site id")  # fmt: skip
    with _last_ok_lock:
        _last_ok[site.id] = {"last_ok_at": checked_at, "facts": facts}
    return _row(site, checked_at, status="ok", facts=facts)


@router.get("/federation/metrics", response_class=PlainTextResponse)
def federation_metrics(request: Request, rt: Runtime) -> PlainTextResponse:
    """Return this site's metrics for a hub: its own bearer, accepted only while federation is on.

    Unlike the scrape bearer this is not tied to the loopback listener or a non-edge peer: a hub
    reaches a spoke through the spoke's own edge, so forwarded headers are expected here. The
    answer never says why a request was refused, and the token is never logged.
    """
    _require_federation_bearer(request, rt)
    return PlainTextResponse(metrics_router.render(request, rt), media_type=metrics_router.CONTENT_TYPE)


@router.get("/federation/logs", response_model=LogPage)
def federation_logs(
    request: Request,
    rt: Runtime,
    since: Annotated[
        str | None, Query(description="ISO-8601 window start; the hub's stored cursor")
    ] = None,
    until: Annotated[str | None, Query(description="ISO-8601 window end; defaults to now")] = None,
    limit: Annotated[str | None, Query(description=f"entries per page, 1-{LOGS_MAX_LIMIT}")] = None,
) -> LogPage:
    """Export one bounded page of this site's own Loki logs for a hub.

    Same bearer, role gate and failure answer as ``/api/federation/metrics``; nothing here writes
    anywhere. A site without Loki installed or running answers ``409 no log store``. Every line is
    capped and the page stops at ``LOGS_BODY_MAX`` bytes, so a caller can never ask for unbounded
    data; container environment variables are never part of a label or a line.

    ``next_since`` is the newest line actually returned (plus its own step), never the window's end
    while lines exist: a hub whose clock runs ahead of this spoke, or a line Loki indexed late, then
    stays inside the next window instead of being skipped. A page that filled up is flagged
    ``truncated`` and its boundary entries replay on the next page rather than being cut.
    """
    _require_federation_bearer(request, rt)
    # ``since`` and ``limit`` are validated here, after the bearer, so a caller without the token can
    # never tell a well-formed request from a malformed one (FastAPI would answer 422 before auth).
    if not since:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "since is required")
    if limit is None:
        count = LOGS_DEFAULT_LIMIT
    else:
        try:
            count = int(limit)
        except ValueError:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "limit must be an integer") from None
    if not 1 <= count <= LOGS_MAX_LIMIT:
        raise ApiError(ErrorCode.VALIDATION_ERROR, f"limit must be between 1 and {LOGS_MAX_LIMIT}")
    if "loki" not in records.installed_apps(rt.db):
        raise ApiError(ErrorCode.CONFLICT, "no log store")
    start = _parse_iso(since)
    end = _parse_iso(until) if until is not None else datetime.now(UTC)
    if end < start:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "until must not precede since")
    try:
        # One extra entry is the look-ahead that tells a full page from a complete one: Loki returns
        # entries stream by stream, so a page of exactly ``limit`` entries may still hide more.
        answer = query_loki(rt, _ns(start), _ns(end), count + 1)
    except Exception:  # no bridge address, a refused connection, a non-2xx: all mean no usable store
        raise ApiError(ErrorCode.CONFLICT, "no log store") from None
    data = answer.get("data") if isinstance(answer, dict) else None
    result = data.get("result") if isinstance(data, dict) else None
    if not isinstance(result, list):
        raise ApiError(ErrorCode.CONFLICT, "no log store")
    site_id = getattr(rt.settings.site, "id", None) or ""
    items: list[LogItem] = []
    body, truncated, last_ts = 0, False, None
    for stream in result:
        if truncated:
            break
        raw_labels = stream.get("stream") if isinstance(stream, dict) else None
        if not isinstance(raw_labels, dict):
            truncated = True  # a malformed answer is never taken to mean "nothing more"
            break
        labels = {str(k): str(v) for k, v in raw_labels.items()}
        for value in stream.get("values") or []:
            if not isinstance(value, (list, tuple)) or len(value) < 2:
                continue
            stamp, line = str(value[0]).strip(), str(value[1])
            if not stamp.isdigit():
                continue
            if len(items) >= count:
                truncated = True
                break
            if len(line) > LOGS_LINE_MAX:
                line = line[:LOGS_LINE_MAX] + LOGS_TRUNCATED
            body += len(line.encode("utf-8", "replace"))
            if body > LOGS_BODY_MAX:
                truncated = True
                break
            items.append(LogItem(ts=stamp, site=site_id, stream=labels, line=line))
            last_ts = int(stamp) if last_ts is None else max(last_ts, int(stamp))
    if last_ts is None:
        next_since = _iso_micro(end)  # nothing to resume from: the window's end
    elif truncated:
        next_since = _ns_iso(last_ts)  # inclusive: boundary entries replay, none is skipped
    else:
        next_since = _ns_iso((last_ts // 1000 + 1) * 1000)  # the first microsecond after the newest line
    return LogPage(items=items, next_since=next_since, truncated=truncated)


@router.post("/federation/logs/run", response_model=FederationLogsQueued)
def federation_logs_run(rt: Runtime) -> FederationLogsQueued:
    """Queue one hub pull of the fleet's logs; a pull already live makes this one redundant."""
    if rt.settings.federation.role != "hub":
        raise ApiError(ErrorCode.CONFLICT, "only a hub collects site logs")
    if "loki" not in records.installed_apps(rt.db):
        raise ApiError(ErrorCode.CONFLICT, "the hub has no log store")
    from stackhull.lifecycle import federation_logs  # inside: the job module imports this router lazily

    try:
        job_id = rt.runner.submit(federation_logs.KIND, {}, actor="operator")
    except JobConflict:  # single-flight: a queued or running pull already covers this request
        return FederationLogsQueued(queued=False)
    return FederationLogsQueued(queued=True, job_id=job_id)


@router.get("/federation/token", response_model=FederationTokenStatus)
def federation_token_status(rt: Runtime) -> FederationTokenStatus:
    """Report whether this site holds a federation token; never return the token itself."""
    meta = rt.secrets.meta(FEDERATION_SECRET)
    return FederationTokenStatus(
        present=rt.secrets.exists(FEDERATION_SECRET),
        rotated_hint=meta.rotated_at if meta is not None else None,
    )


@router.post("/federation/token")
def federation_token_mint(rt: Runtime) -> dict[str, str]:
    """Mint this site's federation token and return it once.

    The value is shown only in this answer; afterwards only the secret file holds it and
    ``GET /api/federation/token`` reports its presence, never its value.
    """
    if rt.settings.federation.role == "off":
        raise ApiError(ErrorCode.CONFLICT, "federation is off")
    token = rt.secrets.generate(FEDERATION_SECRET, kind="api_key")
    return {"token": token.reveal()}


def _site_for_token_write(rt: Any, site_id: str) -> None:
    """Refuse a token write or delete off a hub or for a site the hub does not list."""
    if rt.settings.federation.role != "hub":
        raise ApiError(ErrorCode.CONFLICT, "only a hub stores site tokens")
    if site_id not in {site.id for site in getattr(rt.settings.federation, "sites", ())}:  # 2.0 stopgap: the setting is gone, read as empty until this module goes
        raise ApiError(ErrorCode.NOT_FOUND, "unknown site")


def _sync_after_token_change(rt: Any) -> None:
    """Queue a links sync so a stored, rotated or removed token reaches the scrape files at once.

    A failure here never fails the token write itself; the nightly sync would still pick it up.
    """
    try:
        from stackhull.api.routers.settings import _request_federation_sync

        _request_federation_sync(rt)
    except Exception as exc:  # a queued sync is a convenience; the write already succeeded
        log.warning("federation token change not synced now: %s", type(exc).__name__)


@router.put("/federation/sites/{site_id}/token", response_model=SiteTokenStored)
def federation_site_token_set(site_id: str, body: SiteTokenIn, rt: Runtime) -> SiteTokenStored:
    """Store one spoke's bearer on this hub; the value is never returned.

    The token is written to the secret store as ``federation-<site id>`` (kind ``api_key``,
    source ``operator``), so the fleet read and the doctor check find it; a second call rotates it.
    """
    _site_for_token_write(rt, site_id)
    rt.secrets.set(f"federation-{site_id}", body.token, kind="api_key", source="operator")
    _sync_after_token_change(rt)
    return SiteTokenStored(site=site_id)


@router.delete("/federation/sites/{site_id}/token", response_model=SiteTokenDeleted)
def federation_site_token_delete(site_id: str, rt: Runtime) -> SiteTokenDeleted:
    """Remove one spoke's stored bearer from this hub; the value is never returned.

    Deleting an absent token is not an error: ``removed`` is false and the next fleet read reports
    that site as ``no-token``.
    """
    _site_for_token_write(rt, site_id)
    removed = rt.secrets.delete(f"federation-{site_id}")
    if removed:
        _sync_after_token_change(rt)
    return SiteTokenDeleted(site=site_id, removed=removed)


@router.post("/federation/sync", response_model=FederationSyncQueued)
def federation_sync(rt: Runtime) -> FederationSyncQueued:
    """Queue one links sync so this hub's Prometheus scrapes the fleet now.

    Only a hub with Prometheus installed has scrape files to write; anything else is a conflict. A
    sync already queued makes this one redundant, which is a 200 with ``queued`` false, not an error.
    """
    if rt.settings.federation.role != "hub":
        raise ApiError(ErrorCode.CONFLICT, "only a hub syncs federation")
    if "prometheus" not in records.installed_apps(rt.db):
        raise ApiError(ErrorCode.CONFLICT, "prometheus is not installed")
    from stackhull.links import reconcile  # inside: links imports lifecycle

    job_id = reconcile.request_sync(rt, actor="operator")
    if job_id is None:  # a caller's guard may skip a sync that is already queued
        return FederationSyncQueued(queued=False)
    return FederationSyncQueued(queued=True, job_id=job_id)


@router.get("/federation/fleet", response_model=list[FleetRow])
def federation_fleet(rt: Runtime) -> list[FleetRow]:
    """Read every configured site concurrently; enabled sites first, disabled ones marked.

    A hub-only view: anything but a hub is a conflict, and the value read from another site is
    never written back anywhere.
    """
    fed = rt.settings.federation
    if fed.role != "hub":
        raise ApiError(ErrorCode.CONFLICT, "only a hub reads the fleet")
    now = datetime.now(UTC)
    checked_at = _iso(now)
    sites = getattr(fed, "sites", ())  # 2.0 stopgap: the setting is gone, read as empty until this module goes
    enabled = [site for site in sites if site.enabled]
    disabled = [site for site in sites if not site.enabled]
    rows: dict[str, FleetRow] = {}
    if enabled:
        with ThreadPoolExecutor(max_workers=min(_MAX_WORKERS, len(enabled))) as pool:
            futures = {}
            for site in enabled:
                if not rt.secrets.exists(f"federation-{site.id}"):
                    rows[site.id] = _row(site, checked_at, status="no-token", token_present=False)
                    continue
                token = rt.secrets.get(f"federation-{site.id}").reveal()
                if not token:
                    rows[site.id] = _row(site, checked_at, status="no-token", token_present=False)
                    continue
                futures[pool.submit(_fetch_row, site, token, checked_at, now, getattr(fed, "scrape_interval_s", 60))] = site
            for future, site in futures.items():
                rows[site.id] = future.result()
    for site in disabled:
        rows[site.id] = _row(site, checked_at, status="disabled",
                             token_present=rt.secrets.exists(f"federation-{site.id}"))  # fmt: skip
    return [rows[site.id] for site in enabled + disabled]
