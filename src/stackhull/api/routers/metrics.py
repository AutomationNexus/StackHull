"""``metrics`` route: the daemon's own health and this site's fleet facts as Prometheus text 0.0.4.

Hand-written exposition, gauges only. Every sample is a number.
Labels taken from stored data are the site id, app ids (``app``, from the stats history rows) and, on a
hub, each observe agent's id, site and kind (as ``observe_agent``/``observe_site``/``kind``: ``agent`` and ``site``
are the labels the hub's ingest stamps on whatever it receives); settings and the registry validate them down to slugs and
``escape_label`` escapes every label value anyway. Error text, tokens and secrets never enter the body.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse

from stackhull import __version__
from stackhull.api.deps import get_runtime
from stackhull.core import naming
from stackhull.core.logsetup import warn_limited

router = APIRouter(prefix="/api")  # the full path lives on the router; see app.ROUTERS
Runtime = Annotated[Any, Depends(get_runtime)]
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
FD_DIR = "/proc/self/fd"
log = logging.getLogger(__name__)

Sample = tuple[dict[str, str], float]
APP_FRESH_S = 90.0  # an app's stats row older than this is omitted: the 60 s sampler missed a round
APP_FUTURE_S = 5.0  # a row dated further ahead (written before the clock stepped back) never counts as fresh


def escape_label(value: str) -> str:
    """Escape a label value for the exposition format (backslash, double quote, newline)."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def fds_readable() -> bool:
    """Return whether the descriptor directory can be listed (Linux)."""
    return os.access(FD_DIR, os.R_OK)


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.3f}"


def _now() -> float:
    """Return the current epoch seconds (tests patch this; the stats history stores the same clock)."""
    return time.time()


def _family(name: str, text: str, samples: list[Sample], kind: str = "gauge") -> list[str]:
    lines = [f"# HELP {name} {text}", f"# TYPE {name} {kind}"]
    for labels, value in samples:
        tag = ",".join(f'{k}="{escape_label(v)}"' for k, v in labels.items())
        lines.append(f"{name}{{{tag}}} {_number(value)}" if tag else f"{name} {_number(value)}")
    return lines


def _failed_24h(db: Any) -> int:
    cutoff = (datetime.now(UTC) - timedelta(hours=24)).isoformat(timespec="seconds").replace("+00:00", "Z")
    row = db.connection().execute(
        "SELECT COUNT(*) FROM jobs WHERE status = 'failed' AND finished_at >= ?", (cutoff,)
    ).fetchone()
    return int(row[0])


def _installed(db: Any) -> int:
    from stackhull.lifecycle.records import installed_apps

    return len(installed_apps(db))


def _updates_available(db: Any) -> int:
    """Installed apps with a pending offer the held value differs from (an errored check keeps it).

    A removed app keeps its row (``installed = 0``) and its ``updates`` rows, so the installed
    filter keeps a lingering offer from counting as an update nobody can apply.
    """
    row = db.connection().execute(
        "SELECT COUNT(DISTINCT app_id) FROM updates WHERE app_id IN (SELECT id FROM apps WHERE installed = 1)"
        " AND ((available_digest IS NOT NULL AND available_digest IS NOT held_digest)"
        " OR (available_tag IS NOT NULL AND available_tag IS NOT held_tag))"
    ).fetchone()
    return int(row[0])


def _unhealthy(rt: Any) -> int | None:
    """Apps not fully running, from the panel's cached attention document; ``None`` when it failed.

    Stopped, partial and healthcheck-failing apps each carry ``app.exited`` or ``app.unhealthy``;
    the document is at most 15 s old and shares its Docker calls with the panel's badge, so a
    scrape costs no more than a panel refresh. A failure is logged (limited) and the family is
    omitted, so the alert rules never read a broken build as "every app healthy".
    """
    try:
        from stackhull.lifecycle import attention

        doc = attention.attention(rt)
    except Exception as exc:  # a broken attention build must not take the scrape down
        warn_limited(log, "metrics:attention", "the attention document failed: %s", exc)
        return None
    return len({i["app_id"] for i in doc["items"]
                if i["kind"] in ("app.exited", "app.unhealthy") and i.get("app_id")})  # fmt: skip


