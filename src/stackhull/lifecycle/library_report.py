"""The ``storage.library_report`` job: where the local files in Radarr and Sonarr and the streamed copies in Mycelium differ.

It only looks. Radarr and Sonarr get ``GET`` requests alone (the hook context in ``check`` mode refuses any other), and
Mycelium's side is read with ``mycelium_list``, so no file on its share is opened or looked at. The answer goes to
``library-report.json``, which the panel shows page by page. There is no schedule: the operator starts it.

Titles are compared by IMDb id, and episodes by season and number too; never by name. What is not known is no gap: a group
is left out when a side it needs is away, and a title without a usable id, an episode whose file names another one, a series
Sonarr gave no answer about, a title that Mycelium lists but does not have on its share, and one that is not out yet are only
counted. Without Mycelium's list nothing can be compared: the job fails and the last report stays.

The file holds names, years and numbers. Ids, paths, hashes and Mycelium's token never get there.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from typing import Any, Literal

from pydantic import BaseModel

from stackhull.core import naming
from stackhull.core.atomic import atomic_write
from stackhull.core.db import now_iso
from stackhull.core.jobs import JobCancelled, JobContext, register_kind
from stackhull.lifecycle import copy_tag, hookctx, records, virtual_library as library
from stackhull.storage import virtual_view as view

KIND = "storage.library_report"
STATE = "library-report.json"
VERSION = 1
LOCK = "library-report-mount.lock"  # its own, so that a run of the virtual library or the tag at the same time goes on
KINDS = {"films": "radarr", "series": "sonarr"}
NAMES = {"mycelium": "Mycelium", "radarr": "Radarr", "sonarr": "Sonarr"}
GROUPS = {
    "local_only": "a local file, but no streamed copy",
    "stream_only": "a streamed copy, but not found in Radarr or Sonarr",
    "neither": "in Radarr or Sonarr, with no local file and no streamed copy",
    "failed": "a streamed copy that did not play the last time",
    "unopened": "a streamed copy that was never opened",
}
# How well a side is known. ``partial``: Sonarr gave no answer about some of its series.
OK, PARTIAL, STOPPED, MISSING, UNKNOWN = "ok", "partial", "stopped", "missing", "unknown"
_RANK = {"upcoming": 0, "none": 1, "file": 2}  # of a title that is listed twice, the most that is said about it counts
MAX_ROWS = 10_000  # rows kept for one group; the counts are always of all of them
MAX_TITLE = 200
_UNSAID = ("", "unknown")  # what Mycelium's note says while it does not know whether a title plays

Number = tuple[int, int] | None  # season and episode; ``None``: a film
Part = tuple[str, Number]  # the IMDb id of the film or the series, and which part of it
Group = Literal["local_only", "stream_only", "neither", "failed", "unopened"]


class SideFacts(BaseModel):
    """How well one app's side is known. ``why`` says what is missing."""

    state: Literal["ok", "partial", "stopped", "missing", "unknown"]
    why: str | None
    titles: int | None  # films and series; null while the side is not known
    unmatched: int  # titles without a usable id or number, a series once: what could not be matched is in no group
    unchecked: int  # series without an answer: in no group


class ReportItem(BaseModel):
    """A film, or one season of a series: ``episodes`` of its ``of`` are in the group."""

    title: str
    year: int | None
    season: int | None
    episodes: int | None
    of: int | None


class ReportUpcoming(BaseModel):
    """Films and episodes that are not out yet, without a file or a copy: in no group. Null: that side is not known."""

    films: int | None
    series: int | None


class _Rows(BaseModel):
    titles: int
    episodes: int
    total: int
    rows: list[ReportItem]


class _Sides(BaseModel):
    mycelium: SideFacts
    radarr: SideFacts
    sonarr: SideFacts


class _Groups(BaseModel):
    films: dict[Group, _Rows]
    series: dict[Group, _Rows]


class _File(BaseModel):
    """The whole report, as the file has it."""

    version: Literal[1]
    at: str
    sides: _Sides
    groups: _Groups
    upcoming: ReportUpcoming
    not_on_share: int


