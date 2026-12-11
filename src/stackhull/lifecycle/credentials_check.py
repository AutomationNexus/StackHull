"""Doctor check ``apps.credentials_in_use``: stored app passwords that are not the app's live one (WP-190).

Notes
-----
``secrets_index.in_use`` is 0 when StackHull knows the app kept its own login (an app adopted from v1 that never
took the generated value, or a hook that found another login set). The panel then shows the stored value as
"not the app's current password"; this check names those apps (names only, never a value) so the operator
records the real one with "Use as current value" or lets StackHull set one with "Rotate". Unknown states are counted
in ``data`` but do not warn: StackHull never claims either way without evidence. ``cs credentials verify`` (WP-192)
turns either into a known state with one login per stored value; the hint names it. Read-only.
"""

from __future__ import annotations

from stackhull.core.checks import CheckContext, CheckResult, register_check
from stackhull.lifecycle import records

CHECK = "apps.credentials_in_use"
_SQL = "SELECT name, in_use FROM secrets_index WHERE kind = 'password' AND (in_use = 0 OR in_use IS NULL)"


def check_credentials_in_use(ctx: CheckContext) -> CheckResult | None:
    """Warn when an installed app has a stored password that is known not to be in use."""
    if ctx.db is None:
        return None
    installed = set(records.installed_apps(ctx.db))
    if not installed:
        return None
    stale: set[str] = set()
    unknown: set[str] = set()
    for name, in_use in ctx.db.connection().execute(_SQL):
        app = str(name).partition(".")[0]
        if app in installed:
            (stale if in_use == 0 else unknown).add(app)
    data = {"apps": sorted(stale), "unknown": sorted(unknown - stale)}
    if not stale:
        hint = "run cs credentials verify to check the unconfirmed ones" if data["unknown"] else None
        return CheckResult(CHECK, "ok", "every stored app password is in use or not yet confirmed", hint, data)
    return CheckResult(
        CHECK, "warn", f"stored password not in use by: {', '.join(sorted(stale))}",
        "run cs credentials verify <app> to re-check it against the running app; if the app kept the password "
        "it had before, enter it with Use as current value (cs credentials set <app> <name> --current) "
        "or Rotate to let StackHull set a new one", data,
    )  # fmt: skip


register_check(CHECK, check_credentials_in_use, order=66, phases=["doctor"])
