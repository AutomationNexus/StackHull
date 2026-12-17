"""``hull federation``: role, site identity, tokens and the hub's site list over the local API.

A token is a secret: a minted token is printed once and never stored by the CLI, and a site token
is read from stdin (``--stdin``/``--token-stdin``) or asked on a terminal with echo off, never from
an argument. Nothing here prints a stored token value.
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from typing import Any
from urllib.parse import quote

from pydantic import ValidationError

from stackhull.cli.client import ApiFailure, CallTimeout, LocalClient
from stackhull.cli.commands import _common
from stackhull.cli.output import say, warn
from stackhull.core.redaction import register_secret_value
from stackhull.observe.legacy import FederationSite

FED = "/api/settings/federation"
SITE = "/api/settings/site"
TOKEN = "/api/federation/token"
FLEET = "/api/federation/fleet"
LOGS_RUN = "/api/federation/logs/run"
FLEET_TIMEOUT = 60.0  # the server waits a few seconds per unreachable site across its worker batch


class _Usage(Exception):
    """A refused argument (exit 2); the message never holds a value."""


def _print_json(obj: Any) -> None:
    """Print an API body unchanged (it carries facts, never a stored token value)."""
    sys.stdout.write(json.dumps(obj, indent=2) + "\n")
    sys.stdout.flush()


def _values(client: LocalClient, path: str) -> dict[str, Any]:
    """Return the stored values of one settings group."""
    return client.get(path)["values"]


def _check_token(value: str) -> str:
    """Refuse a token the hub's store would reject, before any write; never echoes the value."""
    if not value or len(value) > 512:
        raise _Usage("invalid token: must be 1-512 characters")
    if any(not 33 <= ord(ch) <= 126 for ch in value):
        raise _Usage("invalid token: must be printable ASCII without spaces")
    return value


def _stdin_token() -> str:
    """Read one token from stdin: a terminal gets echo off, a pipe reads one line."""
    if sys.stdin.isatty():
        value = getpass.getpass("site token: ").strip()
    else:
        line = sys.stdin.readline()
        value = line[:-2] if line.endswith("\r\n") else line[:-1] if line.endswith("\n") else line
        value = value.strip()
    if not value:
        raise _Usage("an empty token on stdin is refused")
    _check_token(value)
    register_secret_value(value)
    return value


def _read_token(piped: bool) -> str:
    """Read a site token from stdin when ``piped``, else ask on a terminal with echo off."""
    if piped:
        return _stdin_token()
    if not _common.interactive():
        raise _Usage("the token needs --stdin off a terminal: pipe it in so it is never an argument")
    value = getpass.getpass("site token: ").strip()
    if not value:
        raise _Usage("an empty token is refused")
    _check_token(value)
    register_secret_value(value)
    return value


def _validation_message(exc: ValidationError) -> str:
    """Return the first validation problem, without the rejected input (never echoed)."""
    errors = exc.errors()
    if not errors:
        return "invalid value"
    err = errors[0]
    loc = ".".join(str(p) for p in err.get("loc", ()))
    msg = str(err.get("msg", "invalid value")).removeprefix("Value error, ")
    return f"{loc}: {msg}" if loc else msg


def _fleet(client: LocalClient) -> dict[str, dict[str, Any]] | None:
    """Return the hub's fleet rows by site id, or None when the fleet view could not be read."""
    try:
        rows = client.get(FLEET, timeout=FLEET_TIMEOUT)
    except (ApiFailure, CallTimeout):
        return None
    return {row["site"]: row for row in rows}


def _require_hub(client: LocalClient, fed: dict[str, Any] | None = None) -> dict[str, Any]:
    """Refuse a hub-only action on a site that is not a hub."""
    fed = fed if fed is not None else _values(client, FED)
    if fed["role"] != "hub":
        raise _Usage(f"this install is not a hub (role: {fed['role']}); set `hull federation role hub` first")
    return fed


