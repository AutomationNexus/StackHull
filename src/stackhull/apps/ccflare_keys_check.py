"""Doctor check ``apps.ccflare_api_keys``: better-ccflare exposed on the domain with no active API key (WP-239).

Notes
-----
``/v1`` bypasses Stackhull SSO (``auth.bypass_paths``) because API clients cannot log in through it; better-ccflare's own
``btr-`` keys protect it, and with no active key it accepts every request. The check opens the app's SQLite file
read-only (``mode=ro``), counts ``api_keys`` rows with ``is_active`` set (upstream's column, default 1) and never reads
or prints a key value. A missing file, table or column is ``ok``: the check cannot tell, so it does not warn.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from stackhull.apps.registry import RegistryError
from stackhull.core.checks import CheckContext, CheckResult, register_check
from stackhull.lifecycle import records
from stackhull.render.compose import config_dir

CHECK = "apps.ccflare_api_keys"
APP = "better-ccflare"
DB_NAME = "better-ccflare.db"


def active_keys(db_file: Path) -> int | None:
    """Return the number of active API keys, or ``None`` when the file, table or column is not readable."""
    if not db_file.is_file():
        return None
    try:
        conn = sqlite3.connect(f"{db_file.resolve().as_uri()}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error:
        return None
    try:
        row = conn.execute("SELECT COUNT(*) FROM api_keys WHERE is_active = 1").fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    return int(row[0])


def check_ccflare_api_keys(ctx: CheckContext) -> CheckResult | None:
    """Warn when an installed, domain-exposed better-ccflare has zero active API keys."""
    if ctx.db is None or ctx.settings is None or ctx.registry is None:
        return None
    app = records.get_app(ctx.db, APP)
    if app is None or not app.installed or app.exposure != "domain":
        return None
    try:
        src = config_dir(ctx.registry.get(APP), ctx.settings.paths.config_root, app.options)
    except RegistryError:
        return None
    count = None if src is None else active_keys(Path(src) / DB_NAME)
    if count is None:
        return CheckResult(CHECK, "ok", "better-ccflare's API keys could not be read (no database or table yet)")
    if count == 0:
        return CheckResult(
            CHECK, "warn", "better-ccflare is on the domain and has no active API key, so /v1 accepts anyone who reaches it",
            "create an API key in its dashboard (Settings, API keys), then point clients at it", {"active_keys": 0},
        )  # fmt: skip
    return CheckResult(CHECK, "ok", f"better-ccflare has {count} active API key(s)", None, {"active_keys": count})


register_check(CHECK, check_ccflare_api_keys, order=68, phases=["doctor"])
