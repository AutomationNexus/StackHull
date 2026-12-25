"""Observe push ingest: Prometheus remote write 1.0 and Loki push from registered agents, into the hub's stores.

Notes
-----
These two routes are public (``deps.PUBLIC_ROUTES``): no session, no SSO, no CSRF, and no cookie is ever read. The
only credential is an agent's bearer token (``observe.auth``), and the agent's identity (its id and site) comes
from the token's record alone; a client's own ``agent``/``site`` labels are dropped and the hub's stamped
(``observe.wire``). A metric series of a family only the hub's own daemon exports (``HUB_ONLY_PREFIXES``) is
dropped from every push, but for the hub's own site agent's scrape of its daemon (``naming.AGENT_DAEMON_JOB``, no
``hull_target`` label): an exporter that agent scrapes cannot carry them either. Each request is checked in a fixed order, and nothing about
the body is looked at before the caller is known:

1. 401 (``WWW-Authenticate: Bearer``) when the ``Authorization`` header is missing or not a well-formed bearer
   token: no database work for it. Naming the sender in the log can ask Docker for the proxy's addresses, so that
   happens in a worker thread, one at a time.
2. The same 401 when this host's federation role is not ``hub`` (a spoke does not reveal that the route exists
   differently from a wrong token), when no token is live at all, or when the token is unknown, revoked, or of
   an agent that is no longer registered.
3. 503 when Prometheus or Loki (the one this route feeds) is not installed: fail closed.
4. Headers only: 415 for a ``Content-Encoding`` other than the route's own (``snappy`` for remote write, as the
   protocol sets; none or ``identity`` for Loki, or ``snappy`` on a Loki protobuf push), another content type, or a remote-write version other than
   ``0.1.0`` (remote write 2.0 is refused); 413 when ``Content-Length`` is over the compressed cap.
5. 429 (``Retry-After: 5``) when this agent already has ``PER_AGENT`` pushes of this route in progress (two
   metrics pushes, so Alloy's remote-write shards are not serialised, and one logs push; the routes never block
   each other).
6. The body is read in chunks and refused with 413 as soon as it passes the cap, and with 408 when it has not
   all arrived within ``BODY_DEADLINE_S``; a client that hangs up mid-body gets a bare 400 and no log line.
   429 (``Retry-After`` the seconds until it fits) when the body is over the agent's per-minute byte quota
   (``observe.quota``); after the decode in step 8, the same when its samples or lines are over theirs. A push
   then refused because the hub is busy or its store failed or is missing (429 busy, 502, 503) gives back what
   it was charged, so the agent's retry is not charged twice.
7. 429 (``Retry-After: 5``) when ``CONCURRENCY`` pushes are already being decoded and forwarded: the global slot
   is taken only now, with the whole (at most 4 MiB, authenticated) body in hand, so a slow sender holds no slot.
   One agent holds at most ``SLOT_SHARE`` of them at once (its metrics and logs pushes together), so the others
   always find ``CONCURRENCY - SLOT_SHARE`` left.
8. Decoded and rewritten in a worker thread: 400 malformed, 413 over a cap, 503 (``Retry-After: 5``) when the
   decode ran past its wall-clock budget (a loaded hub: the agent keeps the batch and retries). The rewritten push goes to the store
   over the bridge: 503 when it has no address, 503 (``Retry-After: 5``) when it refuses this hub's own login (a
   rotation's short window: the agent keeps the batch and retries), 502 when it fails, 400 when it refuses the data
   (so the agent drops that batch instead of retrying it forever), 429 when it is busy.
9. 204. The agent's receipt (time, samples or lines, bytes) is kept in memory and written at most every
   ``FLUSH_EVERY_S`` seconds, by the next accepted push; a failed write is logged (rate-limited) and never turns
   an already-forwarded push into an error.

Every refusal answers a short fixed message and never echoes the request. A failure after step 2 is recorded as
the agent's redacted ``last_error``, at most once per ``ERROR_EVERY_S`` per agent. The presented token is never
logged, stored or returned.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import anyio
from anyio import to_thread
from fastapi import APIRouter, Request, Response
from starlette.requests import ClientDisconnect

from stackhull.api.auth import client_ip
from stackhull.api.errors import ApiError, ErrorCode
from stackhull.api.hosts import INGEST_LOGS_PATH, INGEST_METRICS_PATH
from stackhull.core import naming
from stackhull.core.db import now_iso
from stackhull.core.logsetup import warn_limited
from stackhull.core.redaction import redact
from stackhull.observe import auth, quota, registry, sinks, state, tokens, wire
from stackhull.observe.limits import DEFAULT_LIMITS, TooLarge, TooSlow, WireError

log = logging.getLogger(__name__)
router = APIRouter()  # the full paths live on the routes; see app.ROUTERS

CONCURRENCY = 4
SLOT_SHARE = 2  # global slots one agent may hold at once: CONCURRENCY - SLOT_SHARE always stay for the others
RETRY_AFTER_S = "5"
RW_VERSION = "0.1.0"
RW_PROTO = "prometheus.WriteRequest"  # the only proto= a remote-write 1.0 content type may name
MAX_BODY = DEFAULT_LIMITS.max_compressed_bytes
BODY_DEADLINE_S = 60.0  # the whole body must arrive within this
FLUSH_EVERY_S = 30.0  # receipts are written at most this often (and by the schedule at least this often)
FLUSH_KIND = "observe.receipts_flush"
ERROR_EVERY_S = 30.0  # an agent's last_error is written at most this often
# metric families only the hub's own daemon exports (its agent receipts, which the agent-silent rule reads): a series
# of these from any other agent is dropped, so no push can fake or hide another agent's health
HUB_ONLY_PREFIXES = (naming.metric("observe_"),)
_slots = threading.BoundedSemaphore(CONCURRENCY)
_lock = threading.Lock()  # guards the six below
PER_AGENT = {"metrics": 2, "logs": 1}  # pushes in progress at once per agent and route
_busy: dict[tuple[str, str], int] = {}  # (agent, route) -> pushes in progress
_held: dict[str, int] = {}  # agent -> global slots it holds (at most SLOT_SHARE)
_receipts: dict[str, state.Push] = {}  # accepted pushes not yet written, the latest per agent
_flushed_at = 0.0  # monotonic time of the last receipt write (0: the first accepted push writes at once)
_error_at: dict[str, float] = {}  # monotonic time of each agent's last written last_error
REFUSAL_WINDOW_S = 60.0
MAX_NAMED = 20  # senders named in the log per reason and window; the rest share one line
_named: dict[str, tuple[float, set[str]]] = {}  # reason -> (start of its window, the limiter keys named in it)
_quota = quota.Buckets()  # per-agent bytes, samples and lines per minute (DEFAULT_LIMITS.quota_*)

_UNAUTHORIZED = {"WWW-Authenticate": "Bearer"}
_refusals = anyio.CapacityLimiter(1)  # a slow Docker daemon holds this one thread, not the pool every route shares


class _Agent:
    __slots__ = ("hub_own", "id", "site")

    def __init__(self, agent_id: str, site: str, hub_own: bool = False) -> None:
        self.id, self.site, self.hub_own = agent_id, site, hub_own


def _hub_own(settings: Any, agent: Any) -> bool:
    """Say whether ``agent`` is this hub's own site agent (its bundled Alloy pushing the hub daemon's series)."""
    site = getattr(settings.site, "id", None) or ""
    return bool(site) and agent.kind == "site" and agent.id == site and agent.site == site


def _client(request: Request) -> str:
    """Return the sender's address: the forwarded one behind a trusted proxy, else the TCP peer, as the login does."""
    return client_ip(request) or "-"


