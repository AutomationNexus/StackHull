"""The hub's receipt state of each agent: the ``observe_agent_state`` table.

The hub measures every time itself (an agent's clock never counts). ``first_push_at`` is set once,
``last_push_at`` moves with each accepted push, and ``last_error`` holds a short, redacted reason for the last
refused or failed push (cleared by the next accepted one). Times are ISO-8601 UTC, as elsewhere in the database.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from stackhull.core.db import Database
from stackhull.core.redaction import redact

ERROR_MAX = 200  # characters of ``last_error`` kept


@dataclass(frozen=True)
class AgentState:
    """One agent's receipt state."""

    agent_id: str
    first_push_at: str | None
    last_push_at: str | None
    last_samples: int | None
    last_bytes: int | None
    last_error: str | None

    @property
    def last_push_ts(self) -> float:
        """The last accepted push as Unix seconds, 0.0 when the agent never pushed."""
        if not self.last_push_at:
            return 0.0
        return datetime.fromisoformat(self.last_push_at.replace("Z", "+00:00")).timestamp()


@dataclass(frozen=True)
class Push:
    """One accepted push to record: when, how many samples (or log lines) and request bytes."""

    agent_id: str
    at: str
    samples: int
    bytes: int


_COLUMNS = "agent_id, first_push_at, last_push_at, last_samples, last_bytes, last_error"


def _row(r: object) -> AgentState:
    return AgentState(*tuple(r))  # type: ignore[arg-type]


def get(db: Database, agent_id: str) -> AgentState | None:
    """Return one agent's state, or None when the hub never recorded anything for it."""
    r = db.connection().execute(
        f"SELECT {_COLUMNS} FROM observe_agent_state WHERE agent_id = ?", (agent_id,)  # nosec B608 - fixed columns
    ).fetchone()
    return None if r is None else _row(r)


def all_states(db: Database) -> dict[str, AgentState]:
    """Return every recorded state by agent id."""
    rows = db.connection().execute(f"SELECT {_COLUMNS} FROM observe_agent_state")  # nosec B608 - fixed columns
    return {r[0]: _row(r) for r in rows}


def flush(db: Database, pushes: Iterable[Push]) -> int:
    """Record accepted pushes in one transaction (a later push of the same agent wins); return the rows written.

    ``last_push_at`` only moves forward: a batch older than what is stored (a retried write) never moves it back.
    """
    latest: dict[str, Push] = {}
    for p in pushes:
        if p.agent_id not in latest or p.at >= latest[p.agent_id].at:
            latest[p.agent_id] = p
    if not latest:
        return 0
    with db.transaction() as conn:
        conn.executemany(
            "INSERT INTO observe_agent_state(agent_id, first_push_at, last_push_at, last_samples, last_bytes, "
            "last_error) VALUES (?, ?, ?, ?, ?, NULL) ON CONFLICT(agent_id) DO UPDATE SET "
            "first_push_at = COALESCE(observe_agent_state.first_push_at, excluded.first_push_at), "
            "last_push_at = CASE WHEN observe_agent_state.last_push_at IS NULL "
            "OR excluded.last_push_at > observe_agent_state.last_push_at "
            "THEN excluded.last_push_at ELSE observe_agent_state.last_push_at END, "
            "last_samples = excluded.last_samples, last_bytes = excluded.last_bytes, last_error = NULL",
            [(p.agent_id, p.at, p.at, int(p.samples), int(p.bytes)) for p in latest.values()],
        )
    return len(latest)


def clean_error(text: str) -> str:
    """Return ``text`` redacted, on one line, without control characters, at most ``ERROR_MAX`` characters."""
    flat = "".join(ch if " " <= ch != "\x7f" else " " for ch in redact(str(text)))
    return " ".join(flat.split())[:ERROR_MAX]


def record_error(db: Database, agent_id: str, error: str) -> None:
    """Record why the agent's last push failed (redacted); its push times stay as they were."""
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO observe_agent_state(agent_id, last_error) VALUES (?, ?) "
            "ON CONFLICT(agent_id) DO UPDATE SET last_error = excluded.last_error",
            (agent_id, clean_error(error)),
        )


def forget(db: Database, agent_id: str) -> bool:
    """Delete one agent's state (the agent was removed); return whether there was any."""
    with db.transaction() as conn:
        return conn.execute("DELETE FROM observe_agent_state WHERE agent_id = ?", (agent_id,)).rowcount > 0


def prune(db: Database, keep: Iterable[str]) -> int:
    """Delete the state of every agent not in ``keep``; return how many rows went."""
    wanted = set(keep)
    gone = [a for a in all_states(db) if a not in wanted]
    with db.transaction() as conn:
        conn.executemany("DELETE FROM observe_agent_state WHERE agent_id = ?", [(a,) for a in gone])
    return len(gone)


__all__ = ["AgentState", "Push", "all_states", "clean_error", "flush", "forget", "get", "prune",
           "record_error"]
