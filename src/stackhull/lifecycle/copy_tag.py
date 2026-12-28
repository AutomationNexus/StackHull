"""The ``storage.copy_tag`` job: the tag ``virtual-ready`` in Radarr and Sonarr, only while a good streamed copy exists.

StackHull deletes nothing with it. The operator's own Maintainerr rules can require the tag before they delete a local
file, so a wrong one can cost somebody the only good copy. Hence what is not known counts as "no copy". A title gets the
tag when everything was right in two runs in a row, and loses it in the first run in which something is not. The label
belongs to StackHull: one that somebody set by hand goes too.

The streamed side is Mycelium's own list and the folder names of its share. No file on the share is opened or even looked
at, because the first look at a title adds it at the provider again. ``duration_s`` is the length Mycelium measured when a
title was played for the first time. It never measures again, also not after it swapped the release, so the length counts
only with the release (``info_hash``) that StackHull first saw it with. A swap during playback also empties ``quality``.

Radarr or Sonarr without a complete answer is left as it is until the next run, and the doctor says so. After the setting
is switched off the job takes its tag away everywhere, and tries that again until it worked.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from typing import Any

from stackhull.core import activity, naming
from stackhull.core.atomic import atomic_write
from stackhull.core.checks import CheckContext, CheckResult, register_check
from stackhull.core.db import now_iso
from stackhull.core.jobs import JobConflict, JobContext, register_kind
from stackhull.lifecycle import hookctx, records, virtual_library as library
from stackhull.storage import virtual_view as view

KIND = "storage.copy_tag"  # the job, its schedule, its activity row and its doctor check
LABEL = "virtual-ready"
STATE = "copy-tag.json"
LOCK = "copy-tag-mount.lock"  # its own: a run of the virtual library at the same time must not cost every title its tag
EVERY_S, JITTER_S, STALE_S = 3600, 120, 3 * 3600
ANSWER_MAX = 64 * 1024 * 1024  # Radarr sends every film in one answer, several kB each
BUDGET_S = 900.0  # Sonarr needs two requests for each series
SAMPLES = 20
ARRS = {"radarr": ("movie", "movieIds"), "sonarr": ("series", "seriesIds")}  # app -> its list, the ids in a change
_LENGTH = re.compile(r"(?:([0-9]+):)?([0-9]{1,2}):([0-9]{2})(?:\.[0-9]+)?")


class Incomplete(ValueError):
    """Radarr or Sonarr gave no complete answer, so nothing is written there."""


@dataclass
class Copies:
    """The good streamed copies: IMDb id -> their lengths in seconds; none at all while anything about them is unknown."""

    films: dict[str, list[float]] = field(default_factory=dict)
    shows: dict[str, dict[tuple[int, int], list[float]]] = field(default_factory=dict)
    seen: dict[str, Any] = field(default_factory=dict)  # row of the list -> [length, the release it was first seen with]
    refused: Counter[str] = field(default_factory=Counter)  # why a title of the list does not count -> how many

    def of(self, app: str) -> Mapping[str, Any]:
        """Return the copies that count for Radarr (films) or for Sonarr (series)."""
        return self.films if app == "radarr" else self.shows


# ---------------------------------------------------------------- state


def _load(paths: Any) -> dict[str, Any]:
    """Return the record of the last runs; a damaged or unreadable one raises, as nobody knows then what was seen before."""
    try:
        state = json.loads((paths.root / STATE).read_bytes())
    except FileNotFoundError:
        return {}
    if not isinstance(state, dict) or not all(isinstance(state.get(k, {}), dict) for k in ("seen", "runs")) or not all(
            isinstance(r, dict) for r in state.get("runs", {}).values()):  # fmt: skip
        raise ValueError("not a record")
    return state


def _save(rt: Any, state: Mapping[str, Any]) -> None:
    atomic_write(rt.paths.root / STATE, json.dumps(state, sort_keys=True).encode(), 0o600)


def _on(settings: Any) -> bool:
    return bool(settings.paths.virtual_root and settings.paths.virtual_ready_tag)


def _settled(state: Mapping[str, Any]) -> bool:
    """Say whether no tag of ours can be left: it was never on, or the last removal worked."""
    return not state or state.get("clean") is True


# ---------------------------------------------------------------- the streamed side


def _measured(tracks: Any) -> float | None:
    """Return ``duration_s`` of what Mycelium's probe wrote down; ``None``: it never measured the real stream."""
    try:
        length = json.loads(tracks)["duration_s"]
        return float(length) if not isinstance(length, bool) and math.isfinite(length) and length > 0 else None
    except (LookupError, TypeError, ValueError, OverflowError):
        return None


