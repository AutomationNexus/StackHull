"""The hub's fleet view: each agent's push status from its receipt state, and a site agent's facts from Prometheus.

Notes
-----
The status comes only from what the hub measured itself (``observe.state``, written about every 30 s by the ingest
route and the ``observe.receipts_flush`` schedule), so an agent's clock never counts:

- ``disabled``: the agent is set as not expected (shown, never alerted on), whether or not it pushes;
- ``pending``: not expected yet, but alerting turns on at its first accepted push (``auto_expect``, an agent the
  1.x upgrade created); with no live token it reads ``no-token`` instead, since it cannot push at all;
- ``no-token``: no live push token, so it cannot push (a recent push from a revoked token is not ``ok``);
- ``waiting``: it never pushed;
- ``ok``: an accepted push within ``observe.agent_silent_s``;
- ``stale``: its last push is older than ``agent_silent_s``.

The first that applies wins, so a disabled or token-less agent never reads ``ok`` or healthy.

A site agent's facts (version, installed apps, unhealthy apps, pending updates) are the newest samples of the
``hull_*`` families its own ``/api/metrics`` exports, read back from the hub's Prometheus by the ``agent`` label the
hub stamped on every sample. They are ``None`` whenever they cannot be trusted: the agent is not ``ok``, Prometheus
is not installed or not reachable, or it holds no sample of that agent. ``healthy`` is never true without them.

The query sends Prometheus' own login (``observe.prometheus_login``) and reads at most ``ANSWER_MAX`` bytes; a
failure is logged by exception class only, never with an address, a header or the answer.
"""

from __future__ import annotations

import http.client
import json
import logging
import math
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlencode, urlsplit

from stackhull.core import naming
from stackhull.core.logsetup import warn_limited
from stackhull.observe import registry, sinks, state, tokens

log = logging.getLogger(__name__)

Status = Literal["ok", "stale", "waiting", "no-token", "pending", "disabled"]
QUERY_PATH = "/api/v1/query"
TIMEOUT_S = 3.0  # the whole query, connect to last byte: a slow Prometheus gives null facts, not a slow panel
CACHE_S = 10.0  # an answer (or a failure) is reused this long
ANSWER_MAX = 1024 * 1024
TEXT_MAX = 64  # characters kept of a label value read back (a pushing site chooses its own version label)
RECEIPT_AGENT_LABEL = "observe_agent"  # the agent a receipt series is about (``agent`` is the pusher's, stamped)
RECEIPT_SITE_LABEL = "observe_site"
FACT_FAMILIES = ("site_info", "build_info", "apps_total", "apps_unhealthy", "updates_available")


@dataclass(frozen=True)
class Facts:
    """A site agent's newest exported facts; a field is ``None`` when its family has no sample."""

    version: str | None
    apps_total: int | None
    apps_unhealthy: int | None
    updates_available: int | None


@dataclass(frozen=True)
class AgentStatus:
    """One agent's fleet status."""

    agent_id: str
    status: Status
    healthy: bool
    facts: Facts | None


def _now() -> float:
    """Return the current epoch seconds (tests patch this)."""
    return time.time()


def status_of(agent: Any, st: state.AgentState | None, live_tokens: int, silent_s: float, now: float) -> Status:
    """Return the agent's status from its receipt state (see the module notes for the order)."""
    if not agent.expected:
        if not getattr(agent, "auto_expect", False):
            return "disabled"
        return "pending" if live_tokens > 0 else "no-token"
    if live_tokens <= 0:
        return "no-token"
    last = st.last_push_ts if st is not None else 0.0
    if not last:
        return "waiting"
    return "ok" if now - last <= silent_s else "stale"


def receipt_samples(rt: Any) -> tuple[list[tuple[dict[str, str], float]], list[tuple[dict[str, str], float]]]:
    """Return ``(expected, last_push)`` samples of every registered agent; ``last_push`` is 0 for one that never pushed.

    Labelled ``observe_agent``, ``observe_site`` and ``kind``, never ``agent``/``site``: these series reach the hub's
    Prometheus through the hub's own push, whose ingest stamps ``agent``/``site`` with the hub's values
    (``wire.STAMPED_LABELS``), which would fold every agent into one series.
    """
    states = state.all_states(rt.db)
    expected, last = [], []
    for a in registry.agents(rt.settings):
        labels = {RECEIPT_AGENT_LABEL: a.id, RECEIPT_SITE_LABEL: a.site, "kind": a.kind}
        st = states.get(a.id)
        expected.append((labels, 1.0 if a.expected else 0.0))
        last.append((dict(labels), st.last_push_ts if st is not None else 0.0))
    return expected, last


# -- Prometheus -------------------------------------------------------------------------------------------------

Getter = Callable[[str, dict[str, str], float], tuple[int, bytes]]