def _site_id(text: str) -> str:
    """Return the canonical site id the settings model would store."""
    return text.strip().lower()


def _site_from_input(site_id: str, name: str, target: str) -> dict[str, Any]:
    """Validate and normalise one site with the settings model; refuse with a usage error."""
    try:
        return FederationSite(id=site_id, name=name, target=target).model_dump()
    except ValidationError as exc:
        raise _Usage(f"invalid site: {_validation_message(exc)}") from None


def _next_step(role: str, token: dict[str, Any], sites: list[dict[str, Any]],
               fleet: dict[str, dict[str, Any]] | None) -> str:  # fmt: skip
    """Return the one next command that moves onboarding forward."""
    if role == "off":
        return "choose a role: `hull federation role hub` here, or `hull federation role spoke` on a site"
    if role == "spoke":
        if not token.get("present"):
            return "mint this site's token with `hull federation token mint`, then store it on the hub"
        return "on the hub: `hull federation site add <id> <name> <url> --token-stdin`"
    if not sites:
        return "add a site with `hull federation site add <id> <name> <url> --token-stdin`"
    missing = [s["id"] for s in sites if s.get("enabled", True) and (fleet or {}).get(s["id"], {}).get(
        "status") == "no-token"]  # fmt: skip
    if missing:
        return f"store the missing token(s) with `hull federation site token <id> --stdin`: {', '.join(missing)}"
    return "`hull federation site list` shows the fleet; `hull federation logs run` pulls site logs now"


def _status(client: LocalClient, a: Any) -> int:
    fed = _values(client, FED)
    site = _values(client, SITE)
    token = client.get(TOKEN)
    role, sites = fed["role"], fed.get("sites") or []
    fleet = _fleet(client) if role == "hub" and sites else None
    if a.json:
        _print_json({"role": role, "site": site, "token": token, "sites": sites,
                     "fleet": list(fleet.values()) if fleet is not None else None})  # fmt: skip
        return 0
    say(f"role: {role}")
    if site.get("id"):
        name = f" ({site['name']})" if site.get("name") else ""
        say(f"site: {site['id']}{name}")
    else:
        say("site: none")
    written = f" (written {token['rotated_hint']})" if token.get("rotated_hint") else ""
    say(f"token is {'present' + written if token.get('present') else 'unset'}")  # no "token:" key: say() masks it
    if role == "hub":
        say(f"sites: {len(sites)}")
        for site_row in sites:
            state = ((fleet or {}).get(site_row["id"]) or {}).get("status")
            line = f"  {site_row['id']}  {site_row['name']}  {site_row['target']}"
            say(f"{line}  {state}" if state else line)
    say(f"next: {_next_step(role, token, sites, fleet)}")
    return 0


def _role(client: LocalClient, a: Any) -> int:
    fed = _values(client, FED)
    if fed["role"] == a.role:
        say(f"federation role is already {a.role}")
        return 0
    if a.role != "hub" and fed.get("sites"):
        ids = ", ".join(s["id"] for s in fed["sites"])
        raise _Usage(f"the hub still lists site(s) {ids}; remove them first with `hull federation site rm <id>`")
    out = client.put(FED, {"role": a.role})
    say(f"federation role set to {out['values']['role']}")
    if a.role == "spoke":
        say("next: mint this site's token with `hull federation token mint`")
    elif a.role == "hub":
        say("next: add a site with `hull federation site add <id> <name> <url> --token-stdin`")
    return 0


def _mint(client: LocalClient, a: Any) -> int:
    fed = _values(client, FED)
    if fed["role"] == "off":
        raise _Usage("federation is off; set a role first with `hull federation role spoke` (or hub)")
    token = client.post(TOKEN)["token"]
    register_secret_value(token)  # keep it out of anything printed afterwards
    if a.json:
        sys.stdout.write(json.dumps({"token": token}) + "\n")  # raw: say_json would redact it
        sys.stdout.flush()
        return 0
    say("federation token for this site (shown once; store it on the hub now):")
    print(token, flush=True)  # say() would redact it
    say("on the hub: `hull federation site token <site id> --stdin` (or `site add ... --token-stdin`)")
    return 0


