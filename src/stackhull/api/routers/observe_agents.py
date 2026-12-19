"""Observe agent routes: the hub's agent registry and each agent's push tokens.

Notes
-----
An agent is a host or another site that pushes its metrics and logs to this hub. The registry itself is the
``observe.agents`` settings list; these routes add, change and remove one entry at a time through
``observe.registry``, and manage the agent's push tokens through ``observe.tokens``.

A push token is shown exactly once, in the answer to ``POST /api/observe/agents/{id}/tokens``; that route needs a
fresh password confirmation from a panel session (the local token, the CLI, passes) and answers with
``Cache-Control: no-store``. Every other answer lists tokens by id and dates only, never a value or a hash.
Activity rows carry ids only.

Adding an agent and minting a token are hub-only: only a hub accepts pushes, so a token minted anywhere else
could never be used. Minting is also refused until this build has the push receiver
(``core.observe_checks.RECEIVER_READY``): no live bearer token exists before anything accepts it. Listing, changing, removing and revoking work in every role, so a leftover can always be
cleaned up.

The other side of a token is ``PUT /api/observe/push/token``: a site stores the token its hub minted for it in the
secret ``observe-push-token`` (a spoke pushes to its hub with it, a hub to itself), and ``DELETE`` removes it. Storing
needs a role that pushes (spoke or hub) and a value of the minted shape; removing works in every role. Both need a
fresh password confirmation from a panel session (the CLI's local token passes). The value is never echoed, logged or
recorded; both queue the links sync that writes (or removes) Alloy's credential file.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError

from stackhull.api.auth import require_recent_reauth
from stackhull.api.deps import get_runtime
from stackhull.api.errors import ApiError, ErrorCode
from stackhull.core import activity, observe_checks
from stackhull.core.settings import ObserveAgent
from stackhull.observe import agent_config, fleet, registry, state, tokens

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")  # the full path lives on the router; see app.ROUTERS
Runtime = Annotated[Any, Depends(get_runtime)]
SENSITIVE = {"x-sensitive": True}  # the route walk checks this against require_recent_reauth
ACTOR = "operator"
PUSH_SECRET = "observe-push-token"  # a spoke's push token (core.observe_checks names it too)
NOT_HUB = "only a hub registers observe agents; set the federation role to hub first"
NO_RECEIVER = "the push receiver is not available in this build yet"
NO_PUSH = "this install pushes to no hub; set the federation role to spoke (or hub) before storing a push token"
BAD_TOKEN = (f"not a push token: paste the whole value the hub minted ({tokens.TOKEN_PREFIX}..., one line, "
             f"at most {tokens.TOKEN_MAX_LEN} characters)")  # fmt: skip


class AgentToken(BaseModel):
    """One stored push token, without anything secret (not even its hash)."""

    id: int
    created_at: str
    revoked_at: str | None = None
    live: bool


class SiteFacts(BaseModel):
    """A site agent's newest exported facts, read back from the hub's Prometheus; a field is null when not exported."""

    version: str | None = None
    apps_total: int | None = None
    apps_unhealthy: int | None = None
    updates_available: int | None = None


class AgentRow(BaseModel):
    """One agent as settings hold it, with its receipt state, live token count and fleet status.

    ``status`` comes from the hub's own receipt times (``observe.fleet``). ``facts`` is a site agent's last exported
    facts and is null unless the agent is ``ok`` and Prometheus answered with its samples; ``healthy`` is never true
    without them (a node agent is healthy when ``ok``). Only the list and show routes ask Prometheus: the answers to
    add and change carry ``facts: null`` and ``healthy: false``.
    """

    agent: ObserveAgent
    live_count: int
    first_push_at: str | None = None
    last_push_at: str | None = None
    last_error: str | None = None
    status: Literal["ok", "stale", "waiting", "no-token", "pending", "disabled"] = "waiting"
    healthy: bool = False
    facts: SiteFacts | None = None


class AgentDeleted(BaseModel):
    """The answer to removing an agent: its live tokens are revoked with it."""

    id: str
    removed: bool
    revoked_count: int


class MintedAgentToken(BaseModel):
    """A token just minted: ``value`` is the only copy that exists and is never shown again."""

    id: int
    agent_id: str
    created_at: str
    value: str


class TokenRevoked(BaseModel):
    """The answer to revoking one token; ``revoked`` is false when it was already revoked."""

    id: int
    revoked: bool


class AgentConfigFile(BaseModel):
    """One file of an agent's install bundle: a relative name, its octal mode and its text (never a secret)."""

    name: str
    mode: str  # octal, such as ``0600``
    content: str