def _copies(rt: Any, before: Mapping[str, Any]) -> Copies:
    """Return the copies that can stand in for a local file; ``Hold``: that is not known now."""
    rows, there = library.mycelium_list(rt, ("id", "spore_tracks", "quality", "info_hash"), LOCK)
    out = Copies()
    paths, owners = Counter((row.exact, row.file) for row, _ in rows), {}
    for row, _ in rows:  # a film or show folder belongs to one title
        owners.setdefault(_home(row), set()).update(row.ids.values())
    for row, raw in rows:
        key, length, release = str(raw["id"]), _measured(raw["spore_tracks"]), str(raw["info_hash"] or "").lower()
        if length is not None:
            old = before.get(key)
            known = isinstance(old, list) and len(old) == 2 and old[0] == length
            out.seen[key] = old if known else [length, release if raw["quality"] is not None else None]
        if why := _refusal(row, there, twice=paths[row.exact, row.file] > 1 or len(owners[_home(row)]) > 1):
            out.refused[why] += 1
        elif length is None:
            out.refused["never opened, so its length is not known"] += 1
        elif raw["quality"] is None or not release or out.seen[key][1] != release:
            out.refused["its release was swapped after its length was measured"] += 1
        elif row.kind == "movie":
            out.films.setdefault(row.ids["imdb"], []).append(length)
        else:
            show = out.shows.setdefault(row.ids["imdb"], {})
            show.setdefault((int(row.season or 0), int(row.episode or 0)), []).append(length)
    return out


def _home(row: view.Row) -> str:
    return "/".join(str(row.exact).split("/")[:2])


def _refusal(row: view.Row, there: set[str], *, twice: bool) -> str | None:
    if "imdb" not in row.ids:
        return "it has no IMDb id"
    if twice:
        return "another title has the same folder or file"
    if row.kind == "episode" and (row.season is None or row.episode is None
                                  or view.episodes(row.file)[0] - {(row.season, row.episode)}):  # fmt: skip
        return "its season and episode are not clear"
    return None if row.exact in there else "it is not on the mount"


# ---------------------------------------------------------------- the local side


def _list(http: Any, path: str) -> list[dict[str, Any]]:
    res = http.get(f"/api/v3/{path}")
    items = res.json() if res.status == 200 else None
    if not isinstance(items, list) or any(not isinstance(i, dict) or type(i.get("id")) is not int for i in items):
        raise Incomplete(f"no complete answer to {path.partition('?')[0]} (HTTP {res.status})")
    return items


def _change(http: Any, method: str, path: str, body: dict[str, Any]) -> Any:
    res = http.request(method, f"/api/v3/{path}", json=body)
    if not 200 <= res.status < 300:
        raise Incomplete(f"the change was refused ({path}, HTTP {res.status})")
    return res


def _seconds(file: Any) -> int | None:
    """Return the length the app measured for a local file (``1:42:07`` or ``42:07``)."""
    info = file.get("mediaInfo") if isinstance(file, dict) else None
    hit = _LENGTH.fullmatch(str(info.get("runTime") or "")) if isinstance(info, dict) else None
    return (int(hit[1] or 0) * 3600 + int(hit[2]) * 60 + int(hit[3]) or None) if hit else None


def _same_length(file: Any, copies: Iterable[float], *, film: bool) -> bool:
    local = _seconds(file)
    if local is None:
        return False
    room = min(local * 0.02, 180) if film else max(local * 0.03, 60)
    return any(abs(local - length) <= room for length in copies)


def _whole_series(http: Any, show: int, copies: Mapping[tuple[int, int], list[float]]) -> bool:
    """Say whether every local file of the series is one ordinary episode with a good copy."""
    files = {f["id"]: f for f in _list(http, f"episodefile?seriesId={show}")}
    holds: dict[int, list[tuple[Any, Any]]] = {}
    for e in _list(http, f"episode?seriesId={show}"):
        if e.get("episodeFileId"):
            holds.setdefault(e["episodeFileId"], []).append((e.get("seasonNumber"), e.get("episodeNumber")))
    return bool(files) and holds.keys() == files.keys() and all(
        len(numbers) == 1 and numbers[0][0] != 0 and _same_length(files[f], copies.get(numbers[0], ()), film=False)
        for f, numbers in holds.items())  # fmt: skip


