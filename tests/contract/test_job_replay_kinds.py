"""The kinds a manager restart replays: a subset of the retriable kinds, all registered, none carrying a secret."""

from __future__ import annotations

import re
from datetime import UTC, datetime

import stackhull.api.app  # noqa: F401  (importing the app registers every job kind)
from stackhull.core import jobs

# kinds whose params or in-memory state carry secret material, or that exist to handle credentials
_SECRET_KINDS = frozenset({"credentials.verify", "system.setup"})
_SECRET_WORD = re.compile(r"secret|credential|password|passwd|token|key", re.IGNORECASE)


def test_replayed_kinds_are_retriable_and_registered():
    assert jobs.REQUEUE_KINDS <= jobs.RETRIABLE
    assert jobs.REQUEUE_KINDS <= set(jobs._KINDS), "a replayed kind nothing registers is a dead entry"


def test_no_replayed_kind_takes_a_secret():
    secret_kinds = {k for k in jobs._KINDS if k.startswith("secret.") or _SECRET_WORD.search(k)} | _SECRET_KINDS
    assert {"secret.rotate", "secret.reharvest"} <= secret_kinds  # the scan sees the kinds it guards against
    assert not jobs.REQUEUE_KINDS & secret_kinds


def test_a_masked_row_of_a_replayed_kind_is_never_replayed():
    """The stored params are a redacted copy: a mask means the row cannot carry what it needs to run again."""
    now = datetime.now(UTC)
    for kind in sorted(jobs.REQUEUE_KINDS):
        row = {"kind": kind, "actor": "system", "params_json": '{"name": "****"}', "created_at": now.isoformat()}
        assert jobs._replayable({**row, "params_json": '{"name": "web"}'}, now)
        assert not jobs._replayable(row, now)
        assert not jobs._replayable({**row, "params_json": '{"name": "web"}', "actor": "operator"}, now)