def _may_name(why: str, key: str) -> bool:
    """Say whether this sender still gets a log line of its own: ``MAX_NAMED`` do per reason and window."""
    now = time.monotonic()
    with _lock:
        start, keys = _named.get(why, (now, set()))
        if now - start >= REFUSAL_WINDOW_S:
            start, keys = now, set()
        _named[why] = (start, keys)
        if key not in keys and len(keys) >= MAX_NAMED:
            return False
        keys.add(key)
        return True


def _refuse(request: Request, why: str) -> ApiError:
    """Return the 401; the log line names the reason and the sender, never the header. Blocking: never on the loop."""
    sender = _client(request)
    key = redact(f"ingest:{sender}:{why}")[:100]  # the reason last: "token:" would mask the address after it
    if _may_name(why, key):
        warn_limited(log, key, "refused observe push: %s from %s", why, sender)
    else:
        warn_limited(log, f"ingest:{why}", "refused observe push: %s from more than %d addresses", why, MAX_NAMED)
    return ApiError(ErrorCode.UNAUTHORIZED, "authentication required", headers=dict(_UNAUTHORIZED))


def _record_error(rt: Any, agent_id: str, error: str) -> None:
    """Write an authenticated agent's ``last_error``, at most once per ``ERROR_EVERY_S``; never raise."""
    now = time.monotonic()
    with _lock:
        last = _error_at.get(agent_id)
        if last is not None and now - last < ERROR_EVERY_S:
            return
        _error_at[agent_id] = now
    try:
        state.record_error(rt.db, agent_id, error)
    except Exception as exc:  # the answer to the agent does not depend on this write
        warn_limited(log, "ingest:record-error", "could not record an observe push error: %s", type(exc).__name__)


