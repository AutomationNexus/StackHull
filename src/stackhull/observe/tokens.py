"""Push tokens of observe agents: mint, list, revoke (the ``observe_agent_tokens`` table).

A token is random (256 bits from ``secrets``), shown once in ``mint``'s answer and never stored: the table keeps
only its sha256. An agent may hold several live tokens at once, so a rotation mints the new token, re-points the
agent, then revokes the old one with no gap. A revoke is a committed row change, and ``auth`` reads the table on
every request, so it takes effect on the next push in any process (the API, the CLI). Nothing here logs, raises or
returns a token except ``mint``'s return value.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import threading
import time
from dataclasses import dataclass, field

from stackhull.core.db import Database, now_iso

TOKEN_PREFIX = "hullpush_"  # lets a secret scanner and an operator recognise a push token
TOKEN_BYTES = 32  # 256 bits of randomness, URL-safe base64 after the prefix
TOKEN_MAX_LEN = 256  # a presented token longer than this is refused before hashing
TOKEN_MIN_BODY = 32  # a stored token's random part is at least this long (``mint`` makes 43 characters)
_SHAPE = re.compile(rf"{TOKEN_PREFIX}[A-Za-z0-9_-]{{{TOKEN_MIN_BODY},}}")  # URL-safe base64, one line, no padding
LIVE_TOKENS_MAX = 5  # live (unrevoked) tokens per agent: enough to rotate, bounded against a runaway caller


class TooManyTokens(ValueError):
    """The agent already holds ``LIVE_TOKENS_MAX`` live tokens; revoke one first."""


@dataclass(frozen=True)
class MintedToken:
    """A token just minted. ``token`` is the only copy that exists; it is kept out of ``repr``."""

    id: int
    agent_id: str
    created_at: str
    token: str = field(repr=False)


@dataclass(frozen=True)
class TokenInfo:
    """One stored token, without anything secret (not even its hash)."""

    id: int
    agent_id: str
    created_at: str
    revoked_at: str | None

    @property
    def live(self) -> bool:
        """Whether the token still authenticates."""
        return self.revoked_at is None


def digest(token: str) -> str:
    """Return the hex sha256 the table stores for ``token``."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    """Return a fresh random token (never stored)."""
    return TOKEN_PREFIX + secrets.token_urlsafe(TOKEN_BYTES)


def well_formed(token: str) -> bool:
    """Return whether ``token`` has the shape ``new_token`` makes: the prefix, then URL-safe base64, one line.

    A site stores the token its hub minted with this check, so a pasted value with a space, a line break, a control
    character or the wrong prefix is refused before it reaches the secret store. It never says what was wrong.
    """
    return isinstance(token, str) and len(token) <= TOKEN_MAX_LEN and _SHAPE.fullmatch(token) is not None


def mint(db: Database, agent_id: str) -> MintedToken:
    """Store a new live token for ``agent_id`` (its other tokens stay live) and return it, the only time it is seen.

    The caller checks that the agent exists; a token of an unknown agent never authenticates (``auth``).
    Raises ``TooManyTokens`` when the agent already holds ``LIVE_TOKENS_MAX`` live tokens.
    """
    token = new_token()
    created = now_iso()
    with db.transaction() as conn:
        live = conn.execute(
            "SELECT COUNT(*) FROM observe_agent_tokens WHERE agent_id = ? AND revoked_at IS NULL", (agent_id,)
        ).fetchone()[0]
        if live >= LIVE_TOKENS_MAX:
            raise TooManyTokens(f"agent {agent_id} already holds {LIVE_TOKENS_MAX} live tokens; revoke one first")
        cur = conn.execute(
            "INSERT INTO observe_agent_tokens(agent_id, sha256, created_at) VALUES (?, ?, ?)",
            (agent_id, digest(token), created),
        )
        row_id = int(cur.lastrowid)
    forget_cached()  # the new token authenticates at once
    return MintedToken(id=row_id, agent_id=agent_id, created_at=created, token=token)


def list_tokens(db: Database, agent_id: str | None = None, *, include_revoked: bool = True) -> list[TokenInfo]:
    """Return the stored tokens (oldest first), optionally of one agent and only the live ones; never a secret."""
    where, args = [], []
    if agent_id is not None:
        where.append("agent_id = ?")
        args.append(agent_id)
    if not include_revoked:
        where.append("revoked_at IS NULL")
    sql = "SELECT id, agent_id, created_at, revoked_at FROM observe_agent_tokens"
    if where:
        sql += " WHERE " + " AND ".join(where)
    rows = db.connection().execute(sql + " ORDER BY id", args)
    return [TokenInfo(int(r[0]), r[1], r[2], r[3]) for r in rows]


def revoke(db: Database, token_id: int, *, agent_id: str | None = None) -> bool:
    """Revoke one token now (its row stays for the audit trail); return whether a live token was revoked.

    With ``agent_id``, only a token of that agent is revoked, so a caller scoped to one agent cannot revoke another's.
    """
    sql = "UPDATE observe_agent_tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL"
    args: list[object] = [now_iso(), int(token_id)]
    if agent_id is not None:
        sql += " AND agent_id = ?"
        args.append(agent_id)
    try:
        with db.transaction() as conn:
            return conn.execute(sql, args).rowcount > 0
    finally:
        forget_cached()  # after the commit: the next request reads the table again


def revoke_agent(db: Database, agent_id: str) -> int:
    """Revoke every live token of ``agent_id`` (the agent was removed); return how many."""
    try:
        with db.transaction() as conn:
            return conn.execute(
                "UPDATE observe_agent_tokens SET revoked_at = ? WHERE agent_id = ? AND revoked_at IS NULL",
                (now_iso(), agent_id),
            ).rowcount
    finally:
        forget_cached()  # after the commit: the next request reads the table again


LIVE_TTL_S = 2.0  # how long the ingest reuses one read of the live digests (``cached_live_digests``)
_clock = time.monotonic
_cache_lock = threading.Lock()
_cache: dict[str, tuple[float, list[tuple[str, str]]]] = {}  # database path -> (read at, live digests)
_generation = 0  # bumped by ``forget_cached``: a read that started before a bump is not cached


def forget_cached() -> None:
    """Drop the ingest's cached read: a mint or revoke in this process counts at the next request."""
    global _generation
    with _cache_lock:
        _cache.clear()
        _generation += 1


