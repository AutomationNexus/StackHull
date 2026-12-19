"""``hull setup``: the layout and network, the first-admin token and the admin reset."""

from __future__ import annotations

import argparse
import contextlib
from typing import Any

from pydantic import ValidationError

from stackhull.cli.client import LocalClient
from stackhull.cli.output import ask, say, warn
from stackhull.cli.commands import _common
from stackhull.cli.commands._common import run_job
from stackhull.core import activity
from stackhull.core import auth as core_auth
from stackhull.core.redaction import register_secret_value
from stackhull.core.setup import SetupError, SetupUsageError, SetupValues, plan_setup
from stackhull.core.settings import SiteSettings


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


ROLES = {"standalone": "off", "hub": "hub", "spoke": "spoke"}


def _identity_plan(rt: Any, a: Any) -> tuple[dict[str, Any] | None, str | None]:
    """Validate ``--role``/``--site-id``/``--site-name``; return the identity to apply or the problem."""
    if not (a.role or a.site_id or a.site_name):
        return None, None
    cur_site, cur_fed = rt.settings.site, rt.settings.federation
    if a.site_name and not a.site_id and not cur_site.id:
        return None, "--site-name needs --site-id <slug> (this install has no site id yet)"
    try:
        site = SiteSettings(
            id=a.site_id if a.site_id is not None else cur_site.id,
            name=a.site_name if a.site_name is not None else cur_site.name,
        )
    except ValidationError as exc:
        msg = str(exc.errors()[0].get("msg", "invalid value")).removeprefix("Value error, ")
        return None, f"site identity: {msg}"
    role = ROLES[a.role] if a.role else cur_fed.role
    if role == "spoke" and not site.id:
        return None, "--role spoke needs a site id: add --site-id <slug> (e.g. node-b)"
    patch: dict[str, Any] = {}
    if a.site_id is not None and site.id != cur_site.id:
        patch["id"] = site.id
    if a.site_name is not None and site.name != cur_site.name:
        patch["name"] = site.name
    return {"role": role if a.role else None, "site": patch}, None


def _request_links_sync() -> None:
    """Ask the running daemon to queue a links sync (it writes the hub's scrape files).

    A CLI process has no job workers of its own, so a job queued in-process would never run. When
    the daemon is not up yet (first setup) there is nothing to ask: its scheduled sync covers it.
    """
    with contextlib.suppress(Exception):  # best effort; setup itself already succeeded
        LocalClient.from_state().post("/api/links/sync-all", {})


def _prometheus_hint(rt: Any, before: str, after: str) -> None:
    """Say how to apply a role change to or from hub to an installed Prometheus (its receiver flag is rendered).

    The panel and API queue that redeploy themselves; a CLI process has no job workers, and setup may run before the
    daemon, so it only says what to run.
    """
    from stackhull.lifecycle import records  # lazy: setup's own imports stay light

    if (before == "hub") == (after == "hub"):
        return
    with contextlib.suppress(Exception):  # a hint only; setup itself already succeeded
        if "prometheus" in records.installed_apps(rt.db):
            say("Prometheus applies the new role at its next redeploy: run `hull redeploy prometheus` if it runs")


def _apply_identity(rt: Any, identity: dict[str, Any]) -> None:
    """Persist the role and site identity chosen at setup, then refresh DNS/edge links."""
    role, site_patch = identity.get("role"), identity.get("site") or {}
    changed = False
    before = rt.settings.federation.role
    if role is not None and before != role:
        rt.store.update("federation", {"role": role}, actor="operator")
        _prometheus_hint(rt, before, role)
        changed = True
        if role == "spoke":
            say("federation role: spoke; on the hub, add this site with `hull observe agent add <id> --kind site`")
            say("and mint its push token with `hull observe agent token mint <id>`")
        elif role == "hub":
            say("federation role: hub; add an agent with `hull observe agent add <id>`, then mint its token")
    if site_patch:
        rt.store.update("site", site_patch, actor="operator")
        changed = True
        site = rt.settings.site
        say(f"site identity: {site.id}" + (f" ({site.name})" if site.name else ""))
    if changed:
        _request_links_sync()


def setup(rt: Any, a: Any) -> int:
    """``hull setup``."""
    if (a.issue_token or a.reset_admin) and (a.role or a.site_id or a.site_name):
        warn("setup: --role/--site-id/--site-name belong to the layout setup, not to --issue-token/--reset-admin")
        return 2
    if a.reset_admin:
        return _reset_admin(rt, a)
    if a.issue_token:
        return _issue_token(rt, "cli")
    identity, problem = _identity_plan(rt, a)
    if problem:
        warn(f"setup: {problem}")
        return 2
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
    if code == 0 and identity:
        _apply_identity(rt, identity)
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
    s.add_argument("--role", choices=["standalone", "hub", "spoke"],
                   help="federation role (default: leave unchanged); spoke also needs --site-id")  # fmt: skip
    s.add_argument("--site-id", help="this site's short slug (e.g. node-b) shown on a hub's fleet view")
    s.add_argument("--site-name", help="this site's display name, used in notification subjects (default: the site id)")


HANDLERS = {"setup": setup}
