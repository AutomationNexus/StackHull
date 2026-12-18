"""Prometheus' own login (its ``web.yml``): the fixed user, the stored password and the header StackHull sends.

Every client StackHull runs sends it and nobody types it: the hub's ingest sink, Grafana's datasource, Homepage's
widget, the self-scrape (``web.cred``) and the edge, which adds it to each request it forwards to the Prometheus UI
behind the StackHull sign-in, so a browser never sees a password prompt. A Prometheus rendered before the login
existed asks for none: every reader here then returns ``None`` and its caller sends no credential.

No function here logs, returns in an error, or otherwise reveals the password; a caller that turns the header into
an error names the app only.
"""

from __future__ import annotations

import base64
import logging
from typing import Any

from stackhull.core.secrets import SecretNotFound

log = logging.getLogger(__name__)

APP = "prometheus"
USER = "stackhull"
SECRET = "web_password"  # its secret in the store (the bcrypt hash ``web_password_hash`` is derived from it)
WEB_CONFIG_FLAG = "--web.config.file="  # Prometheus' login (web.yml), in its app.yml command


def password(store: Any) -> str | None:
    """Return the stored password, or ``None`` while the login does not exist yet."""
    try:
        return str(store.get(f"{APP}.{SECRET}").reveal())
    except SecretNotFound:
        return None


def header(value: str) -> str:
    """Return the ``Authorization`` value of the login for password ``value``."""
    return "Basic " + base64.b64encode(f"{USER}:{value}".encode()).decode("ascii")


def edge_logins(store: Any) -> dict[str, str]:
    """Return the ``Authorization`` values the edge adds per app id: Prometheus' once its login exists."""
    value = password(store)
    return {} if value is None else {APP: header(value)}


def rendered_with_login(paths: Any) -> bool | None:
    """Whether the rendered Prometheus starts with its login; ``None`` when no rendered compose file can be read."""
    try:
        text = (paths.stacks / APP / "compose.yml").read_text(encoding="utf-8")
    except OSError:
        return None
    return WEB_CONFIG_FLAG in text


def ensure_on_upgrade(rt: Any) -> None:
    """Startup hook: an installed Prometheus rendered without its login gets one redeploy, which adds it.

    A host upgraded from a build before the login keeps the old render until its next redeploy, and that render lets
    anything on Prometheus' networks read and write it. The redeploy generates the login (its secrets are marked
    ``backfill``), renders web.yml, re-syncs the linked apps and re-renders the edge. It is asked for on every start
    until the rendered file carries the flag, so a redeploy that failed is tried again. Never raises.
    """
    from stackhull.core.jobs import JobConflict
    from stackhull.lifecycle import records  # the lifecycle imports the observe package

    try:
        rec = records.get_app(rt.db, APP)
        if rec is None or not rec.installed or rendered_with_login(rt.paths) is not False:
            return
        rt.runner.submit("app.redeploy", {"app": APP}, app_id=APP, actor="system")
        log.info("prometheus was rendered without its login; a redeploy is queued to add it")
    except JobConflict:  # a job of the app is queued or running already; the next start checks again
        log.debug("prometheus login: a job of the app is already queued")
    except Exception as exc:
        log.warning("prometheus login: the redeploy that adds it was not queued (%s); the next start retries",
                    type(exc).__name__)  # fmt: skip


def request_edge(rt: Any) -> None:
    """Queue an edge re-render after the login changed (a rotation, a back-fill), so the header follows it."""
    from stackhull.lifecycle import edge  # edge imports the lifecycle

    try:
        edge.trigger_reconcile(rt)
    except Exception as exc:  # the nightly edge.reconcile repairs it
        log.warning("prometheus login: the edge re-render was not queued (%s)", type(exc).__name__)
