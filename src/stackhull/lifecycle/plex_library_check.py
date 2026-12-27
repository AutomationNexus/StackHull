"""Doctor check ``apps.plex_library``: Plex could not switch its library protection on (or back off).

Notes
-----
While Plex has the virtual media folder, its ``configure`` hook turns off the automatic trash emptying and the media
deletion, and puts the operator's values back afterwards. A failure there never fails the deploy, so it has to
show here: the newest ``hook.plex.library_protection`` activity row says how the last change went. Read-only: Plex
itself is not asked.
"""

from __future__ import annotations

from stackhull.core import activity
from stackhull.core.checks import CheckContext, CheckResult, register_check
from stackhull.lifecycle import records

CHECK = "apps.plex_library"
APP = "plex"


def check_plex_library(ctx: CheckContext) -> CheckResult | None:
    """Warn while the last attempt failed; silent without one."""
    if ctx.db is None:
        return None
    app = records.get_app(ctx.db, APP)
    last = activity.list_recent(ctx.db, 1, action="hook.plex.library_protection", target=APP)
    if app is None or not app.installed or not last:
        return None
    if last[0].detail.get("ok") is not False:
        return CheckResult(CHECK, "ok", "Plex's library protection follows the virtual media folder")
    return CheckResult(
        CHECK, "warn", "Plex's automatic trash emptying and media deletion could not be set for the virtual media "
        f"folder ({last[0].detail.get('error') or 'unknown error'})",
        "set both by hand in Plex, Settings, Library. While Plex has the virtual media folder they must be off, or a "
        "streaming mount that is away can empty a library. When an app is linked to Plex, `hull links sync plex` tries "
        "again; so does the next update of Plex",
    )  # fmt: skip


register_check(CHECK, check_plex_library, order=63, phases=["doctor"])
