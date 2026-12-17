"""``hull federation``: this install's role and push side over the local API.

A hub's agents and their push tokens are managed with ``hull observe agent``; this command only shows and sets the
role and reports whether a spoke can push (its hub URL and whether its push token is stored, never the value).
"""

from __future__ import annotations

import argparse
from typing import Any

from stackhull.cli.client import LocalClient
from stackhull.cli.output import say, say_json, warn
from stackhull.core import observe_checks

FED = "/api/settings/federation"
SITE = "/api/settings/site"
PUSH = "/api/observe/push"


def _next_step(push: dict[str, Any]) -> str:
    role = push["role"]
    if role == "hub":
        return "`hull observe agent list` shows the agents that push here"
    if role == "spoke":
        if not push.get("hub_url"):
            return "set this site's hub with `hull federation role spoke --hub-url <url>`"
        if not push.get("token_present") and push.get("receiver_ready", observe_checks.RECEIVER_READY):
            return "store the push token the hub minted for this site (secret observe-push-token)"
        return "nothing to do"
    return "set a role with `hull federation role hub` (or spoke)"


def _status(client: LocalClient, a: Any) -> int:
    site = client.get(SITE)["values"]
    push = client.get(PUSH)
    if a.json:
        say_json({"role": push["role"], "site": site, "hub_url": push.get("hub_url"),
                  "push_logs": push.get("push_logs"), "push_token_present": push.get("token_present")})  # fmt: skip
        return 0
    say(f"role: {push['role']}")
    if site.get("id"):
        name = f" ({site['name']})" if site.get("name") else ""
        say(f"site: {site['id']}{name}")
    else:
        say("site: none")
    if push["role"] == "spoke":
        say(f"hub url: {push.get('hub_url') or 'unset'}")
        say(f"push logs: {'yes' if push.get('push_logs') else 'no'}")
        say(f"push token is {'present' if push.get('token_present') else 'unset'}")  # no "token:" key: say() masks it
    say(f"next: {_next_step(push)}")
    return 0


def _role(client: LocalClient, a: Any) -> int:
    if a.hub_url is not None and a.role != "spoke":
        warn("--hub-url is for a spoke only")
        return 2
    fed = client.get(FED)["values"]
    patch: dict[str, Any] = {}
    if fed["role"] != a.role:
        patch["role"] = a.role
    if a.hub_url is not None and a.hub_url != fed.get("hub_url"):
        patch["hub_url"] = a.hub_url
    if not patch:
        say(f"federation role is already {a.role}")
        return 0
    out = client.put(FED, patch)["values"]
    say(f"federation role set to {out['role']}" + (f", hub {out['hub_url']}" if out.get("hub_url") else ""))
    ready = observe_checks.RECEIVER_READY
    if a.role == "spoke":
        say("next: on the hub, `hull observe agent add <id> --kind site`, then mint its push token" if ready else
            "next: on the hub, `hull observe agent add <id> --kind site`; pushing comes in a later build")
    elif a.role == "hub":
        say("next: add an agent with `hull observe agent add <id>`, then mint its token" if ready else
            "next: add an agent with `hull observe agent add <id>`; tokens and pushes come in a later build")
    return 0


def federation_cmd(client: LocalClient, a: Any) -> int:
    """``hull federation ...``."""
    if a.action == "status":
        return _status(client, a)
    return _role(client, a)


def register(sub: argparse._SubParsersAction) -> None:
    """Add ``hull federation`` and its verbs."""
    s = sub.add_parser("federation", help="multi-site federation: this install's role and push state")
    act = s.add_subparsers(dest="action", required=True)
    act.add_parser("status", help="this install's role, site identity, hub URL and push state").add_argument(
        "--json", action="store_true")  # fmt: skip
    role = act.add_parser("role", help="set the federation role of this install")
    role.add_argument("role", choices=["off", "hub", "spoke"],
                      help="off: standalone; spoke: pushes to its hub; hub: receives pushes from agents")  # fmt: skip
    role.add_argument("--hub-url", metavar="URL", help="a spoke's hub base URL (https, no path)")


CLIENT_HANDLERS = {"federation": federation_cmd}
