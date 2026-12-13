"""``hull net``: the net.segment migration and the timed network grants (through the local API; root-only, local token)."""

from __future__ import annotations

import argparse
from typing import Any

from stackhull.cli.client import LocalClient
from stackhull.cli.commands._common import _show_job
from stackhull.cli.commands.network import add_grant_actions, grant, grants, revoke
from stackhull.cli.output import say


def net(client: LocalClient, a: Any) -> int:
    """``hull net segment|grant|grants|revoke``: the migration, or a timed grant (names apps, never addresses)."""
    if a.action == "grant":
        return grant(client, a)
    if a.action == "grants":
        return grants(client, a)
    if a.action == "revoke":
        return revoke(client, a)
    a.app = None
    say("this is an operator window: the migration holds the network lock and every app lock,")
    say("so other app jobs queue until it ends (about one pass over every installed app)")
    job = client.post("/api/network/segment", {"retry": bool(a.retry)})
    rc = _show_job(client, job, "net.segment", a)
    if a.no_wait:
        return rc
    for row in client.get("/api/network/segment")["apps"]:
        say(f"{row['app_id']:<20} {row['status']}")
    return rc


def register(sub: argparse._SubParsersAction) -> None:
    """Add the ``hull net`` parser."""
    s = sub.add_parser("net", help="Stack networks: move every app onto its own stack network")
    act = s.add_subparsers(dest="action", required=True)
    seg = act.add_parser("segment", help="run (or resume) the migration to per-stack Docker networks")
    seg.add_argument("--retry", action="store_true", help="retry apps a previous run rolled back or failed")
    seg.add_argument("--no-wait", action="store_true", help="print the job id and return")
    add_grant_actions(act)


CLIENT_HANDLERS = {"net": net}
