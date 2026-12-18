"""Resolve an ingest request's bearer token to the agent it belongs to, from the ``Authorization`` header alone.

``resolve`` takes only the header value, so the ingest handlers call it before they read a single body byte. It
fails closed: no header, a malformed one, no registered agents, an unknown or revoked token, or a token of an
agent no longer registered all give None. The presented token is hashed once and compared with
``hmac.compare_digest`` against every live digest, with no early exit, so the time taken does not depend on which
(or whether a) stored digest matches. The live digests are read at most once per ``tokens.LIVE_TTL_S`` (2 s): a
revoke through ``tokens`` counts at once, one made by another process within that time.
Nothing here logs, raises or returns the presented token.
"""

from __future__ import annotations

import hmac
from collections.abc import Iterable

from stackhull.core.db import Database
from stackhull.observe import tokens

_SCHEME = "bearer"


def bearer(header: str | None) -> str | None:
    """Return the token of an ``Authorization: Bearer <token>`` value, or None for anything else.

    Refused: a missing value, another scheme, an empty or over-long token, or one with whitespace, control or
    non-ASCII characters (a real token is URL-safe base64 after its prefix).
    """
    if not header or not isinstance(header, str):
        return None
    scheme, _, rest = header.strip().partition(" ")
    if scheme.lower() != _SCHEME:
        return None
    token = rest.strip()
    if not token or len(token) > tokens.TOKEN_MAX_LEN:
        return None
    if not token.isascii() or any(ch <= " " or ch == "\x7f" for ch in token):
        return None
    return token


def resolve(db: Database, header: str | None, known_agents: Iterable[str]) -> str | None:
    """Return the id of the registered agent whose live token the header presents, else None (fail closed).

    ``known_agents`` are the ids registered now (``observe.agents``); a token left behind by a removed agent
    never authenticates.
    """
    known = set(known_agents)
    token = bearer(header)
    if token is None or not known:
        return None
    presented = tokens.digest(token).encode("ascii")
    found: str | None = None
    for stored, agent_id in tokens.cached_live_digests(db):
        # every row is compared, matched or not: no early exit
        if hmac.compare_digest(presented, stored.encode("utf-8")) and found is None:
            found = agent_id
    if found is None or found not in known:
        return None
    return found
