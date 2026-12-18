"""``hull federation``: this install's role and push side over the local API.

A hub's agents and their push tokens are managed with ``hull observe agent``; this command shows and sets the
role, reports whether a spoke can push (its hub URL and whether its push token is stored, never the value), and
stores or clears that token (``push-token set`` / ``clear``). ``set`` reads the token like ``hull credentials set``:
from stdin off a terminal, or from an echo-off prompt asked twice on one, never from an argument; blanks around a
pasted value are dropped. ``clear`` asks
``[y/N]`` on a terminal and needs ``--yes`` off one.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from stackhull.cli.client import LocalClient
from stackhull.cli.commands import _common
from stackhull.cli.commands.notify import _Usage, prompt_secret, stdin_line
from stackhull.cli.output import ask, say, say_json, warn
from stackhull.core import observe_checks
from stackhull.core.redaction import register_secret_value

FED = "/api/settings/federation"
SITE = "/api/settings/site"
PUSH = "/api/observe/push"
PUSH_TOKEN = "/api/observe/push/token"


def _next_step(push: dict[str, Any]) -> str:
    role = push["role"]
    if role == "hub":
        return "`hull observe agent list` shows the agents that push here"
    if role == "spoke":
        if not push.get("hub_url"):
            return "set this site's hub with `hull federation role spoke --hub-url <url>`"
        if not push.get("token_present") and push.get("receiver_ready", observe_checks.RECEIVER_READY):
            return "store the push token the hub minted for this site with `hull federation push-token set`"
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


def _synced(out: dict[str, Any]) -> str:
    job = out.get("job_id")
    return f"; queued a links sync (job {job}) to apply it" if job is not None else ""


def _token_set(client: LocalClient, a: Any) -> int:
    if a.value is not None:  # caught here, not by argparse, which would repeat it as "unrecognized"
        raise _Usage("a push token is never taken from an argument: pipe it on stdin, or run on a terminal")
    on_tty = _common.interactive() or sys.stdin.isatty()  # a terminal on stdin is never read with echo on
    value = (prompt_secret("push token", twice=True) if on_tty else stdin_line()).strip()  # a paste's stray blanks
    if not value:
        raise _Usage("an empty push token is refused")
    register_secret_value(value)
    out = client.put(PUSH_TOKEN, {"token": value})
    say("push token stored" + _synced(out))
    return 0


def _token_clear(client: LocalClient, a: Any) -> int:
    if not a.yes:
        if not _common.interactive():
            warn("clearing the push token stops this site's pushes: pass --yes to confirm")
            return 2
        if not ask("Remove the stored push token? This site stops pushing to its hub. [y/N] "):
            warn("cancelled")
            return _common.DECLINED
    out = client.delete(PUSH_TOKEN)
    say(("push token removed" + _synced(out)) if out.get("removed") else "no push token was stored")
    return 0


def federation_cmd(client: LocalClient, a: Any) -> int:
    """``hull federation ...``; a refused input is a usage error (exit 2)."""
    if a.action == "status":
        return _status(client, a)
    if a.action == "push-token":
        try:
            return _token_set(client, a) if a.verb == "set" else _token_clear(client, a)
        except _Usage as exc:
            warn(exc)
            return 2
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
    tok = act.add_parser("push-token", help="store or clear the push token the hub minted for this site")
    verb = tok.add_subparsers(dest="verb", required=True)
    st = verb.add_parser("set", help="store the token read from stdin (or asked twice, echo off, on a terminal)")
    st.add_argument("value", nargs="?", help=argparse.SUPPRESS)  # refused, unechoed
    verb.add_parser("clear", help="remove the stored push token; this site stops pushing").add_argument(
        "--yes", action="store_true", help="confirm the clear; required when not on a terminal")  # fmt: skip


CLIENT_HANDLERS = {"federation": federation_cmd}