class AgentConfig(BaseModel):
    """An agent's rendered Alloy config and its install bundle; credentials appear as references only."""

    agent_id: str
    kind: str
    ingest_url: str
    config: str
    files: list[AgentConfigFile]


class PushStatus(BaseModel):
    """The push side of this install: its role, its hub, and whether its push token is stored."""

    role: str
    hub_url: str | None = None
    push_logs: bool
    token_present: bool  # whether ``secrets/observe-push-token`` exists; the value itself is never read back
    receiver_ready: bool  # whether this build has the push receiver; until then no token is minted or used


class PushTokenIn(BaseModel):
    """The push token the hub minted for this site; it is stored, never echoed."""

    model_config = ConfigDict(extra="forbid")
    token: SecretStr


class PushTokenSaved(BaseModel):
    """The answer to storing or removing the push token: presence only, and the links sync it queued (if any)."""

    token_present: bool
    removed: bool = False  # DELETE: whether a stored token was there to remove
    job_id: int | None = None


def _hub(rt: Any) -> None:
    if rt.settings.federation.role != "hub":
        raise ApiError(ErrorCode.CONFLICT, NOT_HUB)


def _agent(rt: Any, agent_id: str) -> ObserveAgent:
    """Return the agent (the id is matched case-insensitively), or a 404 that never echoes the id."""
    found = registry.get(rt.settings, agent_id)
    if found is None:
        raise ApiError(ErrorCode.NOT_FOUND, "unknown observe agent")
    return found


def _rows(rt: Any, agents: list[ObserveAgent], *, with_facts: bool) -> list[AgentRow]:
    """Build the rows; Prometheus is asked once for all of them, and only with ``with_facts``."""
    view = fleet.statuses(rt, agents, with_facts=with_facts)
    out = []
    for agent in agents:
        st = state.get(rt.db, agent.id)
        live = len(tokens.list_tokens(rt.db, agent.id, include_revoked=False))
        fs = view[agent.id]
        out.append(AgentRow(agent=agent, live_count=live, first_push_at=st.first_push_at if st else None,
                            last_push_at=st.last_push_at if st else None, last_error=st.last_error if st else None,
                            status=fs.status, healthy=fs.healthy and with_facts,
                            facts=SiteFacts(**vars(fs.facts)) if fs.facts is not None else None))  # fmt: skip
    return out


def _row(rt: Any, agent: ObserveAgent, *, with_facts: bool = False) -> AgentRow:
    return _rows(rt, [agent], with_facts=with_facts)[0]


def _invalid(exc: ValidationError) -> ApiError:
    """Return a validation error with field paths and messages only, never the submitted values."""
    errors = [{"loc": [str(p) for p in e.get("loc", ())], "msg": e.get("msg", "invalid")} for e in exc.errors()]
    return ApiError(ErrorCode.VALIDATION_ERROR, "invalid observe agent", {"errors": errors})


@router.get("/observe/push", response_model=PushStatus)
def push_status(rt: Runtime) -> PushStatus:
    """Report this install's push side (a spoke pushes to ``hub_url`` with its stored token)."""
    fed = rt.settings.federation
    return PushStatus(role=fed.role, hub_url=fed.hub_url, push_logs=fed.push_logs,
                      token_present=rt.secrets.exists(PUSH_SECRET),
                      receiver_ready=observe_checks.RECEIVER_READY)  # fmt: skip


def _request_push_sync(rt: Any) -> int | None:
    """Queue the links sync that writes (or removes) Alloy's push credential; a failure never undoes the store."""
    try:
        from stackhull.links import reconcile  # inside: links imports lifecycle, like settings' observe sync

        return reconcile.request_sync(rt, actor=ACTOR)
    except Exception as exc:  # the nightly sync (or the next change) still applies it
        log.warning("push token change not synced now: %s", type(exc).__name__)
        return None