def _site_list(client: LocalClient, a: Any) -> int:
    fed = _values(client, FED)
    sites = fed.get("sites") or []
    fleet = _fleet(client) if fed["role"] == "hub" and sites else None
    if a.json:
        rows = []
        for site in sites:
            row = (fleet or {}).get(site["id"]) or {}
            extra = {k: row[k] for k in ("status", "token_present", "version", "checked_at", "error") if k in row}
            rows.append({**site, **extra})
        _print_json(rows)
        return 0
    if fed["role"] != "hub":
        say(f"this install is not a hub (role: {fed['role']}); a hub lists its sites")
        return 0
    if not sites:
        say("no sites yet; add one with `hull federation site add <id> <name> <url> --token-stdin`")
        return 0
    for site in sites:
        flags = "enabled" if site.get("enabled", True) else "disabled"
        state = ((fleet or {}).get(site["id"]) or {}).get("status")
        line = f"{site['id']}  {site['name']}  {site['target']}  {flags}"
        say(f"{line}  {state}" if state else line)
    return 0


def _site_add(client: LocalClient, a: Any) -> int:
    fed = _require_hub(client)
    sites = [dict(s) for s in fed.get("sites") or []]
    site = _site_from_input(a.id, a.name, a.target)
    if any(s["id"] == site["id"] for s in sites):
        raise _Usage(f"site {site['id']!r} is already listed; change it with `hull federation site set {site['id']}`")
    token = _stdin_token() if a.token_stdin else None  # read before the write: a bad pipe changes nothing
    sites.append(site)
    client.put(FED, {"sites": sites})
    say(f"added site {site['id']} ({site['name']}) -> {site['target']}")
    if token is not None:
        client.put(f"/api/federation/sites/{quote(site['id'], safe='')}/token", {"token": token})
        say(f"stored the token for site {site['id']}")
    return 0


def _site_set(client: LocalClient, a: Any) -> int:
    fed = _require_hub(client)
    sites = [dict(s) for s in fed.get("sites") or []]
    site_id = _site_id(a.id)
    idx = next((i for i, s in enumerate(sites) if s["id"] == site_id), None)
    if idx is None:
        raise _Usage(f"unknown site {a.id!r}")
    patch = {k: v for k, v in (("name", a.name), ("target", a.target), ("enabled", a.enabled)) if v is not None}
    if not patch:
        raise _Usage("nothing to change: give --name, --target, --enable or --disable")
    old = dict(sites[idx])
    try:
        new = FederationSite(**{**old, **patch}).model_dump()
    except ValidationError as exc:
        raise _Usage(f"invalid site: {_validation_message(exc)}") from None
    if new == old:
        say(f"site {new['id']} is unchanged")
        return 0
    sites[idx] = new
    client.put(FED, {"sites": sites})
    say(f"updated site {new['id']} ({new['name']}) -> {new['target']}")
    if new["target"] != old["target"]:
        say(f"the target changed, so the stored token for {new['id']} was removed; store it again with "
            f"`hull federation site token {new['id']} --stdin`")  # fmt: skip
    return 0


def _site_token(client: LocalClient, a: Any) -> int:
    fed = _require_hub(client)
    site_id = _site_id(a.id)
    if not any(s["id"] == site_id for s in fed.get("sites") or []):
        raise _Usage(f"unknown site {a.id!r}; add it first with `hull federation site add`")
    token = _read_token(a.stdin)
    client.put(f"/api/federation/sites/{quote(site_id, safe='')}/token", {"token": token})
    say(f"stored the token for site {site_id} (the value is never shown again)")
    return 0


