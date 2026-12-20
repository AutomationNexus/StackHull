"""``hull edge``: the edge (Traefik) state, a repair, and the panel's extra proxies and hosts, via the local API.

``repair`` queues an ``edge.apply`` job; ``panel-proxy`` and ``panel-host`` edit ``edge.panel_proxies`` and
``edge.panel_hosts`` with a partial ``PUT /api/settings/edge``.
"""

from __future__ import annotations

import argparse
import ipaddress
from typing import Any

from stackhull.cli.client import LocalClient
from stackhull.cli.commands._common import _show_job
from stackhull.cli.output import say, say_json, warn

_ACTIONS = {"install": "install it", "start": "start it", "repair": "repair it"}
_SETTINGS = "/api/settings/edge"
# action -> (settings field, what one entry is called, how an argument is normalised; ValueError = unusable)
_LISTS = {
    "panel-proxy": ("panel_proxies", "panel proxy", lambda v: str(ipaddress.IPv4Address(v.strip()))),
    "panel-host": ("panel_hosts", "panel host", lambda v: _hostname(v)),
}


def _hostname(value: str) -> str:
    """Lower-case a host name and drop one trailing dot; the API does the real validation."""
    name = value.strip().lower().removesuffix(".")
    if not name or "." not in name or any(c in name for c in "/:@ "):
        raise ValueError(value)
    return name


def _edit_list(client: LocalClient, a: Any) -> int:
    """``hull edge panel-proxy|panel-host list|add|rm``: a partial PUT of the one list; add and rm are idempotent."""
    field, noun, normalise = _LISTS[a.action]
    current = [str(v) for v in client.get(_SETTINGS)["values"].get(field) or []]
    if a.op == "list":
        if getattr(a, "json", False):
            say_json({field: current})
        else:
            for entry in current:
                say(entry)
            if not current:
                say(f"no {noun} is configured")
        return 0
    try:
        entry = normalise(a.value)
    except ValueError:
        kind = "an IPv4 address" if a.action == "panel-proxy" else "a fully qualified host name"
        warn(f"{a.value!r} is not {kind}")
        return 2
    if a.op == "add":
        if entry in current:
            say(f"{entry} is already a {noun}")
            return 0
        wanted = [*current, entry]
    else:
        if entry not in current:
            say(f"{entry} is not a {noun}; nothing to remove")
            return 0
        wanted = [v for v in current if v != entry]
    client.put(_SETTINGS, {field: wanted})  # an error answer (422 with the reason) exits 2 via api_error
    say(f"{noun} {entry} {'added' if a.op == 'add' else 'removed'}")
    return 0


def edge(client: LocalClient, a: Any) -> int:
    """``hull edge status|repair|panel-proxy|panel-host``; ``status`` exits 1 when a routed edge is not running."""
    if a.action in _LISTS:
        return _edit_list(client, a)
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
    for action, (field, noun, _norm) in _LISTS.items():
        what = ("the address a reverse proxy on another machine reaches the panel from (IPv4); its forwarded "
                "headers are believed" if action == "panel-proxy" else
                "an extra fully qualified host name the panel answers on, forwarded by a reverse proxy")
        lp = act.add_parser(action, help=f"list, add or remove a {noun} (edge.{field})", description=what)
        ops = lp.add_subparsers(dest="op", required=True)
        ops.add_parser("list", help=f"show the configured {noun} entries").add_argument("--json", action="store_true")
        for op, verb in (("add", "add"), ("rm", "remove")):
            state = "already" if op == "add" else "not"
            o = ops.add_parser(op, help=f"{verb} one {noun} (nothing happens when it is {state} listed)")
            o.add_argument("value", metavar="ADDRESS" if action == "panel-proxy" else "HOST")
        lp.set_defaults(app=None)


CLIENT_HANDLERS = {"edge": edge}
