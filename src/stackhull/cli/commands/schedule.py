"""``hull schedule``: list the scheduler's automations and run one now."""

from __future__ import annotations

import argparse
from typing import Any
from urllib.parse import quote

from stackhull.cli.client import LocalClient
from stackhull.cli.commands._common import _show_job, follow
from stackhull.cli.output import say, say_json


def _trigger(t: dict[str, Any] | None) -> str:
    if t is None:
        return "off"
    when = f"every {t['seconds']:g}s" if t["kind"] == "interval" else f"daily {t['at']}"
    return when + (f" +{t['jitter']:g}s" if t["jitter"] else "")


def schedule(client: LocalClient, a: Any) -> int:
    """``hull schedule list|run``; ``run`` calls the schedule's own action, guards included."""
    if a.action == "list":
        rows = client.get("/api/system/schedules")
        if a.json:
            say_json(rows)
            return 0
        say(f"{'NAME':<20} {'ENABLED':<8} {'TRIGGER':<20} {'NEXT RUN':<26} LIVE")
        for r in rows:
            live = f"job {r['last_job']}" if r["live"] else "no"
            say(f"{r['name']:<20} {'yes' if r['enabled'] else 'no':<8} {_trigger(r['trigger']):<20} "
                f"{r['next_run'] or '-':<26} {live}")  # fmt: skip
        return 0
    out = client.post(f"/api/system/schedules/{quote(a.name, safe='')}/run")
    job = out["job"]
    if a.json or job is None:
        if a.json:
            say_json(out)
        else:
            say(f"{a.name}: no job queued (the schedule's own guard skipped this run)")
        if job is None or not a.wait:
            return 0
        return 0 if follow(client, job, quiet=True) == "succeeded" else 1
    a.no_wait, a.app = not a.wait, None
    kind = client.get(f"/api/jobs/{job}")["kind"] if a.wait else a.name
    return _show_job(client, {"job_id": job}, kind, a)


def register(sub: argparse._SubParsersAction) -> None:
    """Add the ``hull schedule`` parser and its actions."""
    s = sub.add_parser("schedule", help="scheduled automations: list them, run one now")
    act = s.add_subparsers(dest="action", required=True)
    ls = act.add_parser("list", help="show each schedule's trigger, next run and live job")
    ls.add_argument("--json", action="store_true", help="print the API answer as JSON")
    run = act.add_parser("run", help="run a schedule's action now; the next natural run stays")
    run.add_argument("name", help="the schedule name, as `hull schedule list` shows it")
    run.add_argument("--wait", action="store_true", help="follow the job to its end")
    run.add_argument("--json", action="store_true", help="print the API answer as JSON")


CLIENT_HANDLERS = {"schedule": schedule}
