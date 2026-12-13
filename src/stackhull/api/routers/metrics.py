"""``metrics`` route: the daemon's own health and this site's fleet facts as Prometheus text 0.0.4.

Hand-written exposition, gauges only. Every sample is a number. The one label taken from stored
data is the site id, which settings validate down to a slug and ``escape_label`` escapes like any
other; app ids, error text and secrets never enter the body.
"""

from __future__ import annotations

import logging
import os
import threading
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


def escape_label(value: str) -> str:
    """Escape a label value for the exposition format (backslash, double quote, newline)."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def fds_readable() -> bool:
    """Return whether the descriptor directory can be listed (Linux)."""
    return os.access(FD_DIR, os.R_OK)


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.3f}"


def _family(name: str, text: str, samples: list[Sample]) -> list[str]:
    lines = [f"# HELP {name} {text}", f"# TYPE {name} gauge"]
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
    return "\n".join(line for fam in fams for line in fam) + "\n"


@router.get("/metrics", response_class=PlainTextResponse)
def metrics(request: Request, rt: Runtime) -> PlainTextResponse:
    """Daemon health gauges in Prometheus text format; admin only like every route."""
    return PlainTextResponse(render(request, rt), media_type=CONTENT_TYPE)
