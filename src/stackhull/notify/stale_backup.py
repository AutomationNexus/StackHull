"""One message when backups go stale: the panel's ``backup.stale`` item, sent once each time it appears.

A set that fails sends ``backup_failed``; a schedule that never starts a set, or a set that never ends, sends
nothing. The hourly sweep therefore looks at the same item the panel shows.

The message counts as sent only once a channel has delivered it. Until then it goes out again: after an attempt
that failed for good, was dropped by the rate limit or was lost in a restart, one day after that attempt and at
most ``MAX_SENDS`` times; when no channel wanted it, at the next check, because nothing was sent. What was
delivered is stored, so a restart does not repeat it, and forgotten only when the backups are good again.
"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import Any

from stackhull.core import runtime_state
from stackhull.lifecycle import attention
from stackhull.notify import dispatch, emit

log = logging.getLogger(__name__)

EVENT = "backup_stale"
# {"at": time of the last attempt or None, "sends": attempts, "delivered": bool} of the present occurrence
SENT_KEY = "notify.backup_stale"
SEND_EVERY = timedelta(days=1)  # far longer than the dispatcher's own tries for one attempt (about 2.6 hours)
MAX_SENDS = 14  # two weeks for a repaired channel to still get it, but never an endless repeat to a dead one
_UNSETTLED = ("failed", "incomplete")
_state = threading.Lock()  # the dispatcher's thread reports outcomes while a check runs


def _settled(rt: Any) -> bool:
    """Return whether the item is gone for good: a set that is still being written has not solved anything yet."""
    if rt.settings.backups.schedule is None:
        return True
    row = rt.db.connection().execute("SELECT status FROM backups WHERE scope = 'all' ORDER BY ts DESC LIMIT 1").fetchone()
    return row is None or row["status"] not in _UNSETTLED


def _load(rt: Any) -> dict[str, Any] | None:
    sent = runtime_state.get(rt.db, SENT_KEY)
    return sent if isinstance(sent, dict) else None


def _due(sent: dict[str, Any], now: datetime) -> bool:
    if sent["delivered"] or sent["sends"] >= MAX_SENDS:
        return False
    # abs: after a clock that ran ahead was set back, the last attempt lies in the future
    return sent["at"] is None or abs(now - datetime.fromisoformat(sent["at"])) >= SEND_EVERY


def check(rt: Any, now: datetime | None = None) -> bool:
    """Queue ``backup_stale`` when the item is there and no channel has delivered it yet; return whether it did."""
    now = now or datetime.now(UTC)
    stale = bool(attention.backup_stale(rt, now))
    with _state:
        sent = _load(rt)
        if not stale:
            if sent is not None and _settled(rt):
                runtime_state.delete(rt.db, SENT_KEY)
            return False
        sent = sent or {"at": None, "sends": 0, "delivered": False}
        if not _due(sent, now) or not dispatch.running(rt):  # without a dispatcher nothing could arrive
            return False
        stamp = now.isoformat(timespec="seconds")
        # Saved before the message is queued: its outcome may come at once.
        runtime_state.put(rt.db, SENT_KEY, {"at": stamp, "sends": sent["sends"] + 1, "delivered": False})
    emit(EVENT, since=stamp)
    return True


def _outcome(rt: Any, data: dict[str, Any], outcome: str) -> None:
    """Settle one attempt; runs on the dispatcher's thread. A failed one stays as it is: the next is a day later."""
    with _state:
        sent = _load(rt)
        if sent is None or sent["at"] != data.get("since"):
            return  # that occurrence is over
        if outcome == "delivered":
            runtime_state.put(rt.db, SENT_KEY, {**sent, "delivered": True})
        elif outcome == "unwanted":  # no channel took part, so it was no attempt
            runtime_state.put(rt.db, SENT_KEY, {**sent, "at": None, "sends": sent["sends"] - 1})


dispatch.OUTCOMES[EVENT] = _outcome