def _receipt(rt: Any, push: state.Push) -> None:
    """Keep an accepted push's receipt; write every kept receipt when ``FLUSH_EVERY_S`` has passed. Never raise."""
    global _flushed_at
    now = time.monotonic()
    with _lock:
        _receipts[push.agent_id] = push
        if _flushed_at and now - _flushed_at < FLUSH_EVERY_S:
            return
        batch, _flushed_at = list(_receipts.values()), now
        _receipts.clear()
    try:
        state.flush(rt.db, batch)
    except Exception as exc:  # the push is already in the store: keep the receipts for the next write
        with _lock:
            for p in batch:
                _receipts.setdefault(p.agent_id, p)
        warn_limited(log, "ingest:receipts", "could not record observe push receipts: %s", type(exc).__name__)
        return
    _expect_pushed(rt, batch)


def _expect_pushed(rt: Any, batch: list[state.Push]) -> None:
    """Turn on alerting for an upgraded agent whose first push is now on record (``auto_expect``); never raise."""
    try:
        switched = registry.expect_pushed(rt.store, [p.agent_id for p in batch])
    except Exception as exc:  # the next recorded push tries again
        warn_limited(log, "ingest:expect", "could not turn on alerting for a pushing agent: %s", type(exc).__name__)
        return
    if switched:
        log.info("observe agents now expected after their first push: %s", ", ".join(switched))


def _flush_due(rt: Any) -> None:
    """Write kept receipts even when no further push arrives (the ``observe.receipts_flush`` schedule); never raise."""
    try:
        flush_receipts(rt)
    except Exception as exc:  # the next run, or the next push, writes them
        warn_limited(log, "ingest:receipts", "could not record observe push receipts: %s", type(exc).__name__)


def register_schedule(scheduler: Any) -> None:
    """Write kept receipts every ``FLUSH_EVERY_S`` inline (no job row), so a silent agent's last push is on record."""
    from stackhull.core.scheduler import Interval

    scheduler.register(FLUSH_KIND, Interval(int(FLUSH_EVERY_S)), _flush_due)


def flush_receipts(rt: Any) -> int:
    """Write every kept receipt now (shutdown, the schedule, tests); return how many agents' rows were written.

    A failed write puts the batch back (a newer receipt of the same agent kept meanwhile wins) and raises; the write
    time only moves on success, so the next push or schedule run tries again.
    """
    global _flushed_at
    with _lock:
        batch = list(_receipts.values())
        _receipts.clear()
    if not batch:
        return 0
    try:
        written = state.flush(rt.db, batch)
    except Exception:
        with _lock:
            for p in batch:
                _receipts.setdefault(p.agent_id, p)
        raise
    with _lock:
        _flushed_at = time.monotonic()
    _expect_pushed(rt, batch)
    return written