def _app_families(rt: Any) -> list[list[str]]:
    """Per-app container figures from each app's newest ``stats_container`` row no older than ``APP_FRESH_S``.

    Rows come from the 60 s ``system.stats_sample`` schedule; a stale or missing row omits the app's series
    rather than repeating an old figure, and a row dated more than ``APP_FUTURE_S`` ahead (the clock stepped back)
    is ignored rather than staying fresh until the clock catches up. ``hull_app_up`` is 1 for an app with a fresh row; an installed app
    without one reads 0 only while the sampler itself is fresh (some app has a fresh row), so a sampler that
    stopped omits the family instead of calling every app down. A family with no sample is left out.
    """
    now = _now()
    rows = rt.db.connection().execute(
        "SELECT s.app, s.cpu_percent, s.mem_used, s.mem_limit, s.net_rx_bytes, s.net_tx_bytes FROM stats_container s"
        " JOIN (SELECT app, MAX(at) AS at FROM stats_container WHERE at >= ? AND at <= ? GROUP BY app) m"
        " ON s.app = m.app AND s.at = m.at ORDER BY s.app", (now - APP_FRESH_S, now + APP_FUTURE_S),
    ).fetchall()  # fmt: skip
    fresh = {str(r[0]): r for r in rows}
    cpu: list[Sample] = [({"app": a}, float(r[1])) for a, r in fresh.items() if r[1] is not None]
    up: list[Sample] = []
    if fresh:
        up = sorted([({"app": a}, 1) for a in fresh] + [({"app": a}, 0) for a in _installed_ids(rt.db) if a not in fresh],
                    key=lambda s: s[0]["app"])  # fmt: skip
    specs = [
        ("app_cpu_percent", "CPU use of the app's containers, percent of one core summed.", cpu, "gauge"),
        ("app_memory_bytes", "Memory used by the app's containers.", [({"app": a}, r[2]) for a, r in fresh.items()], "gauge"),
        ("app_memory_limit_bytes", "Memory limit of the app's containers summed; the host's memory when unlimited.",
         [({"app": a}, r[3]) for a, r in fresh.items()], "gauge"),
        ("app_net_rx_bytes", "Network bytes received by the app's running containers since each started, summed. "
         "A gauge, not a counter: a container that restarts or stops lowers it.",
         [({"app": a}, r[4]) for a, r in fresh.items()], "gauge"),
        ("app_net_tx_bytes", "Network bytes sent by the app's running containers since each started, summed. "
         "A gauge, not a counter: a container that restarts or stops lowers it.",
         [({"app": a}, r[5]) for a, r in fresh.items()], "gauge"),
        ("app_up", "1 when the app has running containers in the last stats round, else 0.", up, "gauge"),
    ]  # fmt: skip
    return [_family(naming.metric(name), text, samples, kind) for name, text, samples, kind in specs if samples]


def _receipt_families(rt: Any) -> list[list[str]]:
    """On a hub: whether each registered agent is expected to push, and when the hub last accepted one of its pushes.

    The time is the hub's own receipt clock (``observe_agent_state``, written about every 30 s); 0 means the agent
    never pushed, so ``time() - last_push > agent_silent_s`` also fires for an agent that never did. Any other role
    exports neither family. A failed read omits both rather than claiming every agent silent.
    """
    if getattr(rt.settings.federation, "role", None) != "hub":
        return []
    from stackhull.observe import fleet  # lazy: the observe package imports the lifecycle

    try:
        expected, last = fleet.receipt_samples(rt)
    except Exception as exc:
        warn_limited(log, "metrics:receipts", "the observe agent receipts could not be read: %s", type(exc).__name__)
        return []
    if not expected:
        return []
    return [
        _family(naming.metric("observe_agent_expected"), "1 when the agent is expected to push (alerted on), else 0.",
                expected),  # fmt: skip
        _family(naming.metric("observe_agent_last_push_timestamp_seconds"),
                "Unix time the hub last accepted a push from the agent, by the hub's clock; 0 when it never pushed.",
                last),  # fmt: skip
    ]


