"""An install that takes over an external route's host, with an automatic rollback and an undo.

``take_over_route: <host>`` on an install saves the stored external route (the whole row, as JSON, in
``external_route_takeovers``), deletes it so the app may serve the same host, and, if anything fails afterwards,
removes the half-installed app (its config and data stay) and puts the saved row back. A finished takeover can be
undone for 7 days (``hull app takeover-undo``). Activity rows carry host names only; the backend URL stays in the
saved row, never in a log.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from stackhull.core import activity
from stackhull.core.db import now_iso
from stackhull.core.jobs import JobCancelled, JobContext, register_kind
from stackhull.lifecycle import app_import, external_routes, records
from stackhull.lifecycle.order import removal_blockers
from stackhull.lifecycle.redeploy import LifecycleError

KEEP_DAYS = 7
log = logging.getLogger(__name__)


def _domain(rt: Any) -> str:
    return str(getattr(rt.settings.edge, "domain", "") or "")


def normalize_host(rt: Any, host: str) -> str:
    """Return the route label for ``host``: ``hull routes list`` prints ``<label>.<edge.domain>``, the row holds the label."""
    h = host.strip().rstrip(".").lower()
    d = _domain(rt).strip().rstrip(".").lower()
    if d and h.endswith("." + d) and "." not in h[: -len(d) - 1]:
        return h[: -len(d) - 1]
    return h


def check_request(rt: Any, app_id: str, host: str) -> str | None:
    """Return why ``host`` cannot be taken over by ``app_id``, or ``None`` when it can."""
    m = rt.registry.get(app_id)
    if external_routes.get_route(rt.db, host) is None:
        return f"{host!r} is not an external route"
    if host not in external_routes.manifest_hosts(m):
        return f"{app_id} does not serve the host {host!r}"
    return None


def check_import(rt: Any, app_id: str, value: str) -> Path:
    """Return the resolved import file for ``value`` (the cheap checks only; the archive is read in the job)."""
    return app_import.resolve_file(rt.paths.root, value)


def _cutoff() -> str:
    return (datetime.now(UTC) - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds").replace("+00:00", "Z")


def prune(rt: Any) -> int:
    """Delete closed takeover rows older than the 7-day undo window; return how many.

    A row that is still open for an app that is not installed is never deleted: it holds the only copy of a route
    that has not been put back (crash recovery restores it).
    """
    cutoff = _cutoff()
    installed = set(records.installed_apps(rt.db))
    with rt.db.transaction() as conn:
        old = conn.execute("SELECT id, app, restored_at FROM external_route_takeovers WHERE taken_at < ?",
                           (cutoff,)).fetchall()  # fmt: skip
        gone = [r["id"] for r in old if r["restored_at"] is not None or r["app"] in installed]
        for i in gone:
            conn.execute("DELETE FROM external_route_takeovers WHERE id = ?", (i,))
    return len(gone)


def open_takeover(rt: Any, app_id: str) -> Any | None:
    """Return the newest open takeover row of ``app_id``, or ``None`` (an older open row stays for ``recover``)."""
    return rt.db.connection().execute(
        "SELECT * FROM external_route_takeovers WHERE app = ? AND restored_at IS NULL ORDER BY id DESC LIMIT 1",
        (app_id,),
    ).fetchone()


def close_open(rt: Any, app_id: str) -> list[int]:
    """Close the open takeover rows of ``app_id`` without restoring; return their ids (``reopen`` takes them back).

    A normal removal ends the undo window.
    """
    with rt.db.transaction() as conn:
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM external_route_takeovers WHERE app = ? AND restored_at IS NULL", (app_id,)).fetchall()]
        for i in ids:
            conn.execute("UPDATE external_route_takeovers SET restored_at = ? WHERE id = ?", (now_iso(), i))
    return ids


def reopen(rt: Any, ids: list[int]) -> None:
    """Open the rows ``close_open`` closed again, once the app is installed again (a failed switch put it back)."""
    with rt.db.transaction() as conn:
        for i in ids:
            conn.execute("UPDATE external_route_takeovers SET restored_at = NULL WHERE id = ?", (i,))


def _saved(row: Any) -> external_routes.ExternalRoute:
    return external_routes.ExternalRoute(**json.loads(row["row_json"]))


def begin(ctx: JobContext, app_id: str, host: str) -> int:
    """Save the route row and delete the route in one transaction (no edge apply: the install's own follows)."""
    rt = ctx.runtime
    prune(rt)
    route = external_routes.get_route(rt.db, host)
    if route is None:
        raise LifecycleError(f"{host!r} is no longer an external route")
    with rt.db.transaction() as conn:
        cur = conn.execute(
            "INSERT INTO external_route_takeovers (app, host, row_json, taken_at) VALUES (?, ?, ?, ?)",
            (app_id, host, json.dumps(asdict(route), sort_keys=True), now_iso()),
        )
        external_routes.delete_route(rt, host, actor="system", trigger=False)
    activity.record(rt.db, actor="system", action="app.route_takeover", target=app_id, detail={"host": host})
    ctx.log(f"took over the external route {host}")
    return int(cur.lastrowid)


def _restore(rt: Any, row: Any) -> str | None:
    """Put the saved route back, mark the row and queue the edge apply; return why not (the row stays open)."""
    from stackhull.lifecycle.edge import trigger_apply  # edge imports the install module

    if (why := external_routes.restore_route(rt, _saved(row), trigger=False)) is not None:
        return why
    with rt.db.transaction() as conn:
        conn.execute("UPDATE external_route_takeovers SET restored_at = ? WHERE id = ?", (now_iso(), row["id"]))
    activity.record(rt.db, actor="system", action="app.route_takeover_restored", target=row["app"],
                    detail={"host": row["host"]})  # fmt: skip
    trigger_apply(rt)
    return None


def recover(rt: Any) -> None:
    """Startup hook: restore every open takeover whose app is not installed (a crash between delete and install)."""
    installed = set(records.installed_apps(rt.db))
    busy = {r["app_id"] for r in rt.db.connection().execute(
        "SELECT app_id FROM jobs WHERE kind IN ('app.install', 'app.takeover_undo') AND status IN ('queued', 'running')"
    ).fetchall()}  # fmt: skip
    for row in rt.db.connection().execute(
            "SELECT * FROM external_route_takeovers WHERE restored_at IS NULL ORDER BY id").fetchall():
        if row["app"] in installed or row["app"] in busy:
            continue
        try:
            why = _restore(rt, row)
        except Exception as exc:  # one row never stops the others or the daemon
            log.warning("route takeover recovery for %s failed: %s", row["host"], exc)
            continue
        log.warning("external route %s %s", row["host"], "restored after an interrupted install" if why is None
                    else f"NOT restored: {why}")  # fmt: skip


def rollback(ctx: JobContext, app_id: str, host: str, exc: BaseException, takeover_id: int) -> Exception | None:
    """Undo a takeover after a failed install: remove the app (data stays), restore the route.

    Return the error the job should fail with, or ``None`` when the original exception should be re-raised as it is
    (a cancel whose rollback went through). The route is put back only once the app is gone, so no two things own the
    host; the whole block is shielded from a cancel or a daemon shutdown.
    """
    from stackhull.lifecycle.remove import remove_app

    rt = ctx.runtime
    again = f"hull app takeover-undo {app_id}"
    with ctx.shielded():
        row = rt.db.connection().execute("SELECT * FROM external_route_takeovers WHERE id = ?",
                                         (takeover_id,)).fetchone()
        try:
            remove_app(ctx, app_id)
        except Exception as err:
            ctx.log(f"warning: removing the half-installed {app_id} failed: {err}")
            return LifecycleError(f"{exc}; app {app_id} could not be removed ({err}); "
                                  f"external route {host} NOT restored ({again})")  # fmt: skip
        try:
            why = _restore(rt, row)
        except Exception as err:
            ctx.log(f"warning: restoring the external route {host} failed: {err}")
            return LifecycleError(f"{exc}; restoring external route {host} failed: {err} ({again})")
    if why is not None:
        ctx.log(f"warning: external route {host} not restored: {why}")
        return LifecycleError(f"{exc}; external route {host} NOT restored: {why} ({again})")
    ctx.log(f"external route {host} restored")
    if isinstance(exc, JobCancelled) or not isinstance(exc, Exception):
        return None
    return LifecycleError(f"{exc}; external route {host} restored")


def _held_by(rt: Any, app_id: str, row: Any) -> str | None:
    """Return why the saved route of ``row`` could not go back once ``app_id`` is gone, or ``None`` when it could."""
    host = row["host"]
    if external_routes.get_route(rt.db, host) is not None:
        return f"the host {host!r} is now held by the external route {host}; remove that first"
    return external_routes.restore_refusal(rt, _saved(row), leaving=app_id)


def _job_params(text: str | None) -> dict[str, Any]:
    """Return a job row's params; a row that cannot be read (written by an older release) names no app in them."""
    try:
        params = json.loads(text or "{}")
    except ValueError:
        return {}
    return params if isinstance(params, dict) else {}


def _busy(rt: Any, app_id: str, installed: Any) -> str | None:
    """Return the queued or running job an undo of ``app_id`` would wait for, as a refusal, or ``None``.

    The undo would run after that job on what it left: an undo queued during an install removes the app that was
    just installed. ``links.sync`` changes nothing the undo cares about and ends in seconds, so it does not count.
    """
    for job in rt.db.connection().execute(
            "SELECT kind, app_id, params_json FROM jobs WHERE status IN ('queued', 'running') AND kind != 'links.sync'"
            " ORDER BY id").fetchall():  # fmt: skip
        params = _job_params(job["params_json"])
        named = app_id in (job["app_id"], *(params.get(k) for k in ("app", "from", "to")))
        # an install of another app may bring this one in as a requirement
        if job["kind"] in ("app.install", "app.takeover_undo") and (
                named or (job["kind"] == "app.install" and app_id not in installed)):  # fmt: skip
            return f"an install or undo of {app_id} is queued or running; try again when it finishes"
        if named:
            return f"a job of {app_id} ({job['kind']}) is queued or running; try again when it finishes"
    return None


def _refusal(rt: Any, app_id: str, row: Any, installed: Any) -> str | None:
    """Return why an undo asked for now would fail or do harm, or ``None``: the state and the request share it."""
    if (why := _busy(rt, app_id, installed) or _held_by(rt, app_id, row)) is not None:
        return why
    if needed := removal_blockers(rt.registry, app_id, installed):  # the undo removes the app
        return f"{app_id} is required by: {', '.join(needed)}"
    return None


def undo_state(rt: Any, app_id: str) -> dict[str, Any]:
    """Return what the panel shows before it offers the undo; it reads only (no prune) and names no backend URL.

    ``undo_until`` is ``None`` for an app that is not installed: that row holds the only copy of the route, so it
    does not expire.
    """
    out: dict[str, Any] = {"app": app_id, "available": False, "host": None, "taken_at": None, "undo_until": None,
                           "refused_reason": None, "public": False}  # fmt: skip
    row, installed = open_takeover(rt, app_id), records.installed_apps(rt.db)
    if row is None or (app_id in installed and row["taken_at"] < _cutoff()):
        return out
    why = _refusal(rt, app_id, row, installed)
    until = datetime.fromisoformat(row["taken_at"]) + timedelta(days=KEEP_DAYS)
    return {**out, "available": why is None, "host": row["host"], "taken_at": row["taken_at"], "refused_reason": why,
            "public": _saved(row).auth != "sso",
            "undo_until": until.isoformat().replace("+00:00", "Z") if app_id in installed else None}  # fmt: skip


def _undoable(rt: Any, app_id: str) -> Any:
    prune(rt)
    row = open_takeover(rt, app_id)
    if row is None:
        raise LifecycleError(f"{app_id} has no route takeover to undo (none, undone already, or older than "
                             f"{KEEP_DAYS} days)")  # fmt: skip
    external_routes.log_invalid(_saved(row))
    return row


def check_request_undo(rt: Any, app_id: str) -> bool:
    """Raise ``LifecycleError`` when an undo of ``app_id`` must not be queued now (what ``undo_state`` reports).

    Return whether the app is installed: the job takes it as ``installed`` and refuses when that changed before it ran.
    """
    installed = records.installed_apps(rt.db)
    if why := _refusal(rt, app_id, _undoable(rt, app_id), installed):
        raise LifecycleError(why)
    return app_id in installed


def restores_public_route(rt: Any, app_id: str) -> bool:
    """Return whether an undo of ``app_id`` brings back a route served without the StackHull login."""
    row = open_takeover(rt, app_id)
    return row is not None and _saved(row).auth != "sso"


def check_undo(rt: Any, app_id: str) -> Any:
    """Return the open takeover row of ``app_id`` when its route can go back, else raise ``LifecycleError``.

    For the undo job itself: it holds the app's locks, and its own job row must not count as a busy app.
    """
    row = _undoable(rt, app_id)
    if why := _held_by(rt, app_id, row):
        raise LifecycleError(why)
    return row


def _undo_job(ctx: JobContext, p: dict[str, Any]) -> None:
    from stackhull.lifecycle import watchers  # watchers imports hookctx, which imports this
    from stackhull.lifecycle.edge import trigger_apply
    from stackhull.lifecycle.remove import remove_app

    rt = ctx.runtime
    before = set(records.installed_apps(rt.db))
    try:
        with ctx.locked(*_undo_locks(p, rt)):
            row = check_undo(rt, p["app"])
            now = p["app"] in records.installed_apps(rt.db)
            if p.get("installed", now) != now:  # a job queued between the request's check and this one
                raise LifecycleError(f"{p['app']} was {'installed' if now else 'removed'} after this undo was asked "
                                     f"for; nothing was changed, run the undo again if you still want it")  # fmt: skip
            with ctx.shielded():  # the app leaves and the route returns, or neither is left half done
                remove_app(ctx, p["app"])
                if (why := _restore(rt, row)) is not None:
                    raise LifecycleError(f"{p['app']} was removed, but external route {row['host']} was NOT restored: "
                                         f"{why}; fix that, then run the undo again")  # fmt: skip
    finally:  # the app is gone from the installed set: a watcher's tiles drop it once the locks are released
        with ctx.shielded():
            watchers.after_change(ctx, before)
    trigger_apply(rt)
    ctx.log(f"external route {row['host']} restored; {p['app']} removed, its config and data are kept")


def _undo_locks(p: dict[str, Any], rt: Any) -> list[str]:
    from stackhull.lifecycle.remove import _remove_locks

    return _remove_locks(p, rt)


register_kind("app.takeover_undo", _undo_job, locks=lambda p, rt: [])  # _undo_job locks