@dataclass
class Side:
    """What is known about Mycelium, Radarr or Sonarr."""

    state: str = OK
    why: str | None = None
    titles: int | None = None
    unmatched: int = 0  # titles without a usable id or number; a series counts once
    unchecked: int = 0  # series without an answer
    has: dict[Part, str] = field(default_factory=dict)  # file | none | upcoming; Mycelium: ok | failed | unopened
    names: dict[str, tuple[str, int | None]] = field(default_factory=dict)
    apart: set[Part] = field(default_factory=set)  # Mycelium: listed, but not on its share
    unclear: set[Part] = field(default_factory=set)  # Mycelium: episodes of a file that names others than its list does
    unknown: set[str] = field(default_factory=set)  # series without an answer

    @property
    def known(self) -> bool:
        """Say whether its titles can be compared."""
        return self.state in (OK, PARTIAL)


def _name(title: Any, year: Any) -> tuple[str, int | None]:
    return " ".join(str(title or "").split())[:MAX_TITLE] or "(no title)", year if type(year) is int and year > 0 else None


# ---------------------------------------------------------------- the streamed side


def _verdict(row: view.Row, raw: Mapping[str, Any], notes: Mapping[str, tuple[Any, Any]]) -> str:
    """Say how a streamed copy did when it was last opened; no note is no failure, as Mycelium deletes them after 14 days."""
    status, last_ok = notes.get(copy_tag._key(row), (None, None))
    said = str(status or "").strip().lower()
    if said not in (*_UNSAID, "playable"):
        return "failed"
    return "ok" if said == "playable" or last_ok or copy_tag._measured(raw["spore_tracks"]) is not None else "unopened"


def _streamed(rt: Any) -> dict[str, Side]:
    """Return Mycelium's films and series; ``Hold``: they are not known now."""
    out = {"films": Side(titles=0), "series": Side(titles=0)}
    lost: dict[str, set[str]] = {"films": set(), "series": set()}
    listed, there, notes = library.mycelium_list(rt, ("spore_tracks",), LOCK)
    for row, raw in listed:
        imdb = (row.ids if row else view.ids_of(imdb=raw["imdb_id"])).get("imdb")
        season, episode = (row.season, row.episode) if row else (library._number(raw[k]) for k in ("season", "episode"))
        film = row.kind == "movie" if row else season is None and episode is None
        kind = "films" if film else "series"
        side = out[kind]
        if not imdb or (not film and (season is None or episode is None)):
            lost[kind].add(imdb or (row.title if row else view._FIRST.split(str(raw["title"] or ""), maxsplit=1)[0].strip()))
            continue
        if row and not film:
            named, maybe = view.episodes(row.file)
            if named - {(season, episode)}:  # as in ``copy_tag._refusal``: what this file holds is not certain
                side.unclear |= {(imdb, number) for number in named | maybe | {(season, episode)}}
                lost[kind].add(imdb)
                continue
        part: Part = (imdb, None if film else (season, episode))
        if row is None or row.exact not in there:
            side.apart.add(part)
            continue
        verdict = _verdict(row, raw, notes)
        if part not in side.has or side.has[part] == "unopened":  # listed twice: opened once is opened
            side.has[part] = verdict
        side.names.setdefault(imdb, _name(row.title, row.year))
    for kind, side in out.items():
        side.apart -= side.has.keys()
        side.titles, side.unmatched = len(side.names), len(lost[kind])
    return out


def _safe(exc: Exception) -> str:
    """Say why Mycelium's side is not known; a reason that may hold a path is left to the doctor."""
    if not isinstance(exc, library.Hold):
        return f"its titles are not known ({type(exc).__name__})"
    return str(exc) if "/" not in str(exc) else f"its list or its share cannot be read; `{naming.cmd('doctor')}` says more"


# ---------------------------------------------------------------- the local side


def _upcoming(episode: Mapping[str, Any], now: datetime) -> bool:
    """Say whether an episode is not out yet; one without a date is not either."""
    try:
        at = datetime.fromisoformat(str(episode.get("airDateUtc")))
    except ValueError:
        return True
    return (at if at.tzinfo else at.replace(tzinfo=UTC)) > now


def _note(out: Side, part: Part, have: str) -> bool:
    """Write down what an app has of a part, unless more is known about it already; say whether it was."""
    if part in out.has and _RANK[have] <= _RANK[out.has[part]]:
        return False
    out.has[part] = have
    return True


