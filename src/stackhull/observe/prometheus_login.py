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
from datetime import UTC, datetime, timedelta
from typing import Any

from stackhull.core.secrets import SecretNotFound

log = logging.getLogger(__name__)

APP = "prometheus"
USER = "stackhull"
SECRET = "web_password"  # its secret in the store (the bcrypt hash ``web_password_hash`` is derived from it)
WEB_CONFIG_FLAG = "--web.config.file="  # Prometheus' login (web.yml), in its app.yml command
REDEPLOY = "app.redeploy"
ORIGIN = "prometheus-login"  # the ``origin`` the startup hook puts in the payload of each redeploy it queues
RETRY_AFTER = timedelta(days=7)  # a failed redeploy is not asked for again sooner; the doctor warns meanwhile


def password(store: Any) -> str | None:
    """Return the stored password, or ``None`` while the login does not exist yet."""
    try:
        return str(store.get(f"{APP}.{SECRET}").reveal())
    except SecretNotFound:
        return None


def basic(user: str, value: str) -> str:
    """Return the ``Authorization`` value of basic auth for ``user`` and password ``value``."""
    return "Basic " + base64.b64encode(f"{user}:{value}".encode()).decode("ascii")


def header(value: str) -> str:
    """Return the ``Authorization`` value of the login for password ``value``."""
    return basic(USER, value)


def edge_logins(store: Any) -> dict[str, str]:
    """Return the ``Authorization`` values the edge adds per app id: Prometheus' once its login exists.

    A store that cannot be read gives none (logged by error type only): the edge still renders every route, and
    Prometheus' UI then asks the signed-in browser for the login until the next edge render reads it.
    """
    try:
        value = password(store)
    except Exception as exc:
        log.warning("prometheus login: not added at the edge, the secret store could not be read (%s)",
                    type(exc).__name__)  # fmt: skip
        return {}
    return {} if value is None else {APP: header(value)}


def rendered_with_login(paths: Any) -> bool | None:
    """Whether the rendered Prometheus starts with its login; ``None`` when no rendered compose file can be read."""
    try:
        text = (paths.stacks / APP / "compose.yml").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):  # a damaged file reads as "cannot tell", never as a crash
        return None
    return WEB_CONFIG_FLAG in text


def _skip_reason(db: Any, app: str = APP, origin: str = ORIGIN) -> str | None:
    """Why the startup redeploy must not be queued: the operator stopped Prometheus, or a redeploy is pending or failed.

    A redeploy brings the app up and records ``running`` as its intent, so it would start a Prometheus the operator
    stopped: that one keeps its old render, and the doctor's ingest check warns until someone redeploys it. A
    redeploy of it that is queued or running (whoever asked: it adds the login too), or one this hook queued that
    failed within ``RETRY_AFTER``, is not asked for again at each start. An operator's redeploy that failed for its
    own reason does not hold the hook back: only a payload carrying ``ORIGIN`` counts.
    """
    conn = db.connection()
    row = conn.execute("SELECT desired_state FROM apps WHERE id = ?", (app,)).fetchone()
    if row is None or row["desired_state"] != "running":
        return "stopped"
    cutoff = (datetime.now(UTC) - RETRY_AFTER).isoformat(timespec="seconds").replace("+00:00", "Z")
    busy = conn.execute(
        "SELECT 1 FROM jobs WHERE kind = ? AND app_id = ? AND (status IN ('queued', 'running') "
        "OR (status = 'failed' AND finished_at >= ? AND json_valid(params_json) "
        "AND json_extract(params_json, '$.origin') = ?)) LIMIT 1", (REDEPLOY, app, cutoff, origin),
    ).fetchone()  # fmt: skip
    return "pending or recently failed" if busy else None


def ensure_on_upgrade(rt: Any) -> None:
    """Startup hook: an installed, running Prometheus rendered without its login gets one redeploy, which adds it.

    A host upgraded from a build before the login keeps the old render until its next redeploy, and that render lets
    anything on Prometheus' networks read and write it. The redeploy generates the login (its secrets are marked
    ``backfill``), renders web.yml, re-syncs the linked apps and re-renders the edge. Nothing is queued for a
    Prometheus the operator stopped, nor while a redeploy of it is pending or failed recently (``_skip_reason``):
    the doctor's ingest check names the gap instead. Never raises.
    """
    from stackhull.core.jobs import JobConflict
    from stackhull.lifecycle import records  # the lifecycle imports the observe package

    try:
        rec = records.get_app(rt.db, APP)
        if rec is None or not rec.installed or rendered_with_login(rt.paths) is not False:
            return
        if reason := _skip_reason(rt.db):
            log.info("prometheus was rendered without its login; no redeploy queued (%s)", reason)
            return
        rt.runner.submit(REDEPLOY, {"app": APP, "origin": ORIGIN}, app_id=APP, actor="system")
        log.info("prometheus was rendered without its login; a redeploy is queued to add it")
    except JobConflict:  # a job of the app is queued or running already; the next start checks again
        log.debug("prometheus login: a job of the app is already queued")
    except Exception as exc:
        log.warning("prometheus login: the redeploy that adds it was not queued (%s); the next start retries",
                    type(exc).__name__)  # fmt: skip


def after_rotation(rt: Any, app_id: str, name: str) -> None:
    """After ``secret.rotate`` stored a new value: re-render the edge when it was this login's password."""
    if (app_id, name) == (APP, SECRET):
        request_edge(rt)


def request_edge(rt: Any) -> None:
    """Queue an edge re-render after the login changed (a rotation, a back-fill), so the header follows it."""
    from stackhull.lifecycle import edge  # edge imports the lifecycle

    try:
        edge.trigger_reconcile(rt)
    except Exception as exc:  # the nightly edge.reconcile repairs it
        log.warning("store login: the edge re-render was not queued (%s)", type(exc).__name__)
