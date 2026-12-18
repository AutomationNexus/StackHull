"""Observe routes: an on-demand links sync of the Observe stack's files.

The agents a hub receives pushes from and their tokens live in ``observe_agents``.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from stackhull.api.deps import get_runtime
from stackhull.api.errors import ApiError, ErrorCode
from stackhull.core.jobs import JobConflict
from stackhull.lifecycle import records

router = APIRouter(prefix="/api")  # the full path lives on the router; see app.ROUTERS
Runtime = Annotated[Any, Depends(get_runtime)]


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
