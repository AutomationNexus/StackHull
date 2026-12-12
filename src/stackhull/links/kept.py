"""A link row kept after its consumer's unlink left entries behind: how its message is written and recognised.

A provider removed, or switched away from, while the consumer's ``unlink_<cap>`` fails leaves a row in ``error``
whose message names the entries that stay in the consumer (``reconcile._keep_unlinked_row``); so does a row the
manifests no longer declare (``reconcile._prune``). Such a row is a report, not an intent: it never wins a
``cardinality: one`` slot over another row, joins the consumer to no provider network and gives its hooks no view
of that provider. Setting it ``off`` retries the unlink; ``manual`` accepts the leftovers.

Pure: the stack-network planner and the hook context read it, so it imports nothing of the reconciler.
"""

from __future__ import annotations

from typing import Any

MARK = "the entries it created stay in "
ADVICE = "set the link to off (this retries the unlink and clears the error) or to manual"
SQL = "(mode != 'off' AND status = 'error' AND instr(COALESCE(last_error, ''), ?) > 0)"  # is_kept in SQL; bind MARK


def text(consumer: str, *, can_unlink: bool = True) -> str:
    """Return the sentence a kept row ends with: where the entries are and how to clear the row.

    ``can_unlink`` is False when the consumer ships no ``unlink_<cap>`` hook: off can never remove the entries then,
    so only manual is offered.
    """
    if can_unlink:
        return f"{MARK}{consumer}: {ADVICE}"
    return f"{MARK}{consumer}: set the link to manual ({consumer} has no unlink step, so off cannot remove them)"


def _get(row: Any, key: str) -> Any:
    try:
        return row[key]
    except (KeyError, IndexError):  # a dict without the column / a ``sqlite3.Row`` without it
        return None


def is_kept(row: Any) -> bool:
    """Return True for a row kept only to report the entries its failed unlink left in the consumer."""
    return (_get(row, "mode") != "off" and _get(row, "status") == "error"
            and MARK in str(_get(row, "last_error") or ""))  # fmt: skip
