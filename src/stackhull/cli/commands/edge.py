"""``hull edge``: where the edge (Traefik) stands, and a repair (an ``edge.apply`` job), through the local API."""

from __future__ import annotations

import argparse
from typing import Any

from stackhull.cli.client import LocalClient
from stackhull.cli.commands._common import _show_job
from stackhull.cli.output import say, say_json, warn

_ACTIONS = {"install": "install it", "start": "start it", "repair": "repair it"}


def edge(client: LocalClient, a: Any) -> int:
    """``hull edge status|repair``; ``status`` exits 1 when something is routed and the edge is not running."""
    if a.action == "repair":
        return _show_job(client, client.post("/api/edge/repair"), "edge.apply", a)
    s = client.get("/api/edge/status")
    if a.json:
        say_json(s)
    else:
        say(f"edge: {s['state']}" + (f" ({s['reason']})" if s["reason"] and s["state"] != "running" else ""))
        say(f"domain: {s['domain'] or 'not set'}; ports {s['http_port']}/{s['https_port']}")
        apps = ", ".join(s["routed_apps"]) or "none"
        say(f"routed: apps {apps}; external routes {s['external_routes']}")
        if s["required"] and s["state"] != "running":
            warn(f"the routed apps are not served; `hull edge repair` will {_ACTIONS.get(s['action'], 'apply it')}")
    return 1 if s["required"] and s["state"] != "running" else 0


def register(sub: argparse._SubParsersAction) -> None:
    """Add the ``hull edge`` parser and its actions."""
    s = sub.add_parser("edge", help="the edge (Traefik): its state, and a repair")
    act = s.add_subparsers(dest="action", required=True)
    act.add_parser("status", help="where the edge stands and what is routed through it").add_argument(
        "--json", action="store_true")  # fmt: skip
    rep = act.add_parser("repair", help="render the edge files again, then install, start or redeploy Traefik")
    rep.add_argument("--no-wait", action="store_true", help="print the job id and return")
    rep.set_defaults(app=None)


CLIENT_HANDLERS = {"edge": edge}
