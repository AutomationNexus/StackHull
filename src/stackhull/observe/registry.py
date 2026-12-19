"""Look up, add, change and remove observe agents (``observe.agents`` in the settings).

Every write goes through ``SettingsStore.update`` with a patch computed inside its write transaction, so two
writers never lose each other's change, and the settings listeners see a normal ``observe`` update once it commits.

An agent's tokens never outlive its registration: ``remove`` drops the agent, revokes every live token and forgets
its receipt state in one transaction, and ``add`` revokes any live token still stored under the id (an agent the
settings load dropped, or a row left by an older build) in the same transaction that registers it, so a token
issued to an earlier holder of an id never authenticates its next one. These are the only writers of
``observe.agents`` (the generic settings route refuses the field; the 1.x upgrade does the same revoke).
"""

from __future__ import annotations

from typing import Any

from stackhull.core.settings import ObserveAgent, ObserveSettings, Settings, SettingsStore
from stackhull.observe import state, tokens

GROUP = "observe"


class AgentNotFound(KeyError):
    """No agent has this id."""


class AgentExists(ValueError):
    """An agent with this id is already registered."""


def agents(settings: Settings | ObserveSettings) -> list[ObserveAgent]:
    """Return the registered agents, in their stored order."""
    group = settings.observe if isinstance(settings, Settings) else settings
    return list(group.agents)


def normalise(agent_id: str) -> str:
    """Return ``agent_id`` as stored: ids are lowercase slugs, so a lookup ignores case and outer spaces."""
    return agent_id.strip().lower() if isinstance(agent_id, str) else agent_id


def get(settings: Settings | ObserveSettings, agent_id: str) -> ObserveAgent | None:
    """Return the agent with ``agent_id`` (case-insensitive), or None."""
    wanted = normalise(agent_id)
    return next((a for a in agents(settings) if a.id == wanted), None)


def require(settings: Settings | ObserveSettings, agent_id: str) -> ObserveAgent:
    """Return the agent with ``agent_id``; raise ``AgentNotFound`` when there is none."""
    found = get(settings, agent_id)
    if found is None:
        raise AgentNotFound(agent_id)
    return found


def _dump(agent: ObserveAgent) -> dict[str, Any]:
    return agent.model_dump(mode="json")


def add(store: SettingsStore, agent: ObserveAgent | dict[str, Any], *, actor: str) -> ObserveAgent:
    """Register a new agent; raise ``AgentExists`` when its id is taken (``ValidationError`` on a bad one)."""
    new = agent if isinstance(agent, ObserveAgent) else ObserveAgent.model_validate(agent)

    def patch(current: ObserveSettings) -> dict[str, Any]:
        if any(a.id == new.id for a in current.agents):
            raise AgentExists(new.id)
        return {"agents": [*(_dump(a) for a in current.agents), _dump(new)]}

    with store.db.transaction():
        store.update(GROUP, patch, actor=actor)
        tokens.revoke_agent(store.db, new.id)  # a fresh registration starts with no token
        state.forget(store.db, new.id)
    return new


def update(store: SettingsStore, agent_id: str, changes: dict[str, Any], *, actor: str) -> ObserveAgent:
    """Change fields of one agent (never its id); raise ``AgentNotFound`` when there is none."""
    if "id" in changes and changes["id"] != agent_id:
        raise ValueError("an agent's id cannot change")
    result: list[ObserveAgent] = []

    def patch(current: ObserveSettings) -> dict[str, Any]:
        rows = []
        for a in current.agents:
            if a.id == agent_id:
                given = dict(changes)
                if "expected" in given and given["expected"] != a.expected and "auto_expect" not in given:
                    given["auto_expect"] = False  # the operator's choice wins over the first-push switch
                a = ObserveAgent.model_validate({**_dump(a), **given})
                result.append(a)
            rows.append(_dump(a))
        if not result:
            raise AgentNotFound(agent_id)
        return {"agents": rows}

    store.update(GROUP, patch, actor=actor)
    return result[0]


def expect_pushed(store: SettingsStore, agent_ids: Any, *, actor: str = "system") -> list[str]:
    """Turn ``expected`` on for each of ``agent_ids`` that still waits for its first push (``auto_expect``).

    Called once a push of theirs is on record; return the ids switched. Writes nothing (no settings row, no activity
    entry) when none waits, also when another writer switched them between the first look and the write lock.
    """
    wanted = set(agent_ids)
    if not any(a.auto_expect and a.id in wanted for a in agents(store.get(GROUP))):
        return []
    with store.db.transaction():  # the write lock: the second look and the write see the same agents
        current = store.get(GROUP)
        switched = [a.id for a in current.agents if a.auto_expect and a.id in wanted]
        if not switched:
            return []
        rows = []
        for a in current.agents:
            row = _dump(a)
            if a.id in switched:
                row.update(expected=True, auto_expect=False)
            rows.append(row)
        store.update(GROUP, {"agents": rows}, actor=actor)
    return switched


def retire(store: SettingsStore, agent_id: str, *, actor: str) -> tuple[bool, int]:
    """Remove one agent, revoke its live tokens and forget its receipt state, all in one transaction.

    Return ``(whether it was registered, how many tokens were revoked)``. Tokens of an id that is not registered
    (dropped at load) are revoked too, so nothing is left to revive on a later add.
    """
    agent_id = normalise(agent_id)
    removed: list[bool] = []

    def patch(current: ObserveSettings) -> dict[str, Any]:
        rest = [_dump(a) for a in current.agents if a.id != agent_id]
        removed.append(len(rest) != len(current.agents))
        return {"agents": rest}

    with store.db.transaction():
        if get(store.get(GROUP), agent_id) is not None:
            store.update(GROUP, patch, actor=actor)
        revoked = tokens.revoke_agent(store.db, agent_id)
        state.forget(store.db, agent_id)
    return bool(removed and removed[0]), revoked


def remove(store: SettingsStore, agent_id: str, *, actor: str) -> bool:
    """Remove one agent with its tokens and state (``retire``); return whether it was there."""
    return retire(store, agent_id, actor=actor)[0]
