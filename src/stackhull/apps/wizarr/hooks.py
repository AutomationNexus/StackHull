"""Wizarr hooks: the Plex server is set up in Wizarr's own wizard, so the media-server link is a checklist item.

Notes
-----
Expected, unverified (not yet proven): Wizarr (``ghcr.io/wizarrrr/wizarr``) has no documented settings API
for the media server; its setup wizard stores the Plex server and token itself. StackHull cannot
check that step, so the operator's "Done" tick on ``plex-setup`` is the answer.
"""

from __future__ import annotations

import re

from stackhull.lifecycle.hooks import ChecklistPending

ITEM = "plex-setup"
# where /setup/ sends an anonymous visitor once the first admin exists: up to 2026.12.1 the settings or the dashboard,
# from 2026.12.2 the sign-in page
SETUP_CLOSED = ("/settings/", "/admin", "/login")


def setup_check(ctx):
    """Return "on" once the first admin exists, "off" while ``/setup/`` still offers to make one, else "unknown"."""
    r = ctx.http.get("/setup/")
    if r.status == 200:
        return "off"
    target = re.split(r"[?#]", r.headers.get("location", ""), maxsplit=1)[0]
    if "://" in target:  # an absolute address: only its path counts
        target = "/" + target.partition("://")[2].partition("/")[2]
    return "on" if r.status in (301, 302, 303) and target in SETUP_CLOSED else "unknown"


def link_media_server(ctx, provider):
    """``ok`` (nothing to write) once ``plex-setup`` is ticked done; until then, and after the tick is cleared, wait on it."""
    if ctx.checklist.done(ITEM):
        return []
    raise ChecklistPending(ITEM)


def unlink_media_server(ctx, provider):
    """Nothing to undo: the server lives in Wizarr's own settings."""
