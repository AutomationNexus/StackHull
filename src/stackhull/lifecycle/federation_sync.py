"""A hub's Prometheus scrapes every enabled spoke: ``scrape/federation-<site id>.yml`` plus its credential.

Notes
-----
Federation is a settings group, not an app, so no ``link_metrics`` hook can write these scrape files. This module
writes the same two files that hook writes (credential first, as ``link_metrics`` does), straight into Prometheus's
``stack`` files root through a Prometheus hook context. Each site's token lives in ``secrets/federation-<site id>``;
its only copy outside ``secrets/`` is ``scrape/federation-<site id>.cred`` (0640). The scrape file names that file
and never holds the value.

Only a hub writes anything: any other role, and a hub's disabled, tokenless or removed site, has both files removed,
so a stale credential is never left. Prometheus has no reload endpoint: it restarts only when a file changed.
"""

from __future__ import annotations

import logging
import re
from contextlib import ExitStack
from typing import Any

import stackhull.links.observe as obs
from stackhull.core import locks
from stackhull.lifecycle import records

log = logging.getLogger(__name__)

APP = "prometheus"
PATH = "/api/federation/metrics"
PREFIX = "federation-"  # the secret name and file stem of a site: ``federation-<site id>``
LOCK_WAIT_S = 5.0  # how long the sync waits for ``app:prometheus``; busy or out of order skips (the next sync repairs)
_FILE = re.compile(r"federation-([a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?)\.(?:yml|cred)")


def _site_ids(rt: Any) -> set[str]:
    """Return the site ids that have a scrape or credential file in Prometheus's files root."""
    scrape = rt.paths.stacks / APP / "files" / "scrape"
    if not scrape.is_dir():
        return set()
    ids = set()
    for path in scrape.iterdir():
        if (match := _FILE.fullmatch(path.name)) and path.is_file() and not path.is_symlink():
            ids.add(match.group(1))
    return ids


def _remove_site(ctx: Any, site_id: str) -> bool:
    """Remove a site's scrape file (it names the credential) and its credential; return whether either existed."""
    gone = ctx.files.remove("stack", obs.federation_scrape_file(site_id))
    return ctx.files.remove("stack", obs.federation_cred_file(site_id)) or gone


def _remove_all(rt: Any, ctx: Any) -> bool:
    """Remove every federation scrape file and credential; return whether anything was there."""
    gone = False
    for site_id in _site_ids(rt):
        gone = _remove_site(ctx, site_id) or gone
    return gone


def _remove_files(rt: Any) -> bool:
    """Remove the same two files without a context (Prometheus is gone); a plain unlink, never a symlink.

    The names are also dropped from the stack's ``.hook-files`` list, the bookkeeping ``ctx.files.remove``
    would have updated, so a later render does not remember files that no longer exist.
    """
    scrape = rt.paths.stacks / APP / "files" / "scrape"
    gone = False
    names = []
    for pattern in ("federation-*.yml", "federation-*.cred"):
        for target in scrape.glob(pattern):
            if target.is_file() and not target.is_symlink():
                target.unlink()
                gone = True
                names.append(f"scrape/{target.name}")
    if gone:
        from stackhull.core.atomic import atomic_write

        side = rt.paths.stacks / APP / ".hook-files"
        try:
            have = set(side.read_text(encoding="utf-8").splitlines())
        except FileNotFoundError:
            have = set()
        left = have - set(names)
        if left != have:
            atomic_write(side, ("\n".join(sorted(left)) + "\n" if left else "").encode(), 0o600)
    return gone


def sync_federation(rt: Any, ctx: Any) -> bool:
    """Write every enabled hub site's scrape file and credential; return whether a file changed."""
    fed = rt.settings.federation
    if fed.role != "hub":
        changed = _remove_all(rt, ctx)
        if changed:
            obs.restart_if_running(ctx)
        return changed
    changed, keep = False, set()
    for site in getattr(fed, "sites", ()):  # 2.0 stopgap: the setting is gone, read as empty until this module goes
        keep.add(site.id)
        if not site.enabled:
            changed = _remove_site(ctx, site.id) or changed
            continue
        try:
            value = rt.secrets.get(f"{PREFIX}{site.id}").reveal()
            obs.credential(value)
            text = obs.federation_scrape(site.id, site.target, PATH, getattr(fed, "scrape_interval_s", 60))
            changed = ctx.files.write("stack", obs.federation_cred_file(site.id), value, secret=True) or changed
            changed = ctx.files.write("stack", obs.federation_scrape_file(site.id), text) or changed
        except (OSError, ValueError, KeyError) as exc:  # the message never carries the value; one site never stops the rest
            log.warning("federation scrape not written for %s: %s", site.id, type(exc).__name__)
            changed = _remove_site(ctx, site.id) or changed
    for site_id in _site_ids(rt) - keep:  # a site taken off the hub's list
        changed = _remove_site(ctx, site_id) or changed
    if changed:
        obs.restart_if_running(ctx)
    return changed


def run(jctx: Any) -> bool:
    """Sync the fleet's scrape files under ``app:prometheus`` (kept when held, else taken, bounded); busy skips."""
    rt = jctx.runtime
    app = f"app:{APP}"
    if app in locks.held():
        return _run_locked(jctx)
    stack = ExitStack()
    try:
        stack.enter_context(locks.acquire(app, timeout=LOCK_WAIT_S, owner="links.federation_sync", paths=rt.paths))
    except (locks.LockBusy, locks.LockOrderError) as exc:
        log.info("federation scrape not synced now (%s); the next links sync repairs it", exc)
        if callable(line := getattr(jctx, "log", None)):
            line(f"federation scrape skipped: {app} is busy or out of order; the next links sync repairs it")
        return False
    with stack:
        return _run_locked(jctx)


def _run_locked(jctx: Any) -> bool:
    """Sync the fleet's scrape files when Prometheus is installed; remove them (and build no context) when it is not."""
    from stackhull.lifecycle.hookctx import build_context  # hookctx imports the link tree

    rt = jctx.runtime
    if APP not in records.installed_apps(rt.db):
        return _remove_files(rt)
    ctx = build_context(jctx, APP, mode="reconcile")
    ctx.arm(60.0)  # the clock docker.restart reads; an unarmed context has no deadline
    try:
        return sync_federation(rt, ctx)
    finally:
        ctx.revoke()
