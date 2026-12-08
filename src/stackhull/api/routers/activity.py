"""``activity`` routes: the filtered, cursor-paged list."""

from __future__ import annotations

import base64
import re
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from stackhull.api.deps import get_runtime
from stackhull.api.errors import ApiError, ErrorCode
from stackhull.core import activity

router = APIRouter(prefix="/api")  # the full path lives on the router; see app.ROUTERS


class ActivityItem(BaseModel):
    """One activity row; ``detail`` was redacted when stored."""

    id: int
    ts: str
    actor: str
    action: str
    target: str | None
    detail: dict[str, Any]


class ActivityList(BaseModel):
    """Newest first."""

    items: list[ActivityItem]
    next_cursor: str | None = None  # pass it back as ``cursor`` for the next (older) page


_ACTION = re.compile(r"^[a-z0-9_.-]+(\.\*)?$")


def _bad(name: str, msg: str) -> ApiError:
    return ApiError(ErrorCode.VALIDATION_ERROR, msg, {"fields": {name: msg}})


def _stamp(name: str, value: str | None) -> str | None:
    """Parse an ISO-8601 time into the stored ``YYYY-MM-DDTHH:MM:SSZ`` form (naive means UTC)."""
    if value is None:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    except (ValueError, OverflowError):  # not a time, or before year 1 once in UTC
        raise _bad(name, "not an ISO-8601 time") from None
    return dt.replace(tzinfo=None, microsecond=0).isoformat() + "Z"  # strftime does not pad a year below 1000


def _decode(cursor: str | None) -> int | None:
    if cursor is None:
        return None
    try:
        n = int(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode().removeprefix("id:"))
    except ValueError:
        raise _bad("cursor", "invalid cursor") from None
    if not 0 < n < 2**63:  # SQLite integers; a larger one would fail in the query, not here
        raise _bad("cursor", "invalid cursor")
    return n


@router.get("/activity", response_model=ActivityList)
def list_activity(
    rt: Annotated[Any, Depends(get_runtime)],
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    actor: str | None = None, action: str | None = None, target: str | None = None,
    since: str | None = None, until: str | None = None, cursor: str | None = None,
    exclude_actor: Annotated[list[str] | None, Query(max_length=8)] = None,
) -> dict[str, Any]:  # fmt: skip
    """List activity newest first; filters combine with AND, ``cursor`` continues a previous page."""
    if action is not None and not _ACTION.match(action):
        raise _bad("action", "use an exact action or a 'prefix.*' form")
    rows = activity.list_recent(
        rt.db, limit + 1, actor=actor, action=action, target=target,
        since=_stamp("since", since), until=_stamp("until", until), before=_decode(cursor),
        exclude_actor=exclude_actor or (),
    )  # fmt: skip
    more, rows = len(rows) > limit, rows[:limit]
    nxt = base64.urlsafe_b64encode(f"id:{rows[-1].id}".encode()).decode().rstrip("=") if more else None
    return {"items": [vars(r) for r in rows], "next_cursor": nxt}
