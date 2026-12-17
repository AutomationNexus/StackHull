"""``hull observe``: the hosts outside StackHull the Observe stack's Prometheus scrapes, over the local API.

A target's credential (a basic-auth password, a bearer value or a PVE API token value) is a secret:
it is read from stdin (``--secret-stdin``) or asked on a terminal with echo off, never taken from an
argument, and nothing here prints a stored value.
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from typing import Any
from urllib.parse import quote

from pydantic import ValidationError

from stackhull.cli.client import LocalClient
from stackhull.cli.output import say, warn
from stackhull.core.redaction import register_secret_value
from stackhull.observe.legacy import OBSERVE_CLEAR_CREDENTIAL, ObserveTarget
from stackhull.links import observe as obs

SETTINGS = "/api/settings/observe"
TARGETS = "/api/observe/targets"
SYNC = "/api/observe/sync"
TEST_TIMEOUT = 60.0  # the daemon probes once with a short timeout; this only covers a slow daemon


class _Usage(Exception):
    """A refused argument (exit 2); the message never holds a value."""


def _target_path(target_id: str, leaf: str) -> str:
    return f"{TARGETS}/{quote(target_id, safe='')}/{leaf}"


def _validation_message(exc: ValidationError) -> str:
    """Return the first validation problem, without the rejected input (never echoed)."""
    errors = exc.errors()
    if not errors:
        return "invalid value"
    err = errors[0]
    loc = ".".join(str(p) for p in err.get("loc", ()))
    msg = str(err.get("msg", "invalid value")).removeprefix("Value error, ")
    return f"{loc}: {msg}" if loc else msg


def _check_secret(value: str) -> str:
    """Refuse a credential the daemon would reject, before any write; never echoes the value."""
    if not value:
        raise _Usage("an empty credential is refused")
    try:
        obs.credential(value)
    except ValueError:
        raise _Usage("invalid credential: must be 1-512 printable ASCII characters without spaces") from None
    register_secret_value(value)  # keep it out of anything printed or logged afterwards
    return value


def _read_secret() -> str:
    """Read one credential: a terminal gets echo off, a pipe reads one line."""
    if sys.stdin.isatty():
        return _check_secret(getpass.getpass("target credential: ").strip())
    line = sys.stdin.readline()
    value = line[:-2] if line.endswith("\r\n") else line[:-1] if line.endswith("\n") else line
    return _check_secret(value.strip())


def _target_from_args(a: Any, enabled: bool) -> dict[str, Any]:
    """Build and validate one target from the arguments with the settings model; refuse with a usage error."""
    fields: dict[str, Any] = {"id": a.id, "kind": a.kind, "address": a.address, "enabled": enabled,
                              "alerts": not a.no_alerts}  # fmt: skip
    optional = {"name": a.name, "host": a.host, "role": a.role, "site": a.site, "interval_s": a.interval,
                "scheme": a.scheme, "metrics_path": a.path, "auth": a.auth, "auth_user": a.auth_user,
                "pve_user": a.pve_user, "pve_key_name": a.pve_key_name}  # fmt: skip
    fields.update({k: v for k, v in optional.items() if v is not None})
    if a.no_tls_verify:
        fields["tls_verify"] = False
    if a.no_verify_ssl:
        fields["verify_ssl"] = False
    try:
        return ObserveTarget(**fields).model_dump()
    except ValidationError as exc:
        raise _Usage(f"invalid target: {_validation_message(exc)}") from None


def _add(client: LocalClient, a: Any) -> int:
    targets = [dict(t) for t in client.get(SETTINGS)["values"].get("targets") or []]
    probe = _target_from_args(a, True)
    idx = next((i for i, t in enumerate(targets) if t["id"] == probe["id"]), None)
    target = probe if idx is None else _target_from_args(a, bool(targets[idx].get("enabled", True)))
    needs_secret = target["kind"] == "pve" or target["auth"] != "none"
    if a.secret_stdin and not needs_secret:
        raise _Usage("this target takes no credential (auth is none); drop --secret-stdin")
    secret = _read_secret() if a.secret_stdin else None  # read before the write: a bad pipe changes nothing
    if idx is None:
        targets.append(target)
    else:
        targets[idx] = target
    client.put(SETTINGS, {"targets": targets})
    verb = "added" if idx is None else "updated"
    say(f"{verb} observe target {target['id']} ({target['kind']}) -> {target['address']}")
    if ObserveTarget(**target).credential_over_http:
        warn(f"warning: target {target['id']} {OBSERVE_CLEAR_CREDENTIAL}")
    if secret is not None:
        client.put(_target_path(target["id"], "secret"), {"value": secret})
        say(f"stored the credential for target {target['id']} (the value is never shown again)")
    elif needs_secret and not _secret_present(client, target["id"]):
        say(f"target {target['id']} is scraped only once its credential is stored: rerun with --secret-stdin")
    return 0


def _secret_present(client: Any, target_id: str) -> bool:
    """Say whether the target's credential is stored, read after the write (a changed host or login drops it).

    A failed lookup answers ``False``, so the hint how to store one is shown rather than hidden.
    """
    try:
        rows = client.get(TARGETS)
    except Exception:  # the hint is advice only; the target is already saved
        return False
    return isinstance(rows, list) and any(
        isinstance(r, dict) and r.get("id") == target_id and r.get("secret_present") for r in rows
    )


def _list(client: LocalClient, a: Any) -> int:
    rows = client.get(TARGETS)
    if a.json:
        sys.stdout.write(json.dumps(rows, indent=2) + "\n")
        sys.stdout.flush()
        return 0
    if not rows:
        say("no observe targets yet; add one with `hull observe target add <id> --kind node --address <host>`")
        return 0
    for row in rows:
        state = "enabled" if row.get("enabled", True) else "disabled"
        cred = ("credential stored" if row["secret_present"] else "credential missing") if row.get(
            "needs_secret") else "no credential"  # fmt: skip
        over_http = "  warning: credential over plain HTTP" if row.get("credential_over_http") else ""
        say(f"{row['id']}  {row['kind']}  {row['address']}  {state}  {cred}{over_http}")  # no "secret:": say() masks it
    return 0


def _remove(client: LocalClient, a: Any) -> int:
    target_id = a.id.strip().lower()
    targets = [dict(t) for t in client.get(SETTINGS)["values"].get("targets") or []]
    rest = [t for t in targets if t["id"] != target_id]
    if len(rest) == len(targets):
        raise _Usage(f"unknown observe target {a.id!r}")
    client.put(SETTINGS, {"targets": rest})  # the settings write forgets the target's credential too
    say(f"removed observe target {target_id}; its stored credential, if any, was removed too")
    return 0


def _test(client: LocalClient, a: Any) -> int:
    target_id = a.id.strip().lower()
    out = client.post(_target_path(target_id, "test"), timeout=TEST_TIMEOUT)
    status = f" (HTTP {out['status']})" if out.get("status") is not None and str(out["status"]) not in out[
        "detail"] else ""  # fmt: skip
    say(f"{target_id}: {'ok' if out['ok'] else 'failed'}: {out['detail']}{status}")
    return 0 if out["ok"] else 1


def _sync(client: LocalClient, a: Any) -> int:
    out = client.post(SYNC)
    if out.get("queued"):
        say(f"queued observe sync (job {out.get('job_id')})")
    else:
        say("an observe sync is already queued or running")
    return 0


TARGET_VERBS = {"add": _add, "list": _list, "remove": _remove, "test": _test}


def observe_cmd(client: LocalClient, a: Any) -> int:
    """``hull observe ...``; a refused argument is a usage error (exit 2)."""
    try:
        if a.action == "sync":
            return _sync(client, a)
        return TARGET_VERBS[a.target_action](client, a)
    except _Usage as exc:
        warn(exc)
        return 2


def register(sub: argparse._SubParsersAction) -> None:
    """Add ``hull observe`` and its verbs."""
    s = sub.add_parser("observe", help="hosts outside StackHull that the Observe stack scrapes")
    act = s.add_subparsers(dest="action", required=True)
    tgt = act.add_parser("target", help="the observe targets and their credentials")
    ta = tgt.add_subparsers(dest="target_action", required=True)
    add = ta.add_parser("add", help="add a target, or replace the one with this id")
    add.add_argument("id", help="the target id (1-32 lowercase letters, digits or interior hyphens)")
    add.add_argument("--kind", required=True, choices=["node", "pve"],
                     help="node: a node_exporter; pve: a Proxmox VE API read through the pve-exporter app")  # fmt: skip
    add.add_argument("--address", required=True, metavar="HOST[:PORT]",
                     help="a DNS name, IPv4 address or [IPv6 address]; default port 9100 (node) or 8006 (pve)")  # fmt: skip
    add.add_argument("--name", help="the name an operator reads")
    add.add_argument("--host", help="the host label (default: the id)")
    add.add_argument("--role", help="an optional role label, such as hypervisor")
    add.add_argument("--site", help="an optional site label")
    add.add_argument("--interval", type=int, metavar="S", help="the scrape interval in seconds (15-3600)")
    add.add_argument("--no-alerts", action="store_true", help="keep this target out of the observe alert rules")
    node = add.add_argument_group("node targets")
    node.add_argument("--scheme", choices=["http", "https"], help="the scrape scheme (default http)")
    node.add_argument("--no-tls-verify", action="store_true", help="skip the TLS certificate check (https)")
    node.add_argument("--path", metavar="PATH", help="the metrics path (default /metrics)")
    node.add_argument("--auth", choices=["none", "basic", "bearer"], help="how the scrape authenticates (default none)")
    node.add_argument("--auth-user", metavar="U", help="the basic-auth user; the password is the credential")
    pve = add.add_argument_group("pve targets")
    pve.add_argument("--pve-user", metavar="U", help="the API token's user, such as monitor@pve")
    pve.add_argument("--pve-key-name", metavar="N", help="the API token id; its value is the credential")
    pve.add_argument("--no-verify-ssl", action="store_true", help="skip the PVE API's TLS certificate check")
    add.add_argument("--secret-stdin", action="store_true",
                     help="read the credential from one stdin line (asked with echo off on a terminal)")  # fmt: skip
    ta.add_parser("list", help="list the targets and whether each credential is stored").add_argument(
        "--json", action="store_true")  # fmt: skip
    rm = ta.add_parser("remove", help="remove a target and forget its credential")
    rm.add_argument("id")
    test = ta.add_parser("test", help="build a target's scrape configuration, then probe it once from this host")
    test.add_argument("id")
    act.add_parser("sync", help="queue one sync of the scrape files, pve.yml and alert rules now")


CLIENT_HANDLERS = {"observe": observe_cmd}
