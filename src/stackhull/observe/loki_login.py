"""Loki's login (its gateway's ``gateway.yml``): the fixed user, the stored password and the header StackHull sends.

Loki has no login of its own. Its bundle runs it on loopback and puts a Traefik gateway in its network namespace,
whose basic-auth middleware holds only the bcrypt hash of ``web_password``. Every client StackHull runs sends the
login and nobody types it: the hub's ingest sink, Grafana's datasource, Alloy's push (a credential file it reads with
``local.file``), Prometheus' scrape of Loki's ``/metrics`` (the provide's ``auth``), the health probe and the edge,
which adds it to each request it forwards to Loki behind the StackHull sign-in. A Loki rendered before the login
existed asks for none: every reader here then returns ``None`` and its caller sends no credential.

The user is the scrape user (``naming.SCRAPE_USER``): Prometheus' ``basic_auth`` of a provide sends that name.
No function here logs, returns in an error, or otherwise reveals the password.
"""

from __future__ import annotations

import logging
from typing import Any

from stackhull.core import naming
from stackhull.core.secrets import SecretNotFound
from stackhull.observe import prometheus_login

log = logging.getLogger(__name__)

APP = "loki"
USER = naming.SCRAPE_USER
SECRET = "web_password"  # its secret in the store (the bcrypt hash ``web_password_hash`` is derived from it)
GATEWAY_FLAG = "--providers.file.filename=/etc/loki-gateway/gateway.yml"  # the gateway's command, in the compose file
CRED_FILE = "loki-login.cred"  # Alloy's copy of the password, in its ``files`` (the secret file mode), read by local.file
REDEPLOY = prometheus_login.REDEPLOY
ORIGIN = "loki-login"  # the ``origin`` the startup hook puts in the payload of each redeploy it queues


def password(store: Any) -> str | None:
    """Return the stored password, or ``None`` while the login does not exist yet."""
    try:
        return str(store.get(f"{APP}.{SECRET}").reveal())
    except SecretNotFound:
        return None


def header(value: str) -> str:
    """Return the ``Authorization`` value of the login for password ``value``."""
    return prometheus_login.basic(USER, value)


def edge_logins(store: Any) -> dict[str, str]:
    """Return ``{"loki": <Authorization value>}`` once the login exists; nothing when the store cannot be read."""
    try:
        value = password(store)
    except Exception as exc:
        log.warning("loki login: not added at the edge, the secret store could not be read (%s)", type(exc).__name__)
        return {}
    return {} if value is None else {APP: header(value)}


def rendered_with_login(paths: Any) -> bool | None:
    """Whether the rendered Loki runs behind its gateway; ``None`` when no rendered compose file can be read."""
    try:
        text = (paths.stacks / APP / "compose.yml").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return GATEWAY_FLAG in text


def ensure_on_upgrade(rt: Any) -> None:
    """Startup hook: an installed, running Loki rendered without its gateway gets one redeploy, which adds it.

    The same rules as ``prometheus_login.ensure_on_upgrade``: nothing for a Loki the operator stopped, nor while a
    redeploy of it is pending or one this hook queued failed recently; the doctor's ingest check names the gap.
    Never raises.
    """
    from stackhull.core.jobs import JobConflict
    from stackhull.lifecycle import records  # the lifecycle imports the observe package

    try:
        rec = records.get_app(rt.db, APP)
        if rec is None or not rec.installed or rendered_with_login(rt.paths) is not False:
            return
        if reason := prometheus_login._skip_reason(rt.db, APP, ORIGIN):
            log.info("loki was rendered without its login; no redeploy queued (%s)", reason)
            return
        rt.runner.submit(REDEPLOY, {"app": APP, "origin": ORIGIN}, app_id=APP, actor="system")
        log.info("loki was rendered without its login; a redeploy is queued to add it")
    except JobConflict:
        log.debug("loki login: a job of the app is already queued")
    except Exception as exc:
        log.warning("loki login: the redeploy that adds it was not queued (%s); the next start retries",
                    type(exc).__name__)  # fmt: skip


def after_rotation(rt: Any, app_id: str, name: str) -> None:
    """After ``secret.rotate`` stored a new value: re-render the edge when it was this login's password."""
    if (app_id, name) == (APP, SECRET):
        prometheus_login.request_edge(rt)


ALLOY_APP = "alloy"


def rotation_locks(runtime: Any, app_id: str, name: str) -> list[str]:
    """Return the lock a rotation of Loki's login takes besides its own: Alloy's, when Alloy is installed.

    ``before_up`` rewrites Alloy's copy of the password from inside the ``secret.rotate`` job, which already holds
    ``network`` and ``app:loki``; ``app:alloy`` sorts before ``app:loki``, so it cannot be taken nested there
    (``core.locks`` refuses an out-of-order request). The job declares it instead, and takes all three in order.
    """
    if (app_id, name) != (APP, SECRET):
        return []
    from stackhull.lifecycle import records

    try:
        installed = records.installed_apps(runtime.db)
    except Exception:  # no store to read: the rotation runs without it and the links sync writes Alloy's copy
        return []
    return [f"app:{ALLOY_APP}"] if ALLOY_APP in installed else []


def before_up(jctx: Any, app_id: str, name: str, value: str) -> bool:
    """While a rotation (or its restore) has Loki stopped: give Alloy the password the gateway is about to ask for.

    Alloy retries a push that cannot connect but drops one the gateway answers with 401. Writing its credential
    file while Loki is down, before the gateway starts with the new hash, means its pushes wait for Loki instead of
    being refused with the old password; the links sync after the store then finds the same bytes. Only an existing
    ``loki-login.cred`` (Alloy linked to this Loki with its login) is rewritten, and only under ``app:alloy``, which
    the rotation job declares (``rotation_locks``); without it, or on any error, the file is left to that links sync,
    as before. Returns whether the file was written; never logs a value.
    """
    if (app_id, name) != (APP, SECRET):
        return False
    from stackhull.core import locks
    from stackhull.lifecycle import records
    from stackhull.lifecycle.hookctx import build_context  # hookctx imports the link tree

    rt = jctx.runtime
    try:
        if ALLOY_APP not in records.installed_apps(rt.db):
            return False
        if f"app:{ALLOY_APP}" not in locks.held():  # installed after the job took its locks
            log.info("loki login: alloy's copy left for the links sync (its lock is not held)")
            return False
        ctx = build_context(jctx, ALLOY_APP, mode="reconcile")
        ctx.arm(30.0)
        try:
            if ctx.files.read("stack", CRED_FILE) is None:
                return False
            return bool(ctx.files.write("stack", CRED_FILE, value, secret=True))
        finally:
            ctx.revoke()
    except Exception as exc:  # the links sync after the store writes it; the message never carries the value
        log.warning("loki login: alloy's copy left for the links sync (%s)", type(exc).__name__)
        return False
