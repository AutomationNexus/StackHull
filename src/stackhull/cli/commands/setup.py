"""``hull setup``: the layout and network, the first-admin token and the admin reset."""

from __future__ import annotations

import argparse
from typing import Any

from stackhull.cli.output import ask, say, warn
from stackhull.cli.commands import _common
from stackhull.cli.commands._common import run_job
from stackhull.core import activity
from stackhull.core import auth as core_auth
from stackhull.core.redaction import register_secret_value
from stackhull.core.setup import SetupError, SetupUsageError, SetupValues, plan_setup


def _issue_token(rt: Any, via: str) -> int:
    """Issue a setup token and print it (once, on its own line) with the panel address."""
    try:
        token = core_auth.issue_setup_token(rt.db)
    except core_auth.AdminExists:
        warn("an admin already exists; use --reset-admin to start over")
        return 1
    register_secret_value(token)  # keep it out of logs from here on
    activity.record(rt.db, actor="operator", action="auth.setup_token_issued", detail={"via": via})
    edge = rt.settings.edge
    url = f"https://{edge.panel_host}.{edge.domain}/" if edge.domain else f"http://127.0.0.1:{rt.bootstrap.port}/ (ssh -L {rt.bootstrap.port}:127.0.0.1:{rt.bootstrap.port} <host>)"
    say(f"Open {url} and enter this one-time setup token (valid 24 hours):")
    print(token, flush=True)  # say() would redact it
    return 0


def _reset_admin(rt: Any, a: Any) -> int:
    """Delete the admin and every session, then issue a fresh token."""
    if not a.yes:
        if not _common.interactive():
            warn("--reset-admin needs --yes when not run from a terminal")
            return 2
        if not ask("Delete the admin account and sign out every session? [y/N] "):
            say("aborted; nothing was changed")
            return _common.DECLINED
    core_auth.reset_admin(rt.db)
    activity.record(rt.db, actor="operator", action="auth.admin_reset", detail={"via": "cli"})
    return _issue_token(rt, "cli")


def setup(rt: Any, a: Any) -> int:
    """``hull setup``."""
    if a.reset_admin:
        return _reset_admin(rt, a)
    if a.issue_token:
        return _issue_token(rt, "cli")
    values = SetupValues(
        config_root=a.config_root, data_root=a.data_root, v6_mode=a.v6_mode,
        v4_subnet=a.v4_subnet, v6_subnet=a.v6_subnet,
    )  # fmt: skip
    try:
        plan = plan_setup(rt, values)
    except SetupUsageError as exc:
        warn(f"setup: {exc}")
        return 2
    except SetupError as exc:
        warn(f"setup: {exc}")
        return 1
    if not a.yes:
        if not _common.interactive():
            warn("setup needs --yes when not run from a terminal")
            return 2
        for line in plan.lines():
            say(line)
        if not ask("Proceed? [y/N] "):
            say("aborted; nothing was changed")
            return _common.DECLINED
    code = run_job(rt, "system.setup", values.model_dump(exclude_none=True))
    if code == 0 and core_auth.admin_row(rt.db) is None:
        return _issue_token(rt, "setup")
    return code


def register(sub: argparse._SubParsersAction) -> None:
    """Add the ``hull setup`` parser."""
    s = sub.add_parser("setup", help="choose paths and network, create the layout and network")
    s.add_argument("--yes", action="store_true", help="do not ask")
    s.add_argument("--config-root")
    s.add_argument("--data-root")
    s.add_argument("--v6-mode", choices=["nat66", "ula", "routed", "off"])
    s.add_argument("--v4-subnet")
    s.add_argument("--v6-subnet")
    s.add_argument("--issue-token", action="store_true", help="print a one-time token for the first-admin screen")
    s.add_argument("--reset-admin", action="store_true", help="delete the admin and sessions, print a new token")


HANDLERS = {"setup": setup}