def _authenticate(rt: Any, request: Request, app_id: str) -> _Agent:
    """Check the role, the bearer token and the store (steps 2-3); read headers and the database only."""
    settings = rt.settings  # loaded from the store on each access: once per request
    if settings.federation.role != "hub":
        raise _refuse(request, "not a hub")
    if not tokens.cached_live_digests(rt.db):  # cached for tokens.LIVE_TTL_S: no SQLite read per request
        raise _refuse(request, "no live token")
    agents = registry.agents(settings)
    agent_id = auth.resolve(rt.db, request.headers.get("authorization"), [a.id for a in agents])
    if agent_id is None:
        raise _refuse(request, "bad token")
    agent = next(a for a in agents if a.id == agent_id)
    if app_id in sinks.missing(rt):
        _record_error(rt, agent.id, f"this hub has no {app_id}")
        raise ApiError(ErrorCode.UNAVAILABLE, "this hub cannot store pushes now")
    return _Agent(agent.id, agent.site, _hub_own(settings, agent))


def _media(value: str | None) -> tuple[str, dict[str, str]]:
    media, _, rest = (value or "").partition(";")
    params: dict[str, str] = {}
    for part in rest.split(";"):
        key, sep, val = part.partition("=")
        if sep:
            params[key.strip().lower()] = val.strip().strip('"')
    return media.strip().lower(), params


def _unsupported(what: str) -> ApiError:
    return ApiError(ErrorCode.UNSUPPORTED_MEDIA, f"unsupported {what}")


def _check_metrics_headers(request: Request) -> None:
    encoding = (request.headers.get("content-encoding") or "snappy").strip().lower()
    if encoding != "snappy":
        raise _unsupported("content encoding")
    media, params = _media(request.headers.get("content-type"))
    if media != "application/x-protobuf" or params.get("proto", RW_PROTO) != RW_PROTO:
        raise _unsupported("content type")
    if (request.headers.get("x-prometheus-remote-write-version") or "").strip() != RW_VERSION:
        raise _unsupported("remote write version")


def _check_logs_headers(request: Request) -> None:
    media = wire.loki_media_type(request.headers.get("content-type"))
    if media is None:
        raise _unsupported("content type")
    encoding = (request.headers.get("content-encoding") or "identity").strip().lower()
    # a protobuf push is snappy-compressed in its body; Alloy and Promtail say so with Content-Encoding: snappy
    allowed = ("identity", "snappy") if media == wire.LOKI_PROTOBUF else ("identity",)
    if encoding not in allowed:
        raise _unsupported("content encoding")


def _too_large() -> ApiError:
    return ApiError(ErrorCode.TOO_LARGE, "request body is too large")


def _check_length(request: Request) -> None:
    declared = request.headers.get("content-length")
    if declared is None:
        return
    declared = declared.strip()
    if not (declared.isascii() and declared.isdigit() and len(declared) <= 12):
        raise ApiError(ErrorCode.MALFORMED, "malformed request")
    if int(declared) > MAX_BODY:
        raise _too_large()


async def _read_body(request: Request) -> bytes:
    """Read the body in chunks; refuse it as soon as it passes ``MAX_BODY`` (never buffer more than that)."""
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > MAX_BODY:
            raise _too_large()
    return bytes(buf)


_Charges = list[tuple[str, int, int]]  # (what, amount, per minute) taken from one push's agent


def _charge(charges: _Charges, agent_id: str, what: str, amount: int, per_minute: int) -> None:
    """Take ``amount`` of the agent's ``what`` quota (``OverQuota`` takes nothing) and note it for ``_refund``."""
    _quota.take(agent_id, what, amount, per_minute)
    charges.append((what, amount, per_minute))


def _refund(agent_id: str, charges: _Charges) -> None:
    """Give back every charge of a push the hub did not take (busy, or its store failed): its retry pays once."""
    while charges:
        what, amount, per_minute = charges.pop()
        _quota.give(agent_id, what, amount, per_minute)


