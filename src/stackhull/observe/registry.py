"""Look up, add, change and remove observe agents (``observe.agents`` in the settings).

Every write goes through ``SettingsStore.update`` with a patch computed inside its write transaction, so two
writers never lose each other's change, and the settings listeners see a normal ``observe`` update.
"""

from __future__ import annotations

from typing import Any

from stackhull.core.settings import ObserveAgent, ObserveSettings, Settings, SettingsStore

GROUP = "observe"


class AgentNotFound(KeyError):
    """No agent has this id."""


class AgentExists(ValueError):
    """An agent with this id is already registered."""


def agents(settings: Settings | ObserveSettings) -> list[ObserveAgent]:
    """Return the registered agents, in their stored order."""
    group = settings.observe if isinstance(settings, Settings) else settings
    return list(group.agents)


def get(settings: Settings | ObserveSettings, agent_id: str) -> ObserveAgent | None:
    """Return the agent with ``agent_id``, or None."""
    return next((a for a in agents(settings) if a.id == agent_id), None)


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

    store.update(GROUP, patch, actor=actor)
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
                a = ObserveAgent.model_validate({**_dump(a), **changes})
                result.append(a)
            rows.append(_dump(a))
        if not result:
            raise AgentNotFound(agent_id)
        return {"agents": rows}

    store.update(GROUP, patch, actor=actor)
    return result[0]


def remove(store: SettingsStore, agent_id: str, *, actor: str) -> bool:
    """Remove one agent; return whether it was there (a missing one writes nothing)."""
    if get(store.get(GROUP), agent_id) is None:
        return False
    removed: list[bool] = []

    def patch(current: ObserveSettings) -> dict[str, Any]:
        rest = [_dump(a) for a in current.agents if a.id != agent_id]
        removed.append(len(rest) != len(current.agents))
        return {"agents": rest}

    store.update(GROUP, patch, actor=actor)
    return removed[0]
