"""The login limiter's global record: a short slow-down, cleared by one valid sign-in.

The per-address lock stays the normal guard. Once many addresses have failed, the global record
locks every non-loopback sign-in — the operator's included — but only up to its own ceiling, and
a successful sign-in clears it for everyone.
"""

from __future__ import annotations

import pytest
from _auth_helpers import freeze

from stackhull.core.auth import FIRST_LOCK, GLOBAL, PER_IP, LoginLimiter
from stackhull.core.db import Database


@pytest.fixture
def db(state_dir):
    d = Database(state_dir.db)
    d.migrate()
    yield d
    d.close()


def test_the_global_lock_expires_within_its_ceiling(monkeypatch):
    from stackhull.core.auth import GLOBAL_MAX_LOCK

    clock = freeze(monkeypatch)
    limiter = LoginLimiter()
    for i in range(GLOBAL * 2):  # one failure each: no address of its own reaches PER_IP
        limiter.fail(f"172.30.0.{i}")
    assert 0 < limiter.check("10.0.0.1") <= int(GLOBAL_MAX_LOCK) + 1
    clock.advance(seconds=GLOBAL_MAX_LOCK)
    assert limiter.check("10.0.0.1") == 0


def test_a_few_failures_lock_only_their_own_address(monkeypatch):
    freeze(monkeypatch)
    limiter = LoginLimiter()
    for _ in range(PER_IP):
        limiter.fail("192.168.1.9")
    assert limiter.check("192.168.1.9") == int(FIRST_LOCK) + 1
    assert limiter.check("10.0.0.1") == 0  # the global slow-down has not started


def test_a_success_clears_the_persisted_global_record(db, monkeypatch):
    freeze(monkeypatch)
    first = LoginLimiter(db)
    for i in range(GLOBAL):  # one failure each from GLOBAL addresses: only the global record locks
        first.fail(f"172.30.0.{i + 10}")
    assert first.check("10.0.0.1") == int(FIRST_LOCK) + 1

    first.success("127.0.0.1")
    assert "global" not in {r["key"] for r in db.connection().execute("SELECT key FROM login_limit")}
    assert LoginLimiter(db).check("10.0.0.1") == 0


def test_a_persisted_global_lock_is_clamped_to_the_ceiling(db, monkeypatch):
    """An hour-long global row written before the cap cannot survive a restart intact."""
    from stackhull.core.auth import GLOBAL_MAX_LOCK

    clock = freeze(monkeypatch)
    now = clock.now.timestamp()
    db.connection().execute(
        "INSERT INTO login_limit(key, fails, strikes, until, last_fail) "
        "VALUES ('global', '[]', 2, ?, ?)",
        (now + 3600.0, now),
    )
    assert 0 < LoginLimiter(db).check("10.0.0.1") <= int(GLOBAL_MAX_LOCK) + 1
