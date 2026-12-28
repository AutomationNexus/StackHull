"""Library report routes: the last report, one page of a group, and the job that makes a new one.

Reading never asks an app anything: both ``GET`` routes only read the file the ``storage.library_report`` job wrote.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel

from stackhull.api.deps import get_runtime
from stackhull.api.errors import ApiError, ErrorCode
from stackhull.api.routers.apps import JobAccepted, accepted
from stackhull.lifecycle import library_report

router = APIRouter(prefix="/api")  # the full path lives on the router; see app.ROUTERS
Runtime = Annotated[Any, Depends(get_runtime)]
Kind = Literal["films", "series"]
Group = Literal["local_only", "stream_only", "neither", "failed", "unopened"]
DAMAGED = "the last report cannot be read; make a new one"


class ReportSide(BaseModel):
    """How well one app's side is known. ``why`` says what is missing."""

    app: Literal["mycelium", "radarr", "sonarr"]
    name: str
    state: Literal["ok", "partial", "stopped", "missing", "unknown", "skipped"]
    why: str | None
    titles: int | None  # films and series; null while the side is not known
    unmatched: int  # titles without a usable id or number: in no group
    unchecked: int  # series without an answer: in no group


class ReportGroup(BaseModel):
    """The size of one group; every number is null when a side it needs is not known."""

    kind: Kind
    group: Group
    titles: int | None
    rows: int | None  # one for a film or for a season of a series
    episodes: int | None


class LibraryReport(BaseModel):
    """The last report; ``at`` is null when there is none."""

    at: str | None = None
    problem: str | None = None
    sides: list[ReportSide] = []
    groups: list[ReportGroup] = []
    not_on_share: int = 0  # listed by Mycelium, but not on its share: in no group
    upcoming: int = 0  # films and episodes that are not out yet, without a file or a copy: in no group


class ReportItem(BaseModel):
    """A film, or one season of a series: ``episodes`` of its ``of`` are in the group."""

    title: str
    year: int | None
    season: int | None
    episodes: int | None
    of: int | None


class ReportPage(BaseModel):
    """One page of a group, by title; ``total`` is the length of the whole list."""

    at: str
    total: int
    items: list[ReportItem]


@router.get("/system/library-report", response_model=LibraryReport)
def library_report_summary(rt: Runtime) -> dict[str, Any]:
    """Return the counts of the last report and how well each side was known."""
    try:
        report = library_report.load(rt.paths)
    except (OSError, ValueError):
        return {"problem": DAMAGED}
    if report is None:
        return {}
    groups = [{"kind": kind, "group": group, "titles": got.get("titles"), "rows": got.get("total"), "episodes": got.get("episodes")}
              for kind in library_report.KINDS for group in library_report.GROUPS
              for got in (report["groups"][kind].get(group) or {},)]  # fmt: skip
    return {"at": report["at"], "groups": groups, "not_on_share": report["not_on_share"],
            "upcoming": sum(report["upcoming"].values()),
            "sides": [{"app": app, "name": name, **report["sides"][app]} for app, name in library_report.NAMES.items()]}  # fmt: skip


@router.get("/system/library-report/items", response_model=ReportPage)
def library_report_items(
    rt: Runtime, kind: Kind, group: Group,
    offset: Annotated[int, Query(ge=0, le=library_report.MAX_ROWS)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:  # fmt: skip
    """Return one page of a group; 404 without a report, 409 for a group that could not be compared."""
    try:
        report = library_report.load(rt.paths)
    except (OSError, ValueError):
        raise ApiError(ErrorCode.CONFLICT, DAMAGED) from None
    if report is None:
        raise ApiError(ErrorCode.NOT_FOUND, "there is no library report yet")
    if (got := report["groups"][kind].get(group)) is None:
        raise ApiError(ErrorCode.CONFLICT, "this was not compared: one side was not known")
    return {"at": report["at"], "total": len(got["rows"]), "items": got["rows"][offset:offset + limit]}


@router.post("/system/library-report", response_model=JobAccepted, status_code=202)
def library_report_start(rt: Runtime, response: Response) -> dict[str, int]:
    """Start ``storage.library_report``; a second one while it runs is a 409 ``job_conflict``."""
    return accepted(response, rt.runner.submit(library_report.KIND, {}, actor="operator"))