def _films(http: Any, out: Side) -> None:
    for item in copy_tag._list(http, "movie"):
        if type(item.get("hasFile")) is not bool:
            raise copy_tag.Incomplete("no complete answer to movie: a film that does not say whether it has a file")
        out.titles = (out.titles or 0) + 1
        imdb = view.ids_of(imdb=item.get("imdbId")).get("imdb")
        if not imdb:
            out.unmatched += 1
            continue
        if _note(out, (imdb, None), "file" if item["hasFile"] else "upcoming" if item.get("isAvailable") is False else "none"):
            out.names[imdb] = _name(item.get("title"), item.get("year"))


def _episodes(http: Any, show: int, now: datetime) -> dict[tuple[int, int], str]:
    """Return what Sonarr has of each episode of a series; no episodes at all is no answer."""
    have: dict[tuple[int, int], str] = {}
    for e in copy_tag._list(http, f"episode?seriesId={show}"):
        number = e.get("seasonNumber"), e.get("episodeNumber")
        if type(number[0]) is not int or type(number[1]) is not int or "episodeFileId" not in e:
            raise copy_tag.Incomplete("no complete answer to episode: one without its number or its file")
        have[number[0], number[1]] = "file" if e["episodeFileId"] else "upcoming" if _upcoming(e, now) else "none"
    if not have:
        raise copy_tag.Incomplete("it lists no episodes")
    return have


def _series(ctx: JobContext, http: Any, out: Side) -> None:
    items, now, why = copy_tag._list(http, "series"), datetime.now(UTC), Counter()
    out.titles = len(items)
    for at, item in enumerate(items):
        ctx.check_cancel()
        ctx.progress(int(100 * at / len(items)))
        imdb = view.ids_of(imdb=item.get("imdbId")).get("imdb")
        if not imdb:
            out.unmatched += 1
            continue
        out.names[imdb] = _name(item.get("title"), item.get("year"))
        try:
            found = _episodes(http, item["id"], now)
        except JobCancelled:
            raise
        except Exception as exc:  # nothing is known about this series, so it is in no group; the others go on
            why[copy_tag._why(exc)] += 1
            out.unknown.add(imdb)
            continue
        for number, have in found.items():
            _note(out, (imdb, number), have)
    if why:
        out.unchecked = sum(why.values())
        out.state = PARTIAL if out.has else UNKNOWN  # no series at all has an answer: a count of 0 would be a guess
        out.why = f"no answer about {out.unchecked} series: " + "; ".join(why)


def _local(ctx: JobContext, app: str) -> Side:
    """Return what Radarr or Sonarr has; it is only asked, never told anything."""
    out = Side()
    hook = hookctx.build_context(ctx, app, mode="check", transport=partial(hookctx._transport, limit=copy_tag.ANSWER_MAX))
    hook.arm(copy_tag.BUDGET_S)
    hook.http.headers["X-Api-Key"] = hook.secrets.get("api_key").reveal()
    if app == "radarr":
        _films(hook.http, out)
    else:
        _series(ctx, hook.http, out)
    out.titles = out.titles or 0
    return out


# ---------------------------------------------------------------- the comparison


def _group(found: Collection[Part], every: Collection[Part], names: Mapping[str, tuple[str, int | None]]) -> dict[str, Any]:
    """Count some films or episodes, one row for a film or a season; ``of``: how many of ``every`` that season has."""
    season = lambda part: (part[0], part[1][0] if part[1] else None)  # noqa: E731
    total = Counter(map(season, every))
    rows = [{"title": names[imdb][0], "year": names[imdb][1], "season": n, "episodes": count if n is not None else None,
             "of": total[imdb, n] if n is not None else None}
            for (imdb, n), count in Counter(map(season, found)).items()]  # fmt: skip
    rows.sort(key=lambda r: (r["title"].casefold(), r["year"] or 0, r["season"] or 0))
    return {"titles": len({imdb for imdb, _ in found}), "episodes": sum(1 for _, n in found if n), "total": len(rows),
            "rows": rows[:MAX_ROWS]}  # fmt: skip