def _good(ctx: JobContext, http: Any, app: str, items: list[dict[str, Any]], copies: Copies) -> dict[str, int]:
    """Return IMDb id -> the app's own id of every title whose local files all have a good copy."""
    ids = [(view.ids_of(imdb=i.get("imdbId")).get("imdb"), i) for i in items]
    times, out = Counter(imdb for imdb, _ in ids), {}
    for imdb, item in ids:
        if imdb not in copies.of(app) or times[imdb] > 1:
            continue
        if app == "radarr":
            good = item.get("hasFile") is True and _same_length(item.get("movieFile"), copies.films[imdb], film=True)
        else:
            ctx.check_cancel()
            good = _whole_series(http, item["id"], copies.shows[imdb])
        if good:
            out[imdb] = item["id"]
    return out


def _sync(ctx: JobContext, app: str, copies: Copies, runs: dict[str, dict[str, int]], before: Mapping[str, Any]) -> (
        tuple[int, int, int]):  # fmt: skip
    """Bring the tag in one app in line; return how many titles have it, and how many got and lost it."""
    path, ids = ARRS[app]
    hook = hookctx.build_context(ctx, app, mode="reconcile", transport=partial(hookctx._transport, limit=ANSWER_MAX))
    hook.arm(BUDGET_S)
    http = hook.http
    http.headers["X-Api-Key"] = hook.secrets.get("api_key").reveal()
    tag = next((t["id"] for t in _list(http, "tag") if str(t.get("label")).lower() == LABEL), None)
    if tag is None and not copies.of(app):
        runs[app] = {}
        return 0, 0, 0
    items = _list(http, path)
    if any(not isinstance(i.get("tags"), list) for i in items):
        raise Incomplete(f"no complete answer to {path}: a title without its tags")
    good = _good(ctx, http, app, items, copies)
    runs[app] = {imdb: 2 if imdb in before else 1 for imdb in good}
    want = {good[imdb] for imdb, n in runs[app].items() if n == 2}
    have = {i["id"] for i in items if tag in i["tags"]}
    names = {i["id"]: str(i.get("title")) for i in items}
    for word, sign, some in (("remove", "-", have - want), ("add", "+", want - have)):  # what may go wrong comes first
        if not some:
            continue
        if tag is None:
            tag = _change(http, "POST", "tag", {"label": LABEL}).json()["id"]
        _change(http, "PUT", f"{path}/editor", {ids: sorted(some), "tags": [tag], "applyTags": word})
        for item in sorted(some)[:SAMPLES]:
            ctx.log(f"{sign} {names[item]}")
        if len(some) > SAMPLES:
            ctx.log(f"{sign} ... and {len(some) - SAMPLES} more")
    return len(want), len(want - have), len(have - want)


# ---------------------------------------------------------------- the run


def _job(ctx: JobContext, params: dict[str, Any]) -> None:
    rt, on = ctx.runtime, _on(ctx.runtime.settings)
    broken, unreadable, last = "", False, {}
    try:
        last = _load(rt.paths)
    except ValueError:
        broken = f"{STATE} was damaged and was started again; a title gets the tag back after two good runs"
    except OSError as exc:
        broken, unreadable = f"{STATE} cannot be read ({exc.strerror or type(exc).__name__}), so no title keeps the tag", True
    if not on and not broken and _settled(last):
        ctx.log(f"the tag {LABEL} is off; nothing to do")
        return
    copies, why, hint = Copies(), broken, ""
    if on and not unreadable:
        try:
            copies = _copies(rt, last.get("seen", {}))
        except library.Hold as exc:
            why, hint = "; ".join(filter(None, (broken, f"{exc}, so no title keeps the tag"))), exc.hint
        except Exception as exc:  # whatever it was: it is not known what can be streamed. Only the type, never a value
            copies, why = Copies(), f"what can be streamed is not known ({type(exc).__name__}), so no title keeps the tag"
        try:  # before a tag is set: a crash keeps the duty to remove it
            _save(rt, {**last, "clean": False, "seen": copies.seen or last.get("seen", {})})
        except OSError as exc:
            copies, why = Copies(), f"{STATE} cannot be written ({exc.strerror or type(exc).__name__}), so no title keeps the tag"
        for reason, n in copies.refused.most_common():
            ctx.log(f"{n} in Mycelium do not count: {reason}")
    runs: dict[str, dict[str, int]] = {}
    counts, added, removed, failed = {}, 0, 0, []
    installed = records.installed_apps(rt.db)
    for app in (a for a in ARRS if a in installed):
        name, before = rt.registry.get(app).name, last.get("runs", {}).get(app, {})
        # when this app gives no answer: a title keeps its two good runs only while it still can be streamed
        runs[app] = {imdb: 2 for imdb, n in before.items() if n == 2 and imdb in copies.of(app)}
        try:
            if not records.wants_running(rt.db, app):
                raise Incomplete("it is stopped")
            counts[app], new, gone = _sync(ctx, app, copies, runs, before)
            added, removed = added + new, removed + gone
        except library._UNREADABLE as exc:
            failed.append(f"the tags in {name} may be out of date: "
                          + (str(exc) if isinstance(exc, Incomplete) else f"no complete answer ({type(exc).__name__})"))
    why = "; ".join(filter(None, (why, *failed))) or None
    ctx.log(f"{sum(counts.values())} titles have the tag {LABEL}; {added} got it, {removed} lost it" + (f"; {why}" if why else ""))
    if added or removed or why != last.get("problem"):
        ctx.mark_acted()
        activity.record(rt.db, actor="system", action=KIND, target=LABEL, detail={
            "ok": not why, "added": added, "removed": removed, **({"error": why} if why else {})})  # fmt: skip
    if on and not unreadable:
        _save(rt, {"clean": False, "seen": copies.seen or last.get("seen", {}), "runs": runs, "counts": counts,
                   "at": now_iso(), "problem": why, "hint": hint})  # fmt: skip
    elif not on:
        _save(rt, {"clean": not failed, "seen": last.get("seen", {}), "problem": "; ".join(failed) or None})
    if broken:  # a job that succeeds would not show that something was wrong
        raise RuntimeError(broken)


