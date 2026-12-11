"""After ``cs adopt``: sync the app links through the running service, then report every link that is not fine.

The sync is queued as the service's own ``links.sync`` job (the route ``cs links sync`` uses), never run in this
process: the service is up by now, and two processes reconciling the same links race on the database and the app
locks. Only a broken ``auto`` link fails the check; an intended state, a link the operator set to ``manual`` or
``off``, and a sync that cannot run or does not finish in time are warnings.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from stackhull.cli.client import ApiFailure, CallTimeout, DaemonDown
from stackhull.core.runtime import BootstrapError
from stackhull.links.reconcile import needs_attention

RESYNC = "cs links sync"
SYNC_WAIT_S = 600.0  # a full sync health-gates and may restart consumers; a big host takes minutes
POLL_S = 2.0
REASON_MAX = 160
_TERMINAL = ("succeeded", "failed", "cancelled", "interrupted")
_clock = time.monotonic  # the seams a test replaces, so no unit test really sleeps
_sleep = time.sleep


def _text(row: dict[str, Any]) -> str:
    return f"{row['consumer']} ← {row['provider']} ({row['capability']}): {row['status']}"


def _reason(row: dict[str, Any]) -> str:
    why = row.get("last_error") or ""
    return f" — {why[:REASON_MAX]}{'…' if len(why) > REASON_MAX else ''}" if why else ""


def _wait(client: Any, job: int, wait: float) -> dict[str, Any] | None:
    """Return the job once it is terminal, or ``None`` when ``wait`` seconds pass first."""
    deadline = _clock() + wait
    while True:
        try:
            rec = client.get(f"/api/jobs/{job}")
            if rec["status"] in _TERMINAL:
                return rec
        except CallTimeout:  # a busy service; the deadline bounds the wait
            pass
        if _clock() >= deadline:
            return None
        _sleep(POLL_S)


def _report(rows: list[dict[str, Any]], out: Callable[[str], None]) -> bool:
    broken = [r for r in rows if r["mode"] == "auto" and needs_attention(r["status"], r["last_error"])]
    for r in rows:
        if r in broken or (r["mode"] == "auto" and r["status"] == "ok"):
            continue
        what = f"set to {r['mode']} by the operator, not synced" if r["mode"] != "auto" else "intended"
        out(f"warning: link {_text(r)} ({what}){_reason(r)}")
        if r.get("hint"):
            out(f"  {r['hint']}")
    if not broken:
        out(f"links: {len(rows)} checked, none broken")
        return True
    out(f"links: {len(broken)} of {len(rows)} broken (the adoption itself is applied):")
    for r in broken:
        out(f"  {_text(r)}{_reason(r)}")
        if r.get("hint"):
            out(f"    {r['hint']}")
    out(f"fix each cause, then run `{RESYNC}` and check that it exits 0; "
        "`cs adopt --rollback` still undoes the adoption")
    return False


def check(client_factory: Callable[[], Any], out: Callable[[str], None], *, wait: float = SYNC_WAIT_S) -> bool:
    """Queue a sync of every link, wait for it, and report; ``False`` only when an ``auto`` link is broken."""
    try:
        client = client_factory()
        job = client.post("/api/links/sync-all", {})["job_id"]
        rec = _wait(client, job, wait)
        if rec is None:
            out(f"warning: the link sync (job {job}) did not finish within {wait:.0f}s, so the links were not "
                f"checked; when it has finished, run `{RESYNC}`")
            return True
        if rec["status"] != "succeeded":
            out(f"warning: the link sync (job {job}) ended {rec['status']}, so the links were not checked; "
                f"run `{RESYNC}`")
            return True
        rows = client.get("/api/links")
    except (DaemonDown, CallTimeout, ApiFailure, BootstrapError, OSError, ValueError) as exc:
        out(f"warning: the app links could not be synced ({type(exc).__name__}); once the service answers, "
            f"run `{RESYNC}`")
        return True
    return _report(rows, out)


__all__ = ["RESYNC", "check"]
