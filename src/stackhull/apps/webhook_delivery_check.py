"""Doctor check ``apps.webhook_delivery``: qBittorrent's webhook sinks that are not being delivered to.

Notes
-----
A ``webhook-sink`` link is ``ok`` once qBittorrent's AutoRun script and its files are written; delivery happens later,
inside qBittorrent, and the script always exits 0. Two things make a sink silently miss its calls:

- a row in ``sinks.json`` without form fields (written by an older release): the script leaves it out, because curl
  would send a body-less GET the sink refuses. Its own link sync rewrites the row;
- a failed call: the script writes ``<epoch> <curl exit code>`` to ``webhook-delivery/<sink>.failed`` under
  qBittorrent's config dir and removes the file on the next success.

The check reads ``sinks.json`` and those files read-only. It never opens ``webhooks.env`` and prints no key, URL or
response body. A failure older than seven days, or a file for a sink that is no longer linked, is not reported.
"""

from __future__ import annotations

import json
import os
import re
import stat
import time
from pathlib import Path

from stackhull.apps.registry import RegistryError
from stackhull.core.checks import CheckContext, CheckResult, register_check
from stackhull.lifecycle import records
from stackhull.render.compose import config_dir

CHECK = "apps.webhook_delivery"
APP = "qbittorrent"
DELIVERY_DIR = "webhook-delivery"  # under the config mount (/config in the container); the script names it too
FRESH = 7 * 24 * 3600
_FAILED = re.compile(r"^([a-z][a-z0-9-]{0,31})\.failed$")
_LINE = re.compile(r"^(\d{1,12}) (\d{1,3})\s*$")
_MAX = 64  # bytes read from a failure file


def has_fields(row: dict) -> bool:
    """Whether a ``sinks.json`` row carries the form fields its request needs (rows from older releases have none)."""
    return isinstance(row.get("fields"), dict) and bool(row["fields"])


def _rows(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return []
    return [r for r in data if isinstance(r, dict) and isinstance(r.get("id"), str)] if isinstance(data, list) else []


def _read_small(path: Path) -> tuple[str, float] | None:
    """Return a regular file's first bytes and mtime; never follows a symlink."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        return os.read(fd, _MAX).decode("ascii", "replace"), st.st_mtime
    except OSError:
        return None
    finally:
        os.close(fd)


def failures(state_dir: Path, linked: set[str], now: float) -> list[dict]:
    """Return ``{"sink", "age_s", "exit"}`` for each linked sink whose last call failed within ``FRESH`` seconds."""
    try:  # an unreadable config dir (permissions) means nothing to report, never a crashed check
        if state_dir.is_symlink() or not state_dir.is_dir():
            return []
        names = sorted(os.listdir(state_dir))
    except OSError:
        return []
    out = []
    for name in names:  # looked up by listing the directory, never built from a stored value
        m = _FAILED.match(name)
        if m is None or m.group(1) not in linked:
            continue
        got = _read_small(state_dir / name)
        if got is None:
            continue
        text, mtime = got
        line = _LINE.match(text)
        when = float(line.group(1)) if line else mtime
        age = max(0, int(now - when))
        if age <= FRESH:
            out.append({"sink": m.group(1), "age_s": age, "exit": int(line.group(2)) if line else None})
    return out


def _age(seconds: int) -> str:
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    if seconds < 86400:
        return f"{seconds // 3600} h ago"
    return f"{seconds // 86400} d ago"


def check_webhook_delivery(ctx: CheckContext) -> CheckResult | None:
    """Warn for a sink row without form fields and for a sink whose last call failed in the past seven days."""
    if ctx.db is None or ctx.settings is None or ctx.registry is None or ctx.paths is None:
        return None
    app = records.get_app(ctx.db, APP)
    if app is None or not app.installed:
        return None
    rows = _rows(ctx.paths.stacks / APP / "files" / "sinks.json")
    if not rows:  # no sink linked: nothing to report
        return None
    legacy = sorted(r["id"] for r in rows if not has_fields(r))
    linked = {r["id"] for r in rows} - set(legacy)
    try:
        src = config_dir(ctx.registry.get(APP), ctx.settings.paths.config_root, app.options)
    except RegistryError:
        src = None
    failed = [] if src is None or not linked else failures(Path(src) / DELIVERY_DIR, linked, time.time())
    data = {"sinks": len(rows), "without_fields": legacy, "failed": failed}
    if not legacy and not failed:
        return CheckResult(CHECK, "ok", f"{len(rows)} webhook sink(s) linked to qBittorrent, no failed delivery seen",
                           data=data)  # fmt: skip
    parts = [f"sink {s} has no webhook fields and is not called" for s in legacy]
    parts += [f"the last call to {f['sink']} failed {_age(f['age_s'])}"
              + (f" (curl exit {f['exit']})" if f["exit"] is not None else "") for f in failed]  # fmt: skip
    hints = []
    if legacy:
        hints.append("sync the sink's link (the sink app's Connections tab); a sink app that declares no webhook "
                     "fields needs an update from its author")  # fmt: skip
    if failed:
        hints.append("check that the sink app is running and that its API key is current, then wait for the next "
                     "finished torrent")  # fmt: skip
    return CheckResult(CHECK, "warn", "; ".join(parts), "; ".join(hints), data)


register_check(CHECK, check_webhook_delivery, order=70, phases=["doctor"])
