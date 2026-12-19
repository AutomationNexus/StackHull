"""Observe routes: an on-demand links sync of the Observe stack's files, and the 1.x credentials an upgrade kept.

The agents a hub receives pushes from and their tokens live in ``observe_agents``.

The 2.0 upgrade keeps the 1.x observe and federation credentials (``federation-token``, ``federation-<site>``,
``observe-target-<id>``) so a rollback to 1.x still has them; 2.0 never reads them. Once the upgrade is verified the
operator may delete them: the purge deletes only names it is sent that are still such a credential right now
(``observe.upgrade.legacy_secrets``, the list the ``observe.legacy`` doctor check reports), and never reads a value.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from stackhull.api.auth import require_recent_reauth
from stackhull.api.deps import get_runtime
from stackhull.api.errors import ApiError, ErrorCode
from stackhull.core import activity
from stackhull.core.jobs import JobConflict
from stackhull.lifecycle import records
from stackhull.observe import upgrade

router = APIRouter(prefix="/api")  # the full path lives on the router; see app.ROUTERS
Runtime = Annotated[Any, Depends(get_runtime)]
SENSITIVE = {"x-sensitive": True}  # the route walk checks this against require_recent_reauth
LEGACY_MAX = 200  # more than a 1.x host could hold (100 targets, 50 sites, the hub token)


class ObserveSyncQueued(BaseModel):
    """The answer to a requested observe sync; a queued sync makes a second one redundant."""

    queued: bool
    job_id: int | None = None


@router.post("/observe/sync", response_model=ObserveSyncQueued)
def observe_sync(rt: Runtime) -> ObserveSyncQueued:
    """Queue one links sync so the Observe stack's scrape files and alert rules follow settings now.

    Only an install with Prometheus has scrape files to write; without it this is a conflict. A sync
    already queued makes this one redundant, which is a 200 with ``queued`` false, not an error.
    """
    if "prometheus" not in records.installed_apps(rt.db):
        raise ApiError(ErrorCode.CONFLICT, "prometheus is not installed")
    from stackhull.links import reconcile  # inside: links imports lifecycle

    try:
        job_id = reconcile.request_sync(rt, actor="operator")
    except JobConflict:
        return ObserveSyncQueued(queued=False)
    if job_id is None:
        return ObserveSyncQueued(queued=False)
    return ObserveSyncQueued(queued=True, job_id=job_id)


class LegacyCredentials(BaseModel):
    """The names of the 1.x observe credentials still stored (never a value)."""

    names: list[str]


class LegacyPurgeIn(BaseModel):
    """The names to delete: the list the operator confirmed."""

    model_config = ConfigDict(extra="forbid")

    names: list[Annotated[str, Field(max_length=64)]] = Field(min_length=1, max_length=LEGACY_MAX)


class LegacyPurged(BaseModel):
    """What a purge deleted; ``skipped`` counts the names sent that are not a stored 1.x credential now."""

    removed: list[str]
    skipped: int


@router.get("/observe/legacy", response_model=LegacyCredentials)
def legacy_credentials(rt: Runtime) -> LegacyCredentials:
    """List the 1.x observe and federation credentials the 2.0 upgrade kept for a rollback (names only)."""
    return LegacyCredentials(names=upgrade.legacy_secrets(rt.secrets))


@router.post("/observe/legacy/purge", response_model=LegacyPurged,
             dependencies=[Depends(require_recent_reauth)], openapi_extra=SENSITIVE)  # fmt: skip
def purge_legacy_credentials(body: LegacyPurgeIn, rt: Runtime) -> LegacyPurged:
    """Delete the kept 1.x credentials named in the body; a rollback to 1.x then has none of them.

    Only a name that is a stored 1.x credential now is deleted, so a stale or edited list never removes another
    secret. An activity row names what went.
    """
    kept, asked = set(upgrade.legacy_secrets(rt.secrets)), set(body.names)
    removed: list[str] = []
    for name in sorted(kept & asked):
        if rt.secrets.delete(name):  # one row per deletion, so a later failure never hides an earlier one
            removed.append(name)
            activity.record(rt.db, actor="operator", action="observe.legacy.purge", target="observe",
                            detail={"removed": [name]})  # fmt: skip
    return LegacyPurged(removed=removed, skipped=len(asked - kept))