def _get(url: str, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
    """GET ``url`` over plain HTTP on the bridge; return the status and at most ``ANSWER_MAX + 1`` bytes.

    ``timeout`` bounds the whole exchange, not each socket call: an answer that trickles in is cut off at the
    deadline (``TimeoutError``). Redirects are never followed.
    """
    deadline = time.monotonic() + timeout
    u = urlsplit(url)
    conn = http.client.HTTPConnection(u.hostname, u.port, timeout=timeout)
    try:
        conn.request("GET", f"{u.path}?{u.query}", headers=headers)
        resp = conn.getresponse()
        chunks: list[bytes] = []
        size = 0
        while size <= ANSWER_MAX:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("prometheus answer took too long")
            if conn.sock is not None:
                conn.sock.settimeout(left)
            chunk = resp.read1(min(64 * 1024, ANSWER_MAX + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        return int(resp.status), b"".join(chunks)
    finally:
        conn.close()


_fetch: Getter = _get  # a seam for the tests
_cache_lock = threading.Lock()
_cached: tuple[float, list[dict[str, Any]] | None] | None = None  # (monotonic time, answer)


def _query() -> str:
    names = "|".join(naming.metric(f) for f in FACT_FAMILIES)
    return f'{{__name__=~"{names}",agent!=""}}'


def forget_cache() -> None:
    """Drop the cached query answer (tests; a caller that must see Prometheus now)."""
    global _cached
    with _cache_lock:
        _cached = None


def query_facts(rt: Any) -> list[dict[str, Any]] | None:
    """Return the instant-query result of the fact families, or ``None`` when Prometheus cannot answer.

    An answer, a failure included, is reused for ``CACHE_S``: the panel polls, and a dead Prometheus should cost one
    ``TIMEOUT_S`` wait per window, not one per poll.
    """
    global _cached
    now = time.monotonic()
    with _cache_lock:
        if _cached is not None and now - _cached[0] < CACHE_S:
            return _cached[1]
    result = _query_facts(rt)
    with _cache_lock:
        _cached = (time.monotonic(), result)
    return result


def _query_facts(rt: Any) -> list[dict[str, Any]] | None:
    try:
        if sinks.PROMETHEUS in sinks.missing(rt):
            return None
        base = sinks.store_base(rt, sinks.PROMETHEUS)
        url = f"{base}{QUERY_PATH}?{urlencode({'query': _query()})}"
        status, body = _fetch(url, {"Accept": "application/json", **sinks.metrics_login(rt)}, TIMEOUT_S)
        if status != 200 or len(body) > ANSWER_MAX:
            warn_limited(log, "fleet:prometheus", "fleet facts: prometheus answered %s", status)
            return None
        doc = json.loads(body)
        result = doc["data"]["result"] if doc.get("status") == "success" else None
        return result if isinstance(result, list) else None
    except Exception as exc:  # unreachable, a bad answer, a store that cannot be read: no facts, never a crash
        sinks.forget_addresses()
        warn_limited(log, "fleet:prometheus", "fleet facts: prometheus query failed (%s)", type(exc).__name__)
        return None


def _text(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    return state.clean_error(value)[:TEXT_MAX] or None


def _count(value: Any) -> int | None:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return int(n) if math.isfinite(n) and n >= 0 else None


def facts_by_agent(result: Iterable[Any]) -> dict[str, Facts]:
    """Group a query result by its stamped ``agent`` label into ``Facts`` (an agent with no sample is absent)."""
    found: dict[str, dict[str, Any]] = {}
    for item in result:
        if not isinstance(item, dict) or not isinstance(item.get("metric"), dict):
            continue
        metric, value = item["metric"], item.get("value")
        agent, name = metric.get("agent"), str(metric.get("__name__", ""))
        if not isinstance(agent, str) or not agent or not name.startswith(naming.METRIC_PREFIX):
            continue
        fam = name[len(naming.METRIC_PREFIX):]
        got = found.setdefault(agent, {})
        if fam in ("site_info", "build_info"):
            got.setdefault("version", _text(metric.get("version")))
        elif fam in FACT_FAMILIES and isinstance(value, list) and len(value) == 2:
            got[fam] = _count(value[1])
    return {a: Facts(version=g.get("version"), apps_total=g.get("apps_total"),
                     apps_unhealthy=g.get("apps_unhealthy"), updates_available=g.get("updates_available"))
            for a, g in found.items()}  # fmt: skip


# -- the view ---------------------------------------------------------------------------------------------------


def statuses(rt: Any, agents: list[Any], *, with_facts: bool = True) -> dict[str, AgentStatus]:
    """Return each agent's status by id; Prometheus is asked once, and only when a site agent is ``ok``."""
    states = state.all_states(rt.db)
    silent_s = float(rt.settings.observe.agent_silent_s)
    now = _now()
    out: dict[str, AgentStatus] = {}
    for a in agents:
        live = len(tokens.list_tokens(rt.db, a.id, include_revoked=False))
        out[a.id] = AgentStatus(a.id, status_of(a, states.get(a.id), live, silent_s, now), False, None)
    facts: dict[str, Facts] = {}
    if with_facts and any(a.kind == "site" and out[a.id].status == "ok" for a in agents):
        result = query_facts(rt)
        facts = facts_by_agent(result) if result is not None else {}
    for a in agents:
        cur = out[a.id]
        f = facts.get(a.id) if a.kind == "site" and cur.status == "ok" else None
        if a.kind == "site":
            healthy = cur.status == "ok" and f is not None and f.apps_unhealthy == 0
        else:
            healthy = cur.status == "ok"
        out[a.id] = AgentStatus(a.id, cur.status, healthy, f)
    return out


__all__ = ["AgentStatus", "Facts", "Status", "facts_by_agent", "forget_cache", "query_facts", "receipt_samples", "status_of",
           "statuses"]