def _tick(rt: Any) -> int | None:
    if not _on(rt.settings):
        try:
            if _settled(_load(rt.paths)):
                return None
        except (OSError, ValueError):  # nobody knows whether a tag is left
            pass
    try:
        return rt.runner.submit(KIND, {}, actor="scheduler")
    except JobConflict:  # the last one still runs
        return None


def register_schedule(scheduler: Any) -> None:
    """Every hour, also while the setting is off: then a tick only asks whether tags are left to remove."""
    from stackhull.core.scheduler import Interval

    scheduler.register(KIND, Interval(EVERY_S, jitter=JITTER_S, catch_up=True), _tick)


# ---------------------------------------------------------------- the doctor


def _age(at: Any) -> float:
    try:
        return (datetime.now(UTC) - datetime.fromisoformat(str(at))).total_seconds()
    except (TypeError, ValueError):
        return float("inf")


def check_copy_tag(ctx: CheckContext) -> CheckResult | None:
    """Say how the last run went; silent once the setting is off and the tag is gone."""
    if ctx.paths is None or ctx.db is None:
        return None
    on, again = _on(ctx.settings), f"`{naming.cmd('schedule', 'run', KIND)}` tries again at once"
    try:
        state = _load(ctx.paths)
    except OSError as exc:
        return CheckResult(KIND, "warn", f"the tag {LABEL}: {STATE} cannot be read ({exc.strerror or type(exc).__name__}), so "
                           "no title keeps it", "look at the owner and the rights of that file")  # fmt: skip
    except ValueError:
        return CheckResult(KIND, "warn", f"the tag {LABEL}: {STATE} is damaged", "the next run starts a new record; a title "
                           "gets the tag back after two good runs")  # fmt: skip
    if not on:
        if _settled(state):
            return None
        return CheckResult(KIND, "warn", f"the tag {LABEL} is off, but titles may still have it"
                           + (f": {state['problem']}" if state.get("problem") else ""),
                           f"switch off the Maintainerr rules that use it; it is tried every hour until it worked, and {again}",
                           {"on": False})  # fmt: skip
    counts = state.get("counts") or {}
    facts = {"on": True, "last_run": state.get("at"), "films": counts.get("radarr"), "series": counts.get("sonarr")}
    if not state.get("at"):
        return CheckResult(KIND, "ok", f"the tag {LABEL} is on; the first run comes within the hour", data=facts)
    if state.get("problem"):
        return CheckResult(KIND, "warn", f"the tag {LABEL}: {state['problem']} (last run {state['at']})",
                           state.get("hint") or f"it runs every hour; {again}", facts)  # fmt: skip
    if _age(state["at"]) > STALE_S:
        return CheckResult(KIND, "warn", f"the tag {LABEL} was last checked at {state['at']}, so it may be wrong by now",
                           f"it should run every hour; {again}", facts)  # fmt: skip
    return CheckResult(KIND, "ok", f"the tag {LABEL} is on: {counts.get('radarr', 0)} films and {counts.get('sonarr', 0)} "
                       f"series have it (last run {state['at']})", data=facts)  # fmt: skip


register_kind(KIND, _job, locks=lambda params, rt: [], single_flight=True, quiet=True)
register_check(KIND, check_copy_tag, order=60, phases=["doctor"])
