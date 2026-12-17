"""A hub pulls each enabled spoke's recent log lines into its own Loki.

Notes
-----
The pull model is deliberate: a hub sends one bounded GET to a spoke's ``/api/federation/logs``
with that site's stored bearer, and a spoke never connects outward. Each site keeps a cursor in
``federation_cursors``; the cursor advances only after the page reached the hub's own Loki, so a
failed push replays the same page next run. A dead site is logged by id and skipped: it cannot hold
up the others. Nothing runs off a hub, and a hub without Loki installed is a no-op the doctor warns
about.

The page is read through the same application bridge a hook uses (``build_context`` -> ``ctx.http``)
and pushed to the hub's Loki with its push API, preserving the spoke's stream labels and adding
``site`` and ``federation_source``. No container environment ever travels: the spoke route exports
only the labels Alloy attached and a capped line of text.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from stackhull.core.db import now_iso
from stackhull.lifecycle import records

log = logging.getLogger(__name__)

KIND = "federation.logs"
APP = "loki"
PUSH_PATH = "/loki/api/v1/push"
PAGE_LIMIT = 2000  # entries per site per run: bounded work even when a site has a large backlog
EVERY_S = 300  # a hub pulls every five minutes
JITTER_S = 15
PUSH_TIMEOUT_S = 30.0
# A spoke's clock may trail ours, so each window ends slightly in the past: a line stamped just
# before "now" is not skipped, and the overlap replays a few lines rather than losing them.
OVERLAP_S = 30
SOURCE_LABEL = "spoke"
_PREFIX = "federation-"  # the secret store name of one site's bearer


def _fetch(site: Any, token: str, since: str, until: str, limit: int) -> dict[str, Any]:
    """Read one bounded page from a site; the router owns the redirect policy and the bearer header."""
    from stackhull.api.routers.federation import fetch_site_logs  # lazy: keeps the import graph one-way

    return fetch_site_logs(site.target, token, since, until, limit)


def _cursor(rt: Any, site_id: str) -> str | None:
    """Return a site's stored cursor, or ``None`` before its first successful pull."""
    row = rt.db.connection().execute(
        "SELECT since FROM federation_cursors WHERE site = ?", (site_id,)
    ).fetchone()
    return str(row["since"]) if row is not None else None


def _advance(rt: Any, site_id: str, since: str) -> None:
    """Store a site's new cursor; only ever called after its page was pushed successfully."""
    with rt.db.transaction() as conn:
        conn.execute(
            "INSERT INTO federation_cursors (site, since, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(site) DO UPDATE SET since = excluded.since, updated_at = excluded.updated_at",
            (site_id, since, now_iso()),
        )


def _prune(rt: Any, keep: set[str]) -> None:
    """Drop cursors for sites removed from the roster; a removed site must not leave a row forever."""
    rows = rt.db.connection().execute("SELECT site FROM federation_cursors").fetchall()
    gone = [str(row["site"]) for row in rows if str(row["site"]) not in keep]
    if not gone:
        return
    with rt.db.transaction() as conn:
        for site_id in gone:
            conn.execute("DELETE FROM federation_cursors WHERE site = ?", (site_id,))


def _start(rt: Any, site_id: str) -> str:
    """Return the cursor to query from: the stored one, else the start of the last interval."""
    return _cursor(rt, site_id) or _iso(datetime.now(UTC) - timedelta(seconds=EVERY_S))