def _metrics(rt: Any, agent: _Agent, body: bytes, charges: _Charges) -> int:
    deadline = wire.decode_deadline(DEFAULT_LIMITS)  # one budget for the snappy and the protobuf stage
    raw = wire.snappy_decode(body, max_output=DEFAULT_LIMITS.max_decompressed_bytes,
                            max_ops=DEFAULT_LIMITS.max_snappy_ops, deadline=deadline)
    # only the hub's own agent's scrape of the hub daemon carries the hub's receipt series; its other scrapes do not
    keep = naming.AGENT_DAEMON_JOB if agent.hub_own else None
    rewritten, samples = wire.rewrite_write_request_counted(raw, agent=agent.id, site=agent.site, deadline=deadline,
                                                            drop_prefixes=HUB_ONLY_PREFIXES, keep_job=keep)  # fmt: skip
    _charge(charges, agent.id, "samples", samples, DEFAULT_LIMITS.quota_samples_per_min)
    sinks.forward_metrics(rt, wire.snappy_encode(rewritten))
    return samples


def _logs(rt: Any, agent: _Agent, body: bytes, content_type: str | None, charges: _Charges) -> int:
    payload = wire.rewrite_loki_push(body, content_type, agent=agent.id, site=agent.site)
    lines = sum(len(s.get("values") or ()) for s in payload.get("streams") or ())
    _charge(charges, agent.id, "lines", lines, DEFAULT_LIMITS.quota_lines_per_min)
    sinks.forward_logs(rt, payload)
    return lines


def _process(rt: Any, agent: _Agent, what: str, body: bytes, work: Callable[[], int], charges: _Charges) -> None:
    """Decode, rewrite, forward and record (steps 8-9, in a worker thread); map every failure to its answer.

    A refusal the agent retries because of the hub, not its data (out of decode time, the store busy, failed or
    missing), gives back the push's ``charges``; a malformed, oversized or over-quota push, or one the store
    refused, keeps them.
    """
    try:
        count = work()
    except (quota.OverQuota, WireError, sinks.SinkMissing, sinks.SinkFailed) as exc:
        if isinstance(exc, TooSlow | sinks.SinkMissing | sinks.SinkFailed) and not isinstance(exc, sinks.SinkRefused):
            _refund(agent.id, charges)
        raise _answer(rt, agent, what, exc) from None
    _receipt(rt, state.Push(agent.id, now_iso(), count, len(body)))


def _answer(rt: Any, agent: _Agent, what: str, exc: Exception) -> ApiError:
    """Record ``exc`` (a refusal from ``_process``'s work) as the agent's last error; return the answer to it."""
    if isinstance(exc, quota.OverQuota):
        _record_error(rt, agent.id, f"{what} push {exc}")
        return _over_quota(exc)
    if isinstance(exc, TooSlow):  # not 413: an agent drops a 413 batch for good, and this one is only a loaded hub
        _record_error(rt, agent.id, f"{what} push decode ran out of time: {exc}")
        return ApiError(ErrorCode.UNAVAILABLE, "busy, retry later", headers={"Retry-After": RETRY_AFTER_S})
    if isinstance(exc, TooLarge):
        _record_error(rt, agent.id, f"{what} push over a cap: {exc}")
        return _too_large()
    if isinstance(exc, WireError):
        _record_error(rt, agent.id, f"{what} push malformed: {exc}")
        return ApiError(ErrorCode.MALFORMED, "malformed request")
    _record_error(rt, agent.id, str(exc))
    if isinstance(exc, sinks.SinkMissing):
        return ApiError(ErrorCode.UNAVAILABLE, "this hub cannot store pushes now")
    if isinstance(exc, sinks.SinkBusy):
        return _busy_error()
    if isinstance(exc, sinks.SinkLogin):  # the hub's own login is stale for a moment (a rotation): retry soon
        warn_limited(log, f"ingest:login:{what}", "observe %s push: %s", what, state.clean_error(str(exc)))  # status only
        return ApiError(ErrorCode.UNAVAILABLE, "this hub cannot store pushes now, retry later",
                        headers={"Retry-After": RETRY_AFTER_S})  # fmt: skip
    if isinstance(exc, sinks.SinkRefused):
        return ApiError(ErrorCode.MALFORMED, "the store refused the data")
    warn_limited(log, f"ingest:sink:{what}", "observe %s push failed: %s", what, state.clean_error(str(exc)))
    return ApiError(ErrorCode.BAD_GATEWAY, "the store did not take the push")


