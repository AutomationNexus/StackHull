"""The weekly update digest (Phase 4): one notification and one activity row a week.

A scheduled ``update.digest`` job counts what the operator could apply -- every app with an offer whose
profile announces, and how many of those are in the safe set -- and emits ``update_digest``. The
``updates.digest`` activity row is the guard: a daily scheduler trigger fires it only once a week.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from stackhull.core import activity
from stackhull.core.jobs import JobContext, register_kind
from stackhull.lifecycle import records
from stackhull.notify import emit
from stackhull.updates import apply, policy

log = logging.getLogger(__name__)

KIND = "update.digest"
NAME = "updates.digest"
ACTION = "updates.digest"
AT = "09:00"
JITTER_SECONDS = 900
EVERY = timedelta(days=7)
GRACE = timedelta(hours=12)  # a daily trigger may fire slightly early after a restart; a week minus the grace


def counts(rt: Any) -> dict[str, int]:
    """Return ``available``, ``safe`` and ``manual`` app counts (offer rows, announcing profiles only)."""
    installed = set(records.installed_apps(rt.db))
    rows = rt.db.connection().execute(
        "SELECT DISTINCT app_id FROM updates WHERE available_digest IS NOT NULL OR available_tag IS NOT NULL"
    ).fetchall()
    apps = {r["app_id"] for r in rows} & installed
    apps = {a for a in apps if policy.profile_of(rt, a) in policy.ANNOUNCING}
    safe = {e["app"] for e in apply.safe_plan(rt)} & apps
    return {"available": len(apps), "safe": len(safe), "manual": len(apps - safe)}


def _last_digest(rt: Any) -> datetime | None:
    """Return when the last digest was recorded, or ``None``."""
    row = rt.db.connection().execute(
        "SELECT ts FROM activity WHERE action = ? ORDER BY id DESC LIMIT 1", (ACTION,)).fetchone()
    if row is None:
        return None
    try:
        return datetime.fromisoformat(row["ts"].replace("Z", "+00:00"))
    except ValueError:  # a hand-edited row never blocks the digest
        return None


def due(rt: Any, now: datetime | None = None) -> bool:
    """Return True when a digest is owed: never sent, or the last one is a week old."""
    last = _last_digest(rt)
    if last is None:
        return True
    now = now or datetime.now(UTC)
    return now - last >= EVERY - GRACE


def send(rt: Any, *, actor: str, job_id: int | None = None) -> dict[str, int]:
    """Emit the digest and record it; returns the counts (all zero: nothing is sent)."""
    found = counts(rt)
    if found["available"]:
        emit("update_digest", week=datetime.now(UTC).date().isoformat(), job_id=job_id, **found)
    activity.record(rt.db, actor=actor, action=ACTION, detail=found)  # fmt: skip
    return found


def _job(ctx: JobContext, params: dict[str, Any]) -> None:
    """Send the digest when one is owed; a send that raises fails the job instead of reading as sent.

    Nothing is recorded for a failed send, so the digest stays owed and the next daily trigger tries again.
    """
    try:
        if due(ctx.runtime, datetime.now(UTC)):
            send(ctx.runtime, actor="scheduler", job_id=ctx.job_id)
    except Exception as exc:
        ctx.log(f"the update digest was not sent ({type(exc).__name__}); the next daily run tries again")
        raise


def scheduled(rt: Any) -> int | None:
    """Submit the digest job when one is due; the scheduler's daily hook."""
    return rt.runner.submit(KIND, {}, actor="scheduler") if due(rt) else None


def register_schedule(scheduler: Any) -> None:
    """Schedule the weekly digest as a daily trigger guarded by the last digest's age."""
    from stackhull.core.scheduler import Daily

    scheduler.register(NAME, Daily(AT, jitter=JITTER_SECONDS), scheduled)


register_kind(KIND, _job, locks=lambda params, rt: [])
