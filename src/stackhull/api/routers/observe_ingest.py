"""Observe push ingest: Prometheus remote write 1.0 and Loki push from registered agents, into the hub's stores.

Notes
-----
These two routes are public (``deps.PUBLIC_ROUTES``): no session, no SSO, no CSRF, and no cookie is ever read. The
only credential is an agent's bearer token (``observe.auth``), and the agent's identity (its id and site) comes
from the token's record alone; a client's own ``agent``/``site`` labels are dropped and the hub's stamped
(``observe.wire``). Each request is checked in a fixed order, and nothing about the body is looked at before the
caller is known:

1. 404 unless this host's federation role is ``hub``.
2. 401 (``WWW-Authenticate: Bearer``) when no token is live at all, or the header is missing, malformed, unknown,
   revoked, or of an agent that is no longer registered.
3. 503 when Prometheus or Loki (the one this route feeds) is not installed: fail closed.
4. Headers only: 415 for a ``Content-Encoding`` other than the route's own (``snappy`` for remote write, as the
   protocol sets; none or ``identity`` for Loki), another content type, or a remote-write version other than
   ``0.1.0`` (remote write 2.0 is refused); 413 when ``Content-Length`` is over the compressed cap.
5. 429 (``Retry-After: 5``) when ``CONCURRENCY`` pushes are already in progress.
6. The body is read in chunks and refused with 413 as soon as it passes the cap, then decoded and rewritten in a
   worker thread: 400 malformed, 413 over a cap.
7. The rewritten push goes to the store over the bridge: 503 when it has no address, 502 when it fails, 400 when
   it refuses the data (so the agent drops that batch instead of retrying it forever), 429 when it is busy.
8. 204, and the agent's receipt (time, samples or lines, bytes) is recorded.

Every refusal answers a short fixed message and never echoes the request. A failure after step 2 is recorded as
the agent's redacted ``last_error``. The presented token is never logged, stored or returned.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from anyio import to_thread
from fastapi import APIRouter, Request, Response

from stackhull.api.errors import ApiError, ErrorCode
from stackhull.api.hosts import INGEST_LOGS_PATH, INGEST_METRICS_PATH
from stackhull.core.db import now_iso
from stackhull.core.logsetup import warn_limited
from stackhull.core.redaction import redact
from stackhull.observe import auth, registry, sinks, state, tokens, wire
from stackhull.observe.limits import DEFAULT_LIMITS, TooLarge, WireError

log = logging.getLogger(__name__)
router = APIRouter()  # the full paths live on the routes; see app.ROUTERS

CONCURRENCY = 2
RETRY_AFTER_S = "5"
RW_VERSION = "0.1.0"
RW_PROTO = "prometheus.WriteRequest"  # the only proto= a remote-write 1.0 content type may name
MAX_BODY = DEFAULT_LIMITS.max_compressed_bytes
_slots = threading.BoundedSemaphore(CONCURRENCY)

_UNAUTHORIZED = {"WWW-Authenticate": "Bearer"}


class _Agent:
    __slots__ = ("id", "site")

    def __init__(self, agent_id: str, site: str) -> None:
        self.id, self.site = agent_id, site


def _client(request: Request) -> str:
    return str((request.scope.get("client") or ("-",))[0])


def _refuse(request: Request, why: str) -> ApiError:
    """Return the 401; the log line names the reason and the peer, never the header."""
    key = redact(f"ingest:{why}:{_client(request)}")[:100]
    warn_limited(log, key, "refused observe push: %s from %s", why, _client(request))
    return ApiError(ErrorCode.UNAUTHORIZED, "authentication required", headers=dict(_UNAUTHORIZED))


def _authenticate(rt: Any, request: Request, app_id: str) -> _Agent:
    """Check the role, the bearer token and the store (steps 1-3); read headers and the database only."""
    if rt.settings.federation.role != "hub":
        raise ApiError(ErrorCode.NOT_FOUND, "not found")
    if not tokens.has_live(rt.db):
        raise _refuse(request, "no live token")
    agents = registry.agents(rt.settings)
    agent_id = auth.resolve(rt.db, request.headers.get("authorization"), [a.id for a in agents])
    if agent_id is None:
        raise _refuse(request, "bad token")
    agent = next(a for a in agents if a.id == agent_id)
    if app_id in sinks.missing(rt):
        state.record_error(rt.db, agent.id, f"this hub has no {app_id}")
        raise ApiError(ErrorCode.UNAVAILABLE, "this hub cannot store pushes now")
    return _Agent(agent.id, agent.site)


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
    encoding = (request.headers.get("content-encoding") or "identity").strip().lower()
    if encoding != "identity":
        raise _unsupported("content encoding")
    if wire.loki_media_type(request.headers.get("content-type")) is None:
        raise _unsupported("content type")


def _too_large() -> ApiError:
    return ApiError(ErrorCode.TOO_LARGE, "request body is too large")


def _check_length(request: Request) -> None:
    declared = request.headers.get("content-length")
    if declared is None:
        return
    if not declared.strip().isdigit():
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


def _count_samples(raw: bytes) -> int:
    """Count the samples of a rewritten (hub-built, so well-formed) ``WriteRequest``."""
    count = 0
    for series in wire.iter_fields(raw):
        count += sum(1 for f in wire.iter_fields(raw, series.value_start, series.end) if f.number == 2)
    return count


def _metrics(rt: Any, agent: _Agent, body: bytes) -> int:
    raw = wire.snappy_decode(body, max_output=DEFAULT_LIMITS.max_decompressed_bytes)
    rewritten = wire.rewrite_write_request(raw, agent=agent.id, site=agent.site)
    sinks.forward_metrics(rt, wire.snappy_encode(rewritten))
    return _count_samples(rewritten)


def _logs(rt: Any, agent: _Agent, body: bytes, content_type: str | None) -> int:
    payload = wire.rewrite_loki_push(body, content_type, agent=agent.id, site=agent.site)
    sinks.forward_logs(rt, payload)
    return sum(len(s.get("values") or ()) for s in payload.get("streams") or ())


def _process(rt: Any, agent: _Agent, what: str, body: bytes, work: Callable[[], int]) -> None:
    """Decode, rewrite, forward and record (steps 6-8, in a worker thread); map every failure to its answer."""
    try:
        count = work()
    except TooLarge as exc:
        state.record_error(rt.db, agent.id, f"{what} push over a cap: {exc}")
        raise _too_large() from None
    except WireError as exc:
        state.record_error(rt.db, agent.id, f"{what} push malformed: {exc}")
        raise ApiError(ErrorCode.MALFORMED, "malformed request") from None
    except sinks.SinkMissing as exc:
        state.record_error(rt.db, agent.id, str(exc))
        raise ApiError(ErrorCode.UNAVAILABLE, "this hub cannot store pushes now") from None
    except sinks.SinkBusy as exc:
        state.record_error(rt.db, agent.id, str(exc))
        raise ApiError(ErrorCode.RATE_LIMITED, "busy, retry later", headers={"Retry-After": RETRY_AFTER_S}) from None
    except sinks.SinkRefused as exc:
        state.record_error(rt.db, agent.id, str(exc))
        raise ApiError(ErrorCode.MALFORMED, "the store refused the data") from None
    except sinks.SinkFailed as exc:
        state.record_error(rt.db, agent.id, str(exc))
        warn_limited(log, f"ingest:sink:{what}", "observe %s push failed: %s", what, state.clean_error(str(exc)))
        raise ApiError(ErrorCode.BAD_GATEWAY, "the store did not take the push") from None
    state.flush(rt.db, [state.Push(agent.id, now_iso(), count, len(body))])


async def _ingest(request: Request, app_id: str, what: str, check_headers: Callable[[Request], None],
                  work: Callable[[Any, _Agent, bytes], int]) -> Response:  # fmt: skip
    rt = request.app.state.runtime
    if rt is None:
        raise ApiError(ErrorCode.UNAVAILABLE, "the service is starting")
    agent = await to_thread.run_sync(_authenticate, rt, request, app_id)
    check_headers(request)
    _check_length(request)
    if not _slots.acquire(blocking=False):
        raise ApiError(ErrorCode.RATE_LIMITED, "busy, retry later", headers={"Retry-After": RETRY_AFTER_S})
    try:
        body = await _read_body(request)
        await to_thread.run_sync(_process, rt, agent, what, body, lambda: work(rt, agent, body))
    finally:
        _slots.release()
    return Response(status_code=204)


_RESPONSES: dict[int | str, dict[str, Any]] = {
    code: {"description": text} for code, text in (
        (400, "malformed body"), (401, "missing or bad bearer token"), (404, "this host is not a hub"),
        (413, "body over a cap"), (415, "unsupported type, encoding or version"), (429, "busy, retry later"),
        (502, "the store failed"), (503, "the store is not available"),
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
                         lambda rt, agent, body: _logs(rt, agent, body, content_type))  # fmt: skip