def _installed_ids(db: Any) -> list[str]:
    from stackhull.lifecycle.records import installed_apps

    return [str(a) for a in installed_apps(db)]


def render(request: Request, rt: Any) -> str:
    """Build the whole body: the daemon's families, then this site's fleet facts."""
    state = request.app.state
    queue = rt.runner.queue_stats()
    scheduler = getattr(state, "scheduler", None)
    hub = getattr(state, "event_hub", None)  # created lazily by the first job stream
    site = getattr(rt.settings, "site", None)
    site_id = (getattr(site, "id", None) or "") if site is not None else ""
    fams: list[list[str]] = [_family(naming.metric("build_info"), "Daemon version; always 1.", [({"version": __version__}, 1)])]
    if fds_readable():
        try:
            fams.append(_family(naming.metric("process_open_fds"), "Open file descriptors of the daemon process.",
                                [({}, len(os.listdir(FD_DIR)))]))  # fmt: skip
        except OSError:  # the process may lose the directory between the check and the listing
            pass
    fams += [
        _family(naming.metric("process_threads"), "Live threads in the daemon process.", [({}, threading.active_count())]),
        _family(naming.metric("db_connections"), "SQLite connections owned by a live thread.", [({}, rt.db.open_connections())]),
        _family(naming.metric("jobs"), "Jobs by status (queued or running).",
                [({"status": "queued"}, queue["queued"] or 0), ({"status": "running"}, queue["running"] or 0)]),  # fmt: skip
        _family(naming.metric("jobs_oldest_queued_seconds"), "Age of the oldest queued job; 0 when none is queued.",
                [({}, queue["oldest_queued_age_s"] or 0)]),  # fmt: skip
        _family(naming.metric("jobs_failed_24h"), "Jobs that failed in the last 24 hours.", [({}, _failed_24h(rt.db))]),
        _family(naming.metric("scheduler_alive"), "1 when the scheduler loop thread is running, else 0.",
                [({}, 1 if scheduler is not None and scheduler.alive else 0)]),  # fmt: skip
        _family(naming.metric("scheduler_lag_seconds"), "Seconds the most overdue schedule is late; small values are normal.",
                [({}, scheduler.lag_seconds(datetime.now().astimezone()) if scheduler is not None else 0)]),  # fmt: skip
        _family(naming.metric("sse_job_subscribers"), "Open job event streams.", [({}, hub.count if hub is not None else 0)]),
        _family(naming.metric("log_streams"), "Open container log streams.", [({}, state.log_streams.count())]),
        _family(naming.metric("shell_sessions"), "Open shell sessions.", [({}, len(state.shell_sessions.live()))]),
    ]
    fams += [
        _family(naming.metric("site_info"), "This install's site id (empty until set) and version; always 1.",
                [({"site": site_id, "version": __version__}, 1)]),  # fmt: skip
        _family(naming.metric("site_configured"), "1 when the operator set a site id, else 0.",
                [({}, 1 if site_id else 0)]),  # fmt: skip
        _family(naming.metric("apps_total"), "Installed apps, custom and missing-definition ones included.",
                [({}, _installed(rt.db))]),  # fmt: skip
        _family(naming.metric("updates_available"), "Installed apps with a pending update offer, manual-only ones included.",
                [({}, _updates_available(rt.db))]),  # fmt: skip
    ]
    sick = _unhealthy(rt)
    if sick is not None:  # a failed attention build omits the family rather than claiming zero
        fams.append(_family(naming.metric("apps_unhealthy"),
                            "Installed apps not fully running: stopped, partial or failing a healthcheck.",
                            [({}, sick)]))  # fmt: skip
    fams += _app_families(rt)
    fams += _receipt_families(rt)
    return "\n".join(line for fam in fams for line in fam) + "\n"


@router.get("/metrics", response_class=PlainTextResponse)
def metrics(request: Request, rt: Runtime) -> PlainTextResponse:
    """Daemon health gauges in Prometheus text format; admin only like every route."""
    return PlainTextResponse(render(request, rt), media_type=CONTENT_TYPE)