def cached_live_digests(db: Database) -> list[tuple[str, str]]:
    """Return ``live_digests``, read at most once per ``LIVE_TTL_S`` per database (the ingest's pre-auth path).

    A flood of well-formed random tokens then costs a hash and a compare each, not a SQLite read. A mint or
    revoke through this module clears the cache at once; one made by another process (or straight in the table)
    counts within ``LIVE_TTL_S``.
    """
    key, now = str(getattr(db, "path", id(db))), _clock()
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None and 0 <= now - hit[0] < LIVE_TTL_S:
            return hit[1]
        seen = _generation
    rows = live_digests(db)
    with _cache_lock:
        if _generation == seen:  # a mint or revoke cleared the cache during the read: it may predate that write
            _cache[key] = (now, rows)
    return rows


def live_digests(db: Database) -> list[tuple[str, str]]:
    """Return ``(sha256, agent_id)`` of every live token, read fresh from the table."""
    rows = db.connection().execute("SELECT sha256, agent_id FROM observe_agent_tokens WHERE revoked_at IS NULL")
    return [(r[0], r[1]) for r in rows]


def has_live(db: Database) -> bool:
    """Whether any token at all is live (the ingest refuses everything otherwise)."""
    return db.connection().execute(
        "SELECT 1 FROM observe_agent_tokens WHERE revoked_at IS NULL LIMIT 1"
    ).fetchone() is not None
