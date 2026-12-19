"""``hull observe``: the hub's push agents and their tokens, and an on-demand sync, over the local API.

A push token is printed exactly once, by ``hull observe agent token mint``, and that command writes nothing else
to stdout, so ``hull observe agent token mint web-1 > token`` captures the token alone. Nothing here prints a
stored token: the list shows ids and dates only. ``config`` and ``bundle`` render an agent's Alloy config and its
install files; they hold credential references (``sys.env(...)``) only, never a value. ``legacy list`` and
``legacy purge`` name the 1.x observe credentials the 2.0 upgrade kept for a rollback, and delete them once the
upgrade is verified; they print names only.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

from pydantic import ValidationError

from stackhull.cli.client import LocalClient
from stackhull.cli.commands import _common
from stackhull.cli.output import ask, say, say_json, warn
from stackhull.core.redaction import register_secret_value
from stackhull.core.settings import ObserveAgent

AGENTS = "/api/observe/agents"
SYNC = "/api/observe/sync"
LEGACY = "/api/observe/legacy"


class _Usage(Exception):
    """A refused argument (exit 2); the message never holds a value."""


def _agent_path(agent_id: str, leaf: str = "") -> str:
    return f"{AGENTS}/{quote(agent_id, safe='')}" + (f"/{leaf}" if leaf else "")


def _validation_message(exc: ValidationError) -> str:
    """Return the first refusal as one line: field and reason, never the submitted value."""
    err = exc.errors()[0]
    loc = ".".join(str(p) for p in err.get("loc", ()))
    msg = str(err.get("msg", "invalid value")).removeprefix("Value error, ")
    return f"invalid agent: {loc}: {msg}" if loc else f"invalid agent: {msg}"


def _agent_from_args(a: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"id": a.id, "name": a.name or a.id, "kind": a.kind, "site": a.site or a.id,
                            "expected": not a.not_expected}  # fmt: skip
    if a.ingest_url:
        body["ingest_url"] = a.ingest_url
    try:
        ObserveAgent.model_validate(body)  # refuse before any call; the daemon checks again
    except ValidationError as exc:
        raise _Usage(_validation_message(exc)) from None
    return body


def _when(row: dict[str, Any]) -> str:
    return f"last push {row['last_push_at']}" if row.get("last_push_at") else "never pushed"


def _add(client: LocalClient, a: Any) -> int:
    out = client.post(AGENTS, _agent_from_args(a))
    agent = out["agent"]
    say(f"added {agent['kind']} agent {agent['id']} (site {agent['site']})")
    say(f"next: mint its push token with `hull observe agent token mint {agent['id']}`")
    return 0


_STATUS = {"ok": "pushing", "stale": "silent", "waiting": "never pushed", "no-token": "no live token",
           "pending": "waiting for its first push (alerting turns on then)", "disabled": "disabled"}


def _quiet(agent: dict[str, Any]) -> str:
    """How a not-expected agent reads: quiet for good, or until its first push turns alerting on."""
    return "not expected until its first push" if agent.get("auto_expect") else "not expected"


def _list(client: LocalClient, a: Any) -> int:
    rows = client.get(AGENTS)
    if a.json:
        say_json(rows)
        return 0
    if not rows:
        say("no observe agents; add one with `hull observe agent add <id>`")
        return 0
    for row in rows:
        ag = row["agent"]
        quiet = "" if ag.get("expected", True) else f"  ({_quiet(ag)})"
        say(f"{ag['id']}  {ag['kind']}  site {ag['site']}  {row['live_count']} live token(s)  {_when(row)}{quiet}")
    return 0


def _show(client: LocalClient, a: Any) -> int:
    row = client.get(_agent_path(a.id))
    if a.json:
        say_json(row)
        return 0
    ag = row["agent"]
    say(f"agent: {ag['id']} ({ag['name']})")
    expected = "yes" if ag.get("expected", True) else "no" if not ag.get("auto_expect") else "no, until its first push"
    say(f"kind: {ag['kind']}  site: {ag['site']}  expected: {expected}")
    if row.get("status"):
        say(f"status: {_STATUS.get(row['status'], row['status'])}")
    if ag.get("ingest_url"):
        say(f"ingest url: {ag['ingest_url']}")
    say(f"scrapes: {len(ag.get('scrape') or [])}  probes: {len(ag.get('probes') or [])}")
    say(f"{row['live_count']} live token(s), {_when(row)}")
    if row.get("last_error"):
        say(f"last error: {row['last_error']}")
    return 0


def _remove(client: LocalClient, a: Any) -> int:
    out = client.delete(_agent_path(a.id))
    say(f"removed agent {out['id']}; revoked {out['revoked_count']} token(s)")
    return 0


def _token_mint(client: LocalClient, a: Any) -> int:
    out = client.post(_agent_path(a.id, "tokens"))
    token = out["value"]
    register_secret_value(token)  # keep it out of anything printed afterwards (an error included)
    try:
        sys.stdout.write(token + "\n")  # the only stdout line, unredacted on purpose: say() would mask it
        sys.stdout.flush()
    except (OSError, ValueError):  # a closed or broken stdout: nobody saw the token, so it must not stay live
        token_id = int(out["id"])
        try:
            client.delete(_agent_path(a.id, f"tokens/{token_id}"))
        except Exception as exc:  # the token is live and unseen: say exactly how to revoke it
            warn(f"push token {token_id} could not be written to stdout and is still live: revoking it failed "
                 f"({type(exc).__name__}); revoke it now with `hull observe agent token revoke {a.id} {token_id}`")  # fmt: skip
            return 1
        warn(f"push token {token_id} could not be written to stdout; it was revoked again, mint a new one")
        return 1
    warn(f"push token {out['id']} for agent {a.id} (shown once; install it on the agent host now)")
    return 0


def _token_list(client: LocalClient, a: Any) -> int:
    rows = client.get(_agent_path(a.id, "tokens"))
    if a.json:
        say_json(rows)
        return 0
    if not rows:
        say(f"agent {a.id} has no tokens; mint one with `hull observe agent token mint {a.id}`")
        return 0
    for t in rows:
        state = "live" if t["live"] else f"revoked {t['revoked_at']}"
        say(f"{t['id']}  created {t['created_at']}  {state}")
    return 0


def _token_revoke(client: LocalClient, a: Any) -> int:
    out = client.delete(_agent_path(a.id, f"tokens/{int(a.token_id)}"))
    say(f"revoked token {out['id']} of agent {a.id}" if out["revoked"] else f"token {out['id']} was already revoked")
    return 0


_BUNDLE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}(?:/[A-Za-z0-9][A-Za-z0-9._-]{0,63})?")


def _config(client: LocalClient, a: Any) -> int:
    out = client.get(_agent_path(a.id, "config"))
    sys.stdout.write(out["config"])
    return 0


def _write_file(root: Path, name: str, mode: int, content: str) -> None:
    """Write one bundle file with ``mode`` from creation on; an existing file (or link) is replaced, never followed."""
    if _BUNDLE_NAME.fullmatch(name) is None or ".." in name:
        raise _Usage("the hub answered a bundle file name this command refuses")
    path = root / name
    path.parent.mkdir(mode=0o755, exist_ok=True)
    if path.is_symlink() or path.exists():
        path.unlink()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), mode)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)
    os.chmod(path, mode)  # the umask may have narrowed it


def _bundle(client: LocalClient, a: Any) -> int:
    root = Path(a.out)
    if root.exists() and not root.is_dir():
        raise _Usage(f"{root} exists and is not a directory")
    if root.is_dir() and any(root.iterdir()) and not a.force:
        raise _Usage(f"{root} is not empty; pass --force to overwrite the bundle files in it")
    out = client.get(_agent_path(a.id, "config"))
    root.mkdir(mode=0o755, parents=True, exist_ok=True)
    for f in out["files"]:
        _write_file(root, str(f["name"]), int(str(f["mode"]), 8) & 0o777, str(f["content"]))
    say(f"wrote {len(out['files'])} files for agent {out['agent_id']} to {root}; read README.md there next")
    say(f"fill in {root / 'hull.env'} on the agent host only (mode 0600); it never holds a value here")
    return 0


def _sync(client: LocalClient, a: Any) -> int:
    out = client.post(SYNC)
    if out.get("queued"):
        say(f"queued observe sync (job {out.get('job_id')})")
    else:
        say("an observe sync is already queued or running")
    return 0


def _legacy_list(client: LocalClient, a: Any) -> int:
    names = client.get(LEGACY)["names"]
    if a.json:
        say_json(names)
    elif not names:
        say("no 1.x observe credential is stored")
    else:
        say("\n".join(names))
    return 0


def _legacy_purge(client: LocalClient, a: Any) -> int:
    """Delete the kept 1.x credentials after naming them; ``--yes`` or a terminal answer confirms (rule 2)."""
    names = client.get(LEGACY)["names"]
    if not names:
        say("no 1.x observe credential is stored: nothing to delete")
        return 0
    say(f"{len(names)} 1.x observe credential(s) kept for a rollback to 1.x: {', '.join(names)}")
    if not a.yes:
        if not _common.interactive():
            warn("deleting them is destructive (a rollback to 1.x then has none of them): pass --yes to confirm")
            return 2
        if not ask("Delete them? A rollback to 1.x then has none of these credentials. [y/N] "):
            warn("cancelled")
            return _common.DECLINED
    out = client.post(f"{LEGACY}/purge", {"names": names})
    removed = out.get("removed") or []
    say(f"deleted {len(removed)} 1.x observe credential(s)" + (f": {', '.join(removed)}" if removed else ""))
    if out.get("skipped"):
        warn(f"{out['skipped']} were already gone")
    return 0


LEGACY_VERBS = {"list": _legacy_list, "purge": _legacy_purge}
AGENT_VERBS = {"add": _add, "list": _list, "show": _show, "rm": _remove, "config": _config, "bundle": _bundle}
TOKEN_VERBS = {"mint": _token_mint, "list": _token_list, "revoke": _token_revoke}


def observe_cmd(client: LocalClient, a: Any) -> int:
    """``hull observe ...``; a refused argument is a usage error (exit 2)."""
    try:
        if a.action == "sync":
            return _sync(client, a)
        if a.action == "legacy":
            return LEGACY_VERBS[a.legacy_action](client, a)
        if a.agent_action == "token":
            return TOKEN_VERBS[a.token_action](client, a)
        return AGENT_VERBS[a.agent_action](client, a)
    except _Usage as exc:
        warn(exc)
        return 2


def register(sub: argparse._SubParsersAction) -> None:
    """Add ``hull observe`` and its verbs."""
    s = sub.add_parser("observe", help="the hosts and sites that push metrics and logs to this hub")
    act = s.add_subparsers(dest="action", required=True)
    agent = act.add_parser("agent", help="the push agents this hub accepts and their tokens")
    aa = agent.add_subparsers(dest="agent_action", required=True)
    add = aa.add_parser("add", help="register an agent on this hub (hub only)")
    add.add_argument("id", help="the agent id, its `agent` label (1-32 lowercase letters, digits or hyphens)")
    add.add_argument("--kind", choices=["node", "site"], default="node",
                     help="node: a host outside StackHull; site: another StackHull site (default node)")  # fmt: skip
    add.add_argument("--name", help="the name an operator reads (default: the id)")
    add.add_argument("--site", help="the `site` label of every sample from it (default: the id)")
    add.add_argument("--ingest-url", metavar="URL", help="the hub base URL it pushes to, when not the usual one")
    add.add_argument("--not-expected", action="store_true", help="show it when silent, but never alert on it")
    aa.add_parser("list", help="list the agents, their live tokens and last push").add_argument(
        "--json", action="store_true")  # fmt: skip
    show = aa.add_parser("show", help="show one agent")
    show.add_argument("id")
    show.add_argument("--json", action="store_true")
    rm = aa.add_parser("rm", help="remove an agent and revoke its tokens")
    rm.add_argument("id")
    cfg = aa.add_parser("config", help="print an agent's Alloy config (credentials as env references only)")
    cfg.add_argument("id")
    bun = aa.add_parser("bundle", help="write an agent's Alloy config and install files to a directory")
    bun.add_argument("id")
    bun.add_argument("--out", required=True, metavar="DIR", help="the directory to write; it must be empty or new")
    bun.add_argument("--force", action="store_true", help="overwrite the bundle files in a non-empty directory")
    tok = aa.add_parser("token", help="an agent's push tokens")
    ta = tok.add_subparsers(dest="token_action", required=True)
    mint = ta.add_parser("mint", help="mint a push token and print it once, alone on stdout (hub only)")
    mint.add_argument("id")
    tl = ta.add_parser("list", help="list an agent's tokens: ids and dates, never a value")
    tl.add_argument("id")
    tl.add_argument("--json", action="store_true")
    rv = ta.add_parser("revoke", help="revoke one token now")
    rv.add_argument("id")
    rv.add_argument("token_id", type=int, help="the token id from `token list`")
    act.add_parser("sync", help="queue one sync of the Observe stack's scrape files and alert rules now")
    leg = act.add_parser("legacy", help="the 1.x observe credentials the 2.0 upgrade kept for a rollback to 1.x")
    la = leg.add_subparsers(dest="legacy_action", required=True)
    la.add_parser("list", help="list their names (never a value)").add_argument("--json", action="store_true")
    purge = la.add_parser("purge", help="delete them once the upgrade is verified (a rollback to 1.x loses them)")
    purge.add_argument("--yes", action="store_true", help="confirm without a prompt")


CLIENT_HANDLERS = {"observe": observe_cmd}