def _take_slot(agent_id: str) -> bool:
    """Take a global slot for ``agent_id`` unless it already holds ``SLOT_SHARE`` of them or none is free."""
    with _lock:
        if _held.get(agent_id, 0) >= SLOT_SHARE or not _slots.acquire(blocking=False):
            return False
        _held[agent_id] = _held.get(agent_id, 0) + 1
    return True


def _give_slot(agent_id: str) -> None:
    with _lock:
        if (left := _held.get(agent_id, 0) - 1) > 0:
            _held[agent_id] = left
        else:
            _held.pop(agent_id, None)
        _slots.release()


async def _ingest(request: Request, app_id: str, what: str, check_headers: Callable[[Request], None],
                  work: Callable[[Any, _Agent, bytes, _Charges], int]) -> Response:  # fmt: skip
    rt = request.app.state.runtime
    if rt is None:
        raise ApiError(ErrorCode.UNAVAILABLE, "the service is starting")
    if auth.bearer(request.headers.get("authorization")) is None:  # no database work
        raise await to_thread.run_sync(_refuse, request, "bad token", limiter=_refusals)
    agent = await to_thread.run_sync(_authenticate, rt, request, app_id)
    check_headers(request)
    _check_length(request)
    key = (agent.id, what)
    with _lock:
        if _busy.get(key, 0) >= PER_AGENT.get(what, 1):
            raise _busy_error()
        _busy[key] = _busy.get(key, 0) + 1
    try:
        try:
            with anyio.fail_after(BODY_DEADLINE_S):
                body = await _read_body(request)
        except TimeoutError:
            raise ApiError(ErrorCode.REQUEST_TIMEOUT, "the request body did not arrive in time") from None
        except ClientDisconnect:  # the agent hung up: nobody reads an answer, and it is not an error here
            return Response(status_code=400)
        charges: _Charges = []
        try:
            _charge(charges, agent.id, "bytes", len(body), DEFAULT_LIMITS.quota_bytes_per_min)
        except quota.OverQuota as exc:
            _record_error(rt, agent.id, f"{what} push {exc}")
            raise _over_quota(exc) from None
        if not _take_slot(agent.id):
            _refund(agent.id, charges)  # refused before any work: its retry pays once
            raise _busy_error()
        try:
            await to_thread.run_sync(_process, rt, agent, what, body, lambda: work(rt, agent, body, charges), charges)
        finally:
            _give_slot(agent.id)
    finally:
        with _lock:
            if (left := _busy.get(key, 0) - 1) > 0:
                _busy[key] = left
            else:
                _busy.pop(key, None)
    return Response(status_code=204)


def _over_quota(exc: quota.OverQuota) -> ApiError:
    return ApiError(ErrorCode.RATE_LIMITED, "over quota, retry later", headers={"Retry-After": str(exc.retry_after)})


def _busy_error() -> ApiError:
    return ApiError(ErrorCode.RATE_LIMITED, "busy, retry later", headers={"Retry-After": RETRY_AFTER_S})


_RESPONSES: dict[int | str, dict[str, Any]] = {
    code: {"description": text} for code, text in (
        (400, "malformed body"), (401, "missing or bad bearer token, or this host is not a hub"),
        (408, "the body did not arrive in time"), (413, "body over a cap"), (415, "unsupported type, encoding or version"), (429, "busy or over the agent's quota, retry later"),
        (502, "the store failed"), (503, "the store is not available, or the hub is too busy to decode the push; retry later"),
    )
}  # fmt: skip


@router.post(INGEST_METRICS_PATH, status_code=204, response_class=Response, responses=_RESPONSES)
async def ingest_metrics(request: Request) -> Response:
    """Take a Prometheus remote write 1.0 push (snappy protobuf) from an agent; bearer token only."""
    return await _ingest(request, sinks.PROMETHEUS, "metrics", _check_metrics_headers, _metrics)


@router.post(INGEST_LOGS_PATH, status_code=204, response_class=Response, responses=_RESPONSES)
async def ingest_logs(request: Request) -> Response:
    """Take a Loki push (snappy protobuf or JSON) from an agent; bearer token only."""
    content_type = request.headers.get("content-type")
    return await _ingest(request, sinks.LOKI, "logs", _check_logs_headers,
                         lambda rt, agent, body, charges: _logs(rt, agent, body, content_type, charges))  # fmt: skip