def _compare(local: Side, streamed: Side) -> dict[str, dict[str, Any]]:
    """Return the groups that can be told; one that needs a side that is not known is not there."""
    names, copies, out = {**streamed.names, **local.names}, streamed.has.keys(), {}
    if local.known:
        has = {part: have for part, have in local.has.items() if part[0] not in local.unknown}
        files, gone = {p for p, have in has.items() if have == "file"}, copies | streamed.apart | streamed.unclear
        out["local_only"] = _group(files - gone, files, names)
        out["stream_only"] = _group({p for p in copies if p not in has and p[0] not in local.unknown}, copies, names)
        out["neither"] = _group({p for p, have in has.items() if have == "none"} - gone,
                                {p for p, have in has.items() if have != "upcoming"}, names)  # fmt: skip
    for verdict in ("failed", "unopened"):
        out[verdict] = _group({p for p, said in streamed.has.items() if said == verdict}, copies, names)
    return out


# ---------------------------------------------------------------- the run


def _state(rt: Any, app: str) -> Side | None:
    """Return a side that needs no question: the app is not installed or is stopped."""
    if app not in records.installed_apps(rt.db):
        return Side(MISSING, "it is not installed")
    return None if records.wants_running(rt.db, app) else Side(STOPPED, "it is stopped")


def _copies(rt: Any) -> dict[str, Side]:
    """Return the streamed side; a ``RuntimeError`` ends the job, so that the last good report stays."""
    why = away.why if (away := _state(rt, "mycelium")) else None
    if not why and not rt.settings.paths.virtual_root:
        why = "the virtual media folder is not set; set it under Settings, Storage"
    if not why:
        try:
            return _streamed(rt)
        except JobCancelled:
            raise
        except Exception as exc:  # whatever it was: its titles are not known
            why = _safe(exc)
    raise RuntimeError(f"no report was made, as the streamed copies in Mycelium are not known: {why}. An earlier report stays as it is")


def _side(side: Side, *more: Side) -> dict[str, Any]:
    known = [s.titles for s in (side, *more) if s.titles is not None]
    return {"state": side.state, "why": side.why, "titles": sum(known) if known and side.known else None,
            "unmatched": sum(s.unmatched for s in (side, *more)), "unchecked": side.unchecked}  # fmt: skip


def _job(ctx: JobContext, params: dict[str, Any]) -> None:
    rt, at = ctx.runtime, now_iso()
    ctx.step("read Mycelium's list")
    streamed = _copies(rt)
    sides, groups, upcoming = {"mycelium": _side(*streamed.values())}, {}, {}
    for kind, app in KINDS.items():
        ctx.step(f"read the titles of {NAMES[app]}")
        local = _state(rt, app)
        if local is None:
            try:
                local = _local(ctx, app)
            except JobCancelled:
                raise
            except Exception as exc:  # the other app still gets its turn
                local = Side(UNKNOWN, copy_tag._why(exc))
        sides[app], groups[kind] = _side(local), _compare(local, streamed[kind])
        upcoming[kind] = sum(have == "upcoming" and part not in streamed[kind].has
                             for part, have in local.has.items()) if local.known else None  # fmt: skip
    report = {"version": VERSION, "at": at, "sides": sides, "groups": groups, "upcoming": upcoming,
              "not_on_share": sum(len(s.apart) for s in streamed.values())}  # fmt: skip
    atomic_write(rt.paths.root / STATE, json.dumps(report, sort_keys=True).encode(), 0o600)
    for app, side in sides.items():
        ctx.log(f"{NAMES[app]}: " + (side["why"] or f"{side['titles']} titles")
                + (f"; {side['unmatched']} could not be matched" if side["unmatched"] else ""))  # fmt: skip
    for kind, found in groups.items():
        for group, words in GROUPS.items():
            got = found.get(group)
            count = "not known" if got is None else str(got["titles"]) + (f" ({got['episodes']} episodes)" if kind == "series" else "")
            ctx.log(f"{kind}, {words}: {count}")


def load(paths: Any) -> dict[str, Any] | None:
    """Return the last report, or ``None`` when there is none; a damaged or unreadable one raises."""
    try:
        text = (paths.root / STATE).read_bytes()
    except FileNotFoundError:
        return None
    return _File.model_validate_json(text).model_dump()  # pydantic's ``ValidationError`` is a ``ValueError``


register_kind(KIND, _job, locks=lambda params, runtime: [], single_flight=True)
