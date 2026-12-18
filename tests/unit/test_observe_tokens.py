"""Push tokens of observe agents: show once, hash only, immediate revoke, overlapping rotation, fail-closed auth."""

from __future__ import annotations

import hashlib
import hmac

import pytest

from stackhull.core.db import Database
from stackhull.observe import auth, tokens


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "hull.db")
    d.migrate()
    yield d
    d.close()


def _header(minted: tokens.MintedToken) -> str:
    return f"Bearer {minted.token}"


def _stored_rows(db: Database) -> list[tuple]:
    return db.connection().execute("SELECT * FROM observe_agent_tokens").fetchall()


def test_mint_shows_the_token_once_and_stores_only_its_hash(db):
    minted = tokens.mint(db, "pve-a")
    assert minted.token.startswith(tokens.TOKEN_PREFIX) and len(minted.token) > 40
    assert minted.token not in repr(minted)
    rows = _stored_rows(db)
    assert len(rows) == 1
    flat = " ".join(str(v) for v in rows[0])
    assert minted.token not in flat
    assert hashlib.sha256(minted.token.encode()).hexdigest() in flat
    listed = tokens.list_tokens(db, "pve-a")
    assert [(t.id, t.agent_id, t.live) for t in listed] == [(minted.id, "pve-a", True)]
    assert minted.token not in repr(listed) and tokens.digest(minted.token) not in repr(listed)


def test_each_mint_is_a_new_random_token(db):
    a, b = tokens.mint(db, "pve-a"), tokens.mint(db, "pve-a")
    assert a.token != b.token and a.id != b.id


def test_rotation_overlaps_then_revoke_is_immediate(db):
    old = tokens.mint(db, "pve-a")
    new = tokens.mint(db, "pve-a")
    assert auth.resolve(db, _header(old), ["pve-a"]) == "pve-a"
    assert auth.resolve(db, _header(new), ["pve-a"]) == "pve-a"
    assert tokens.revoke(db, old.id) is True
    assert auth.resolve(db, _header(old), ["pve-a"]) is None
    assert auth.resolve(db, _header(new), ["pve-a"]) == "pve-a"
    assert tokens.revoke(db, old.id) is False  # already revoked
    assert [t.live for t in tokens.list_tokens(db, "pve-a")] == [False, True]
    assert [t.id for t in tokens.list_tokens(db, "pve-a", include_revoked=False)] == [new.id]


def test_revoke_seen_by_another_connection_at_once(db, tmp_path):
    minted = tokens.mint(db, "pve-a")
    other = Database(tmp_path / "hull.db")  # another process's view, as the CLI next to the daemon
    try:
        assert auth.resolve(other, _header(minted), ["pve-a"]) == "pve-a"
        tokens.revoke(db, minted.id)
        assert auth.resolve(other, _header(minted), ["pve-a"]) is None
    finally:
        other.close()


def test_revoke_scoped_to_an_agent_and_revoke_agent(db):
    a, b = tokens.mint(db, "pve-a"), tokens.mint(db, "site-b")
    assert tokens.revoke(db, b.id, agent_id="pve-a") is False
    assert auth.resolve(db, _header(b), ["pve-a", "site-b"]) == "site-b"
    tokens.mint(db, "pve-a")
    assert tokens.revoke_agent(db, "pve-a") == 2
    assert auth.resolve(db, _header(a), ["pve-a", "site-b"]) is None
    assert tokens.has_live(db)


def test_live_tokens_per_agent_are_bounded(db):
    for _ in range(tokens.LIVE_TOKENS_MAX):
        tokens.mint(db, "pve-a")
    with pytest.raises(tokens.TooManyTokens) as err:
        tokens.mint(db, "pve-a")
    assert tokens.TOKEN_PREFIX not in str(err.value)
    assert len(tokens.list_tokens(db, "pve-a")) == tokens.LIVE_TOKENS_MAX  # the refused mint stored nothing
    tokens.revoke(db, tokens.list_tokens(db, "pve-a")[0].id)
    tokens.mint(db, "pve-a")


@pytest.mark.parametrize("header", [
    None, "", "Bearer", "Bearer ", "Basic abc", "Token abc", "Bearer a b", "Bearer abc\x00",
    "Bearer caf\u00e9", "Bearer " + "x" * (tokens.TOKEN_MAX_LEN + 1),
])  # fmt: skip
def test_bearer_refuses_malformed_headers(header):
    assert auth.bearer(header) is None


def test_bearer_scheme_is_case_insensitive():
    assert auth.bearer("bearer abc") == "abc" and auth.bearer("  BEARER   abc  ") == "abc"


def test_auth_fails_closed(db):
    assert not tokens.has_live(db)
    assert auth.resolve(db, "Bearer hullpush_unknown", ["pve-a"]) is None  # no tokens at all
    minted = tokens.mint(db, "pve-a")
    assert tokens.has_live(db)
    assert auth.resolve(db, _header(minted), []) is None  # no agents registered
    assert auth.resolve(db, _header(minted), ["site-b"]) is None  # its agent was removed
    assert auth.resolve(db, "Bearer hullpush_unknown", ["pve-a"]) is None  # unknown token
    assert auth.resolve(db, _header(minted)[:-1], ["pve-a"]) is None  # one character short
    assert auth.resolve(db, None, ["pve-a"]) is None
    assert auth.resolve(db, _header(minted), ("pve-a",)) == "pve-a"


def test_auth_compares_every_live_digest_in_constant_time(db, monkeypatch):
    minted = [tokens.mint(db, f"agent-{i}") for i in range(4)]
    calls: list[int] = []
    real = hmac.compare_digest

    def counting(a, b):
        calls.append(1)
        return real(a, b)

    monkeypatch.setattr(auth.hmac, "compare_digest", counting)
    known = [m.agent_id for m in minted]
    assert auth.resolve(db, _header(minted[0]), known) == "agent-0"  # matches the first row
    assert len(calls) == 4  # yet every row was compared
    calls.clear()
    assert auth.resolve(db, "Bearer hullpush_nope", known) is None
    assert len(calls) == 4


def test_auth_reads_only_the_header(db):
    """``resolve`` takes the header value alone: the ingest calls it before any body byte is read."""
    import inspect

    assert list(inspect.signature(auth.resolve).parameters) == ["db", "header", "known_agents"]


def test_a_read_racing_a_revoke_is_used_once_but_never_cached(monkeypatch):
    """A revoke that commits while a read is in flight clears the cache; the stale read must not be put back."""
    from types import SimpleNamespace

    from stackhull.observe import tokens as tk

    db = SimpleNamespace(path="race.db")
    reads = iter([[("old-digest", "pve-a")], []])  # before the revoke, then after it

    def read(_db):
        rows = next(reads)
        if rows:  # the revoke lands while this first read is in flight
            tk.forget_cached()
        return rows

    tk.forget_cached()
    monkeypatch.setattr(tk, "live_digests", read)
    assert tk.cached_live_digests(db) == [("old-digest", "pve-a")]  # this request saw the pre-revoke table
    assert tk.cached_live_digests(db) == []  # the next one reads again instead of reusing the stale rows
    tk.forget_cached()