@router.put("/observe/push/token", response_model=PushTokenSaved,
            dependencies=[Depends(require_recent_reauth)], openapi_extra=SENSITIVE)  # fmt: skip
def store_push_token(body: PushTokenIn, rt: Runtime) -> PushTokenSaved:
    """Store the push token the hub minted for this site (spoke, or a hub pushing to itself) and queue a sync.

    A value that is not the minted shape is refused (422) without being echoed; role ``off`` is a 409.
    """
    if rt.settings.federation.role not in ("spoke", "hub"):
        raise ApiError(ErrorCode.CONFLICT, NO_PUSH)
    value = body.token.get_secret_value()
    if not tokens.well_formed(value):
        raise ApiError(ErrorCode.VALIDATION_ERROR, "invalid push token",
                       {"errors": [{"loc": ["body", "token"], "msg": BAD_TOKEN, "type": "value_error"}]})  # fmt: skip
    rt.secrets.set(PUSH_SECRET, value, kind="token", source="operator", in_use=None)
    activity.record(rt.db, actor=ACTOR, action="observe.push_token.set", target=PUSH_SECRET)
    return PushTokenSaved(token_present=True, job_id=_request_push_sync(rt))


@router.delete("/observe/push/token", response_model=PushTokenSaved,
               dependencies=[Depends(require_recent_reauth)], openapi_extra=SENSITIVE)  # fmt: skip
def remove_push_token(rt: Runtime) -> PushTokenSaved:
    """Remove the stored push token in any role (a leftover can always go); idempotent.

    The sync is queued even when nothing was stored, so a stale credential file or push section in Alloy's config
    goes too.
    """
    removed = rt.secrets.delete(PUSH_SECRET)
    if removed:
        activity.record(rt.db, actor=ACTOR, action="observe.push_token.clear", target=PUSH_SECRET)
    return PushTokenSaved(token_present=False, removed=removed, job_id=_request_push_sync(rt))


@router.get("/observe/agents", response_model=list[AgentRow])
def list_agents(rt: Runtime) -> list[AgentRow]:
    """List the registered agents in settings order, each with its receipt state, live tokens and fleet status."""
    return _rows(rt, registry.agents(rt.settings), with_facts=True)


@router.get("/observe/agents/{agent_id}", response_model=AgentRow)
def show_agent(agent_id: str, rt: Runtime) -> AgentRow:
    """Show one agent, with its fleet status and (a site agent) its facts."""
    return _row(rt, _agent(rt, agent_id), with_facts=True)


@router.get("/observe/agents/{agent_id}/config", response_model=AgentConfig)
def agent_config_text(agent_id: str, rt: Runtime) -> AgentConfig:
    """Render one agent's Alloy config and install bundle (hub only); every credential is an env reference."""
    _hub(rt)
    agent = _agent(rt, agent_id)
    try:
        base = agent_config.ingest_base(rt.settings, agent)
        files = agent_config.bundle(agent, base)
    except agent_config.NoIngestUrl as exc:
        raise ApiError(ErrorCode.CONFLICT, str(exc)) from None
    except ValueError:  # a stored value the renderer refuses; the message never echoes it
        raise ApiError(ErrorCode.CONFLICT, "this agent's settings cannot be rendered; check its scrapes and probes") from None
    config = next(f.content for f in files if f.name == "config.alloy")
    return AgentConfig(agent_id=agent.id, kind=agent.kind, ingest_url=base, config=config,
                       files=[AgentConfigFile(name=f.name, mode=f"{f.mode:04o}", content=f.content) for f in files])  # fmt: skip


@router.post("/observe/agents", response_model=AgentRow, status_code=201)
def add_agent(body: ObserveAgent, rt: Runtime) -> AgentRow:
    """Register a new agent (hub only); a taken id is a conflict. It has no token until one is minted."""
    _hub(rt)
    try:
        agent = registry.add(rt.store, body, actor=ACTOR)
    except registry.AgentExists:
        raise ApiError(ErrorCode.CONFLICT, "an observe agent with this id already exists") from None
    activity.record(rt.db, actor=ACTOR, action="observe.agent.add", target=agent.id)
    return _row(rt, agent)