def _site_rm(client: LocalClient, a: Any) -> int:
    fed = _require_hub(client)
    site_id = _site_id(a.id)
    sites = [dict(s) for s in fed.get("sites") or []]
    rest = [s for s in sites if s["id"] != site_id]
    if len(rest) == len(sites):
        raise _Usage(f"unknown site {a.id!r}")
    client.put(FED, {"sites": rest})
    say(f"removed site {site_id}; its stored token, if any, was removed too")
    return 0


def _logs_run(client: LocalClient, a: Any) -> int:
    out = client.post(LOGS_RUN)
    if out.get("queued"):
        say(f"queued site log pull (job {out.get('job_id')})")
    else:
        say("a site log pull is already queued or running")
    return 0


SITE_VERBS = {"list": _site_list, "add": _site_add, "set": _site_set, "token": _site_token, "rm": _site_rm}


def federation_cmd(client: LocalClient, a: Any) -> int:
    """``hull federation ...``; a refused argument is a usage error (exit 2)."""
    try:
        if a.action == "status":
            return _status(client, a)
        if a.action == "role":
            return _role(client, a)
        if a.action == "token":
            return _mint(client, a)
        if a.action == "site":
            return SITE_VERBS[a.site_action](client, a)
        return _logs_run(client, a)
    except _Usage as exc:
        warn(exc)
        return 2


def register(sub: argparse._SubParsersAction) -> None:
    """Add ``hull federation`` and its verbs."""
    s = sub.add_parser("federation", help="multi-site federation: role, site identity, tokens and sites")
    act = s.add_subparsers(dest="action", required=True)
    act.add_parser("status", help="this install's role, site identity, token state and fleet").add_argument(
        "--json", action="store_true")  # fmt: skip
    role = act.add_parser("role", help="set the federation role of this install")
    role.add_argument("role", choices=["off", "hub", "spoke"],
                      help="off: standalone; spoke: serves this site; hub: reads the listed sites")  # fmt: skip
    tok = act.add_parser("token", help="this site's federation token")
    ta = tok.add_subparsers(dest="token_action", required=True)
    ta.add_parser("mint", help="mint (or re-mint) this site's token and print it once").add_argument(
        "--json", action="store_true")  # fmt: skip
    site = act.add_parser("site", help="the hub's site list and each site's token")
    sa = site.add_subparsers(dest="site_action", required=True)
    sa.add_parser("list", help="list the hub's sites and their fleet state").add_argument("--json", action="store_true")
    add = sa.add_parser("add", help="add a site to this hub")
    add.add_argument("id", help="the spoke's site id (1-32 lowercase letters, digits or hyphens)")
    add.add_argument("name", help="the name shown in the fleet view")
    add.add_argument("target", metavar="URL", help="the spoke's base http(s) URL (no path)")
    add.add_argument("--token-stdin", action="store_true", help="also read the site's token from one stdin line")
    st = sa.add_parser("set", help="change a site's name, target or enabled state")
    st.add_argument("id")
    st.add_argument("--name")
    st.add_argument("--target", metavar="URL")
    on_off = st.add_mutually_exclusive_group()
    on_off.add_argument("--enable", dest="enabled", action="store_const", const=True, help="poll the site again")
    on_off.add_argument("--disable", dest="enabled", action="store_const", const=False, help="stop polling it")
    stok = sa.add_parser("token", help="store or rotate a site's token on this hub")
    stok.add_argument("id")
    stok.add_argument("--stdin", action="store_true", help="read the token from one stdin line")
    rm = sa.add_parser("rm", help="remove a site from this hub and forget its token")
    rm.add_argument("id")
    logs = act.add_parser("logs", help="site log collection on the hub")
    la = logs.add_subparsers(dest="logs_action", required=True)
    la.add_parser("run", help="queue one pull of every enabled site's logs now")


CLIENT_HANDLERS = {"federation": federation_cmd}
