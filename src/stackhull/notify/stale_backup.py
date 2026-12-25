"""One message when backups go stale: the panel's ``backup.stale`` item, sent once each time it appears.

A set that fails sends ``backup_failed``; a schedule that never starts a set, or a set that never ends, sends
nothing. The hourly sweep therefore looks at the same item the panel shows. What was sent is stored, so a
restart does not repeat it, and it is forgotten only when the backups are good again.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from stackhull.core import runtime_state
from stackhull.lifecycle import attention
from stackhull.notify import emit

log = logging.getLogger(__name__)

SENT_KEY = "notify.backup_stale"  # the time of the message about the present occurrence
_UNSETTLED = ("failed", "incomplete")


def _settled(rt: Any) -> bool:
    """Return whether the item is gone for good: a set that is still being written has not solved anything yet."""
    if rt.settings.backups.schedule is None:
        return True
    row = rt.db.connection().execute("SELECT status FROM backups WHERE scope = 'all' ORDER BY ts DESC LIMIT 1").fetchone()
    return row is None or row["status"] not in _UNSETTLED


def check(rt: Any, now: datetime | None = None) -> bool:
    """Send ``backup_stale`` when the item is new; return whether it was sent."""
    now = now or datetime.now(UTC)
    stale = bool(attention.backup_stale(rt, now))
    sent = runtime_state.get(rt.db, SENT_KEY)
    if stale and sent is None:
        stamp = now.isoformat(timespec="seconds")
        emit("backup_stale", since=stamp)
        runtime_state.put(rt.db, SENT_KEY, stamp)
        return True
    if not stale and sent is not None and _settled(rt):
        runtime_state.delete(rt.db, SENT_KEY)
    return False