def _iso(moment: datetime) -> str:
    """ISO-8601 with microseconds and a trailing ``Z`` (the spoke route's ``next_since`` shape)."""
    return moment.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _payload(site_id: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group a page's items into Loki push streams, preserving labels and adding the site's own."""
    groups: dict[tuple[tuple[str, str], ...], dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        stamp, line = item.get("ts"), item.get("line")
        if stamp is None or line is None:
            continue
        labels = {str(k): str(v) for k, v in (item.get("stream") or {}).items()}
        labels["site"] = site_id
        labels["federation_source"] = SOURCE_LABEL
        key = tuple(sorted(labels.items()))
        stream = groups.get(key)
        if stream is None:
            stream = groups[key] = {"stream": dict(key), "values": []}
        stream["values"].append([str(stamp), str(line)])
    for stream in groups.values():
        stream["values"].sort(key=lambda entry: int(entry[0]) if entry[0].isdigit() else 0)
    return list(groups.values())


def _push(jctx: Any, site_id: str, items: list[dict[str, Any]]) -> None:
    """Push one page into the hub's own Loki; an empty page is a successful no-op."""
    streams = _payload(site_id, items)
    if not streams:
        return
    from stackhull.lifecycle.hookctx import build_context  # hookctx imports the lifecycle tree

    ctx = build_context(jctx, APP, mode="reconcile")
    ctx.arm(PUSH_TIMEOUT_S)
    ctx.http.cap = PUSH_TIMEOUT_S
    try:
        response = ctx.http.post(PUSH_PATH, json={"streams": streams})
        if not 200 <= response.status < 300:
            raise OSError(f"loki push answered {response.status}")
    finally:
        ctx.revoke()


def run(jctx: Any, _params: dict[str, Any] | None = None) -> bool:
    """Pull every enabled site's next page into the hub's Loki; return whether any cursor advanced."""
    # 2.0 stopgap: the hub no longer lists sites (spokes push their logs) and migration 2222 dropped the cursor
    # table, so the pull has nothing to do; this module and its job go in a later slice.
    if not getattr(jctx.runtime.settings.federation, "sites", ()):
        return False
    rt = jctx.runtime
    fed = rt.settings.federation
    if fed.role != "hub" or APP not in records.installed_apps(rt.db):
        return False
    changed = False
    for site in getattr(fed, "sites", ()):  # 2.0 stopgap: the setting is gone, read as empty until this module goes
        if not site.enabled:
            continue
        jctx.check_cancel()
        try:
            if not rt.secrets.exists(f"{_PREFIX}{site.id}"):
                jctx.log(f"{site.id}: no token; logs not collected")
                continue
            token = rt.secrets.get(f"{_PREFIX}{site.id}").reveal()
            since = _start(rt, site.id)
            until = _iso(datetime.now(UTC) - timedelta(seconds=OVERLAP_S))
            page = _fetch(site, token, since, until, PAGE_LIMIT)
            items = page.get("items") if isinstance(page, dict) else None
            items = items if isinstance(items, list) else []
            _push(jctx, site.id, items)
            next_since = page.get("next_since") if isinstance(page, dict) else None
            if isinstance(next_since, str) and next_since and next_since != since:
                _advance(rt, site.id, next_since)
                changed = True
            jctx.log(f"{site.id}: {len(items)} line(s) collected")
        except Exception as exc:  # one dead or malformed site never blocks the rest
            log.warning("federation logs for %s failed: %s", site.id, type(exc).__name__)
            jctx.log(f"{site.id}: logs not collected ({type(exc).__name__})")
    if changed:
        jctx.mark_acted()  # a quiet-capable trace of a real collection, never the token or a line
    _prune(rt, {site.id for site in getattr(fed, "sites", ())})
    return changed


def _trigger(settings: Any) -> Any:
    """Every five minutes on a hub; ``None`` disables the schedule everywhere else."""
    from stackhull.core.scheduler import Interval

    if getattr(getattr(settings, "federation", None), "role", "off") != "hub":
        return None
    return Interval(seconds=EVERY_S, jitter=JITTER_S)


def submit(rt: Any) -> int | None:
    """Queue one pull unless this host cannot use it; ``None`` when nothing was queued."""
    if rt.settings.federation.role != "hub" or APP not in records.installed_apps(rt.db):
        return None
    from stackhull.core.jobs import JobConflict

    try:
        return rt.runner.submit(KIND, {}, actor="scheduler")
    except JobConflict:  # a pull is already queued or running; it covers this tick
        return None


def register_schedule(scheduler: Any) -> None:
    """Schedule the five-minute pull on a hub; the job itself no-ops elsewhere."""
    scheduler.register(KIND, _trigger, submit)


from stackhull.core.jobs import register_kind  # noqa: E402  (after the handler, like sibling modules)

# The hub's own Loki is the only writer target: the runner takes ``app:loki`` for the whole run, so
# a redeploy or another agent of Loki cannot race the push.
register_kind(KIND, run, locks=lambda params, rt: [f"app:{APP}"], single_flight=True)