@router.patch("/observe/agents/{agent_id}", response_model=AgentRow)
def change_agent(agent_id: str, body: dict[str, Any], rt: Runtime) -> AgentRow:
    """Change fields of one agent; its id never changes."""
    agent_id = _agent(rt, agent_id).id
    if "id" in body and registry.normalise(body["id"]) != agent_id:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "an agent's id cannot change")
    body = {k: v for k, v in body.items() if k != "id"}
    try:
        agent = registry.update(rt.store, agent_id, body, actor=ACTOR)
    except ValidationError as exc:
        raise _invalid(exc) from None
    except registry.AgentNotFound:
        raise ApiError(ErrorCode.NOT_FOUND, "unknown observe agent") from None
    activity.record(rt.db, actor=ACTOR, action="observe.agent.change", target=agent.id)
    return _row(rt, agent)


@router.delete("/observe/agents/{agent_id}", response_model=AgentDeleted)
def remove_agent(agent_id: str, rt: Runtime) -> AgentDeleted:
    """Remove one agent, revoke its live tokens and forget its state in one transaction (token rows stay for audit)."""
    agent_id = _agent(rt, agent_id).id
    removed, revoked = registry.retire(rt.store, agent_id, actor=ACTOR)
    activity.record(rt.db, actor=ACTOR, action="observe.agent.remove", target=agent_id,
                    detail={"revoked_count": revoked})  # fmt: skip
    return AgentDeleted(id=agent_id, removed=removed, revoked_count=revoked)


@router.get("/observe/agents/{agent_id}/tokens", response_model=list[AgentToken])
def list_agent_tokens(agent_id: str, rt: Runtime) -> list[AgentToken]:
    """List one agent's tokens (oldest first): ids and dates only, never a value or a hash."""
    agent_id = _agent(rt, agent_id).id
    return [AgentToken(id=t.id, created_at=t.created_at, revoked_at=t.revoked_at, live=t.live)
            for t in tokens.list_tokens(rt.db, agent_id)]  # fmt: skip


@router.post("/observe/agents/{agent_id}/tokens", response_model=MintedAgentToken, status_code=201,
             dependencies=[Depends(require_recent_reauth)], openapi_extra=SENSITIVE)  # fmt: skip
def mint_agent_token(agent_id: str, rt: Runtime, response: Response) -> MintedAgentToken:
    """Mint a push token after a fresh password confirmation (hub only) and return it, the only time it is shown.

    The agent's other tokens stay live, so a rotation mints, re-points the agent, then revokes the old one.
    Refused (409) until this build has the push receiver: a live token nothing accepts would only be a liability.
    """
    _hub(rt)
    if not observe_checks.RECEIVER_READY:
        raise ApiError(ErrorCode.CONFLICT, NO_RECEIVER)
    agent_id = _agent(rt, agent_id).id
    try:
        minted = tokens.mint(rt.db, agent_id)
    except tokens.TooManyTokens:
        raise ApiError(ErrorCode.CONFLICT,
                       f"this agent already holds {tokens.LIVE_TOKENS_MAX} live tokens; revoke one first") from None  # fmt: skip
    activity.record(rt.db, actor=ACTOR, action="observe.token.mint", target=agent_id, detail={"token_id": minted.id})
    response.headers["Cache-Control"] = "no-store"
    return MintedAgentToken(id=minted.id, agent_id=agent_id, created_at=minted.created_at, value=minted.token)


@router.delete("/observe/agents/{agent_id}/tokens/{token_id}", response_model=TokenRevoked)
def revoke_agent_token(agent_id: str, token_id: int, rt: Runtime) -> TokenRevoked:
    """Revoke one of the agent's tokens now; an unknown token (or another agent's) is a 404."""
    agent_id = _agent(rt, agent_id).id
    if not any(t.id == token_id for t in tokens.list_tokens(rt.db, agent_id)):
        raise ApiError(ErrorCode.NOT_FOUND, "unknown token for this agent")
    revoked = tokens.revoke(rt.db, token_id, agent_id=agent_id)
    if revoked:
        activity.record(rt.db, actor=ACTOR, action="observe.token.revoke", target=agent_id,
                        detail={"token_id": token_id})  # fmt: skip
    return TokenRevoked(id=token_id, revoked=revoked)
