"""Wizarr hooks: the Plex server is set up in Wizarr's own wizard, so the media-server link is a checklist item.

Notes
-----
Expected, unverified (WP-38 proves them): Wizarr (``ghcr.io/wizarrrr/wizarr``) has no documented settings API
for the media server; its setup wizard stores the Plex server and token itself (LINKS section 8). Stackhull cannot
check that step, so the operator's "Done" tick on ``plex-setup`` is the answer (WP-83).
"""

from __future__ import annotations

from stackhull.lifecycle.hooks import ChecklistPending

ITEM = "plex-setup"


def link_media_server(ctx, provider):
    """``ok`` (nothing to write) once ``plex-setup`` is ticked done; until then, and after the tick is cleared, wait on it."""
    if ctx.checklist.done(ITEM):
        return []
    raise ChecklistPending(ITEM)


def unlink_media_server(ctx, provider):
    """Nothing to undo: the server lives in Wizarr's own settings."""
