"""``hull edge``: the edge (Traefik) state, a repair, the panel's extra proxies and hosts, and remote access.

``repair`` queues an ``edge.apply`` job; ``panel-proxy`` and ``panel-host`` edit ``edge.panel_proxies`` and
``edge.panel_hosts``, and ``remote-access`` edits ``edge.remote_access``, each with a partial
``PUT /api/settings/edge``. ``remote-access status`` reads ``GET /api/edge/remote-access``.
"""

from __future__ import annotations

import argparse
import ipaddress
import time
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


_REMOTE = "/api/edge/remote-access"
_BIND_WAIT = 5.0  # seconds ``enable`` waits for the listener to come up before it reports


def _v4(value: str) -> str:
    try:
        return str(ipaddress.IPv4Address(value.strip()))
    except ValueError:
        raise ValueError(f"{value!r} is not an IPv4 address") from None


def _show_remote(s: dict[str, Any]) -> None:
    if not s["enabled"]:
        say("remote access: off")
    else:
        where = f"{s['bind']}:{s['port']}"
        say(f"remote access: on, {where} " + ("(listening)" if s["bound"] else f"(NOT listening: {s['error']})"))
    say(f"edge addresses allowed: {', '.join(s['allow']) or 'none'}")
    say(f"panel host names: {', '.join(s['hosts']) or 'none'}")
    if not s["enabled"] and s.get("suggested_bind"):
        say(f"this host's primary LAN address: {s['suggested_bind']}")
    if s["route_hints"]:
        say("on the edge site, route each public name here:")
        for line in s["route_hints"]:
            say(f"  {line}")


def _remote_access(client: LocalClient, a: Any) -> int:
    """``hull edge remote-access status|enable|disable``; ``status`` exits 1 when it is on but not listening."""
    if a.op == "status":
        s = client.get(_REMOTE)
        say_json(s) if a.json else _show_remote(s)
        return 1 if s["enabled"] and not s["bound"] else 0
    values = client.get(_SETTINGS)["values"]
    current = dict(values.get("remote_access") or {})
    if a.op == "disable":
        if not current.get("enabled"):
            say("remote access is already off")
            return 0
        client.put(_SETTINGS, {"remote_access": {**current, "enabled": False}})
        say("remote access disabled; its listener closes")
        return 0
    try:
        allow = list(dict.fromkeys(_v4(v) for v in a.allow or ())) or list(current.get("allow") or [])
        bind = _v4(a.bind) if a.bind else None
        hosts = [_hostname(h) for h in a.hosts or ()]
    except ValueError as exc:
        bad = exc.args[0] if exc.args else ""
        warn(bad if " is not " in str(bad) else f"{bad!r} is not a host name (a full name such as hub.example.com)")
        return 2
    if not allow:
        warn("name the edge proxy's address: --from <edge-ip> (the address the edge site connects from)")
        return 2
    if bind is None:
        bind = current.get("bind") or client.get(_REMOTE).get("suggested_bind")
        if not bind:
            warn("could not find a private LAN address on this host (a public one is never picked); "
                 "pass --bind <lan-ip>")
            return 2
        if not current.get("bind"):
            say(f"binding {bind} (this host's primary LAN address; pass --bind to choose another)")
    port = a.port or current.get("port") or 9444
    public = bool(current.get("allow_public")) if a.allow_public is None else a.allow_public
    body: dict[str, Any] = {"remote_access": {"enabled": True, "bind": bind, "port": port, "allow": allow,
                                              "allow_public": public}}  # fmt: skip
    panel_hosts = [str(h) for h in values.get("panel_hosts") or []]
    added = [h for h in dict.fromkeys(hosts) if h not in panel_hosts]
    if added:
        body["panel_hosts"] = [*panel_hosts, *added]
    client.put(_SETTINGS, body)  # an error answer (422 with the reason) exits 2 via api_error
    say(f"remote access enabled on {bind}:{port} for {', '.join(allow)}")
    deadline = time.monotonic() + _BIND_WAIT
    s = client.get(_REMOTE)
    while not s["bound"] and time.monotonic() < deadline:
        time.sleep(0.5)
        s = client.get(_REMOTE)
    _show_remote(s)
    if not s["bound"]:
        warn("the listener is not up yet; `hull doctor` names the reason")
    return 0


def edge(client: LocalClient, a: Any) -> int:
    """``hull edge status|repair|panel-proxy|panel-host|remote-access``; ``status`` exits 1 when a routed edge is down."""
    if a.action in _LISTS:
        return _edit_list(client, a)
    if a.action == "remote-access":
        return _remote_access(client, a)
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
    ra = act.add_parser(
        "remote-access", help="serve the panel on a LAN address to another site's edge (edge.remote_access)",
        description="StackHull listens on a LAN address of this host and serves the panel to the named edge "
                    "proxies only; every other peer is dropped. Their forwarded headers are believed.")  # fmt: skip
    ops = ra.add_subparsers(dest="op", required=True)
    ops.add_parser("status", help="the setting, whether it is listening, and the edge site's route line").add_argument(
        "--json", action="store_true")  # fmt: skip
    en = ops.add_parser("enable", help="turn it on (or change it)")
    en.add_argument("--from", dest="allow", action="append", metavar="EDGE_IP",
                    help="the edge proxy's IPv4 address (repeatable; required the first time)")
    en.add_argument("--bind", metavar="LAN_IP", help="this host's LAN address (default: the default route's source)")
    en.add_argument("--port", type=int, help="the port (default 9444)")
    en.add_argument("--allow-public", action=argparse.BooleanOptionalAction, default=None,
                    help="accept a public --bind or --from address (refused by default; kept until "
                         "--no-allow-public)")
    en.add_argument("--host", dest="hosts", action="append", metavar="FQDN",
                    help="a public host name the edge forwards (added to edge.panel_hosts; repeatable)")
    ops.add_parser("disable", help="turn it off (the setting is kept for the next enable)")
    ra.set_defaults(app=None)


CLIENT_HANDLERS = {"edge": edge}
