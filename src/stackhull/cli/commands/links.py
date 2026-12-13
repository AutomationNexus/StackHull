"""``hull links``: list and sync how the installed apps are wired together."""

from __future__ import annotations

import argparse
from typing import Any

from stackhull.cli.client import LocalClient
from stackhull.cli.output import say, say_json, warn
from stackhull.cli.commands._common import follow
from stackhull.links.reconcile import needs_attention


def _link_doc(row: dict[str, Any]) -> dict[str, Any]:
    """One link in the ``--json`` contract; only ``auto`` links report writes."""
    return {"id": row["id"], "consumer": row["consumer"], "provider": row["provider"],
            "capability": row["capability"], "mode": row["mode"], "status": row["status"],
            "writes": row["last_writes"] if row["mode"] == "auto" else 0, "error": row["last_error"],
            "hint": row["hint"]}  # fmt: skip


def links(client: LocalClient, a: Any) -> int:
    """``hull links list|sync [<app>] [--strict] [--json]``; ``sync`` fails only on a real problem."""
    job: int | None = None
    if a.action == "sync":
        body = {**({"app": a.app} if a.app else {}), **({"force_secrets": True} if a.force_secrets else {})}
        job = client.post("/api/links/sync-all", body)["job_id"]
        if follow(client, job, quiet=True) != "succeeded":
            warn(f"job {job} did not succeed: {client.get(f'/api/jobs/{job}')['error']}")
            return 2
    rows = [_link_doc(r) for r in client.get("/api/apps/" + a.app + "/links" if a.app else "/api/links")]
    total = sum(r["writes"] for r in rows)
    if a.json:
        say_json({"job": job, "links": rows, "writes_total": total} if a.action == "sync" else rows)
    for r in rows if not a.json else []:
        line = f"{r['consumer']} ← {r['provider']} ({r['capability']}): {r['status']}"
        if a.action == "sync":
            line += f", writes {r['writes']}" if r["mode"] == "auto" else f", skipped ({r['mode']})"
        elif r["mode"] != "auto":
            line += f" [{r['mode']}]"
        say(line)
        if r["error"]:
            say(f"  error: {r['error']}")
        if r["hint"]:
            say(f"  {r['hint']}")
    if not rows and not a.json:
        say("no links")
    if a.action == "list":
        return 0
    auto = [r for r in rows if r["mode"] == "auto"]
    if a.strict:  # every auto link must be ok: the older, stricter meaning
        return 0 if all(r["status"] == "ok" for r in auto) else 1
    return 1 if any(needs_attention(r["status"], r["error"]) for r in auto) else 0


def register(sub: argparse._SubParsersAction) -> None:
    """Add the ``hull links`` parser and its actions."""
    s = sub.add_parser("links", help="how the installed apps are wired together")
    act = s.add_subparsers(dest="action", required=True)
    lst = act.add_parser("list", help="the links, with their mode and status")
    lst.add_argument("app", nargs="?", help="only the links of this app")
    sy = act.add_parser("sync", help="reconcile the links now and report the writes")
    sy.add_argument("app", nargs="?", help="only the links of this app")
    sy.add_argument("--force-secrets", action="store_true", help="rewrite masked secrets too")
    sy.add_argument("--strict", action="store_true", help="fail unless every auto link is ok")
    for sp in (lst, sy):
        sp.add_argument("--json", action="store_true")


CLIENT_HANDLERS = {"links": links}
