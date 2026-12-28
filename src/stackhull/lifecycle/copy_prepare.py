"""Titles for the tag ``virtual-ready``: give some local titles a streamed copy, and open that copy once.

``copy_tag`` counts a copy only when Mycelium has measured it, and Mycelium measures when a title is opened. With "Local
files first" Plex plays the local file, so nobody opens the copy, and an old title that is on no list never gets one. This
part of the tag job does both, for the titles of one Maintainerr collection, or of one with films and one with series. Which
titles are old enough, not watched and not to be kept is Maintainerr's to decide: this module reads the members and nothing
else. With two collections all of both is read before anything is decided, so when one cannot be read nothing starts and no
title counts as gone. They share every limit, the record and the pause.

It adds nothing to the judgement either. A title is ready when ``copy_tag`` says so of every copy it needs; that module
then sets the tag, or does not, for example because the lengths differ.

Slow on purpose, as TorBox flags accounts that add many titles or keep a cache warm:

* a few titles a day (``virtual_ready_daily``), the largest first, films and series in turn, and nothing while TorBox's last
  hour has 30 adds. The count is Mycelium's own plus what StackHull started (``add_budget``);
* a copy is opened once. ``copy-prepare.json`` notes it before the call, so a crash does not open it again. A title that
  failed waits 90 days, and one that is ready is never opened again;
* a rate limit, a refused sign-in or an answer that is not understood stops everything for a day.

Mycelium takes only releases that TorBox has cached when a title is *added*. When it is *opened* Mycelium does not check
again and could make TorBox download one that has gone from its cache since. So the hook asks right before it opens a copy
("size", which adds nothing). That makes the gap a moment, and does not close it.

It writes to no other app than Mycelium, reads no file on the mount, and deletes nothing.
"""

from __future__ import annotations

import json
import math
import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from itertools import zip_longest
from typing import Any

from stackhull.core import activity
from stackhull.core.atomic import atomic_write
from stackhull.core.checks import CheckContext, CheckResult, register_check
from stackhull.core.jobs import JobCancelled, JobContext
from stackhull.lifecycle import add_budget, copy_tag, records, virtual_library
from stackhull.lifecycle.hookctx import run_phase
from stackhull.storage import virtual_view as view

KIND, STATE = "storage.copy_prepare", "copy-prepare.json"
APP, PHASE, CHOOSER = "mycelium", "prepare_copies", "maintainerr"
MOST = 30  # adds in TorBox's last hour; below the 40 of the lists, which matter more
DAY_S = 86400
AGAIN_S = 7 * DAY_S  # until a title that did not qualify is looked at again; nothing was asked of Mycelium for it
FAILED_S = 90 * DAY_S  # until a title that was started and did not work out is tried again
LONGEST_S = 30 * DAY_S  # the longest wait that somebody else's ``Retry-After`` can cause
LOOKS = 48  # runs in which Mycelium may still find, show or measure a title
CHECKED = 20  # new titles looked at in one run: a series costs two questions
GAP_S = 8.0  # between two copies; Mycelium refuses eight different ones within 25 seconds
SHOWN = 10
KINDS = {"movie": ("radarr", "tmdbId"), "show": ("sonarr", "tvdbId")}  # Maintainerr's type -> the app, the id they share
NO_COPY = "Mycelium found no cached release for all of it"
OPENABLE = (copy_tag.UNOPENED, copy_tag.SILENT)  # what opening a copy can change
WAITING = {NO_COPY: NO_COPY, copy_tag.ABSENT: "its copy did not show up on the mount",
           copy_tag.UNOPENED: "Mycelium could not measure its copy", copy_tag.SILENT: "Mycelium did not note that its copy plays"}  # fmt: skip


@dataclass(frozen=True)
class Title:
    """One title for the hook, which adds it or opens its copies."""

    id: str
    kind: str  # Mycelium's word: movie or tv
    imdb: str
    tmdb: int
    name: str
    # the copies it needs, as ``copy_tag`` names them, each with the codes of the original language when that will do too
    needed: Mapping[str, list[str]]
    opens: tuple[tuple[str, str], ...] = ()  # those to open now, each with its row in Mycelium; none: the title is to be added


# ---------------------------------------------------------------- the record


def _load(paths: Any, now: float) -> dict[str, Any]:
    """Return the record; ``ValueError`` for a damaged one, as nobody knows then what was opened before."""
    try:
        state = json.loads((paths.root / STATE).read_bytes())
    except FileNotFoundError:
        return {"titles": {}, "until": 0.0, "why": ""}
    try:
        for t in state["titles"].values():
            if t["step"] not in ("busy", "ready", "left") or not isinstance(t["name"], str):
                raise ValueError("not a record")
            # a clock that was set back must not make a wait longer than it was meant to be
            t["until"], t["begun"] = min(_time(t["until"]), now + FAILED_S), min(_time(t["begun"]), now)
            t["looks"], t["opened"] = int(t["looks"]), [*map(str, t["opened"])]
            t["needed"] = {key: [*map(str, more)] for key, more in t["needed"].items()}
        state["until"], state["why"] = min(_time(state["until"]), now + LONGEST_S), str(state["why"])
    except (AttributeError, KeyError, TypeError, OverflowError):
        raise ValueError("not a record") from None
    return state


def _time(value: Any) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("not a time")
    return float(value)


class Desk:
    """What the hook gets for one run: the titles, the gate and the record, which is written at every change."""

    def __init__(self, paths: Any, state: dict[str, Any], off: Callable[[], str] = str) -> None:
        """Take the loaded ``state``; ``off`` says why nothing may start any more, by the settings as they are then."""
        self._paths, self._state, self._open, self.off = paths, state, True, off
        self.titles: list[Title] = []
        self.ready: list[str] = []  # names; what this run brought
        self.failed: dict[str, str] = {}  # name -> why
        self.left: dict[str, str] = {}

    @property
    def entries(self) -> dict[str, dict[str, Any]]:
        """Every title that was started or left out."""
        return self._state["titles"]

    @property
    def stopped(self) -> str:
        """Why nothing is asked of Mycelium for now, or ""."""
        return self._state["why"] if self._state["until"] > copy_tag._clock() else ""

    def save(self) -> None:
        """Write the record, unless the run is over (a hook that ran out of time may still have this object)."""
        if not self._open:
            raise RuntimeError("this run is over")
        atomic_write(self._paths.root / STATE, json.dumps(self._state, sort_keys=True).encode(), 0o600)

    def stop(self, why: str, wait: float = 0.0) -> None:
        """Ask nothing of Mycelium for a day, or for ``wait`` seconds when somebody asked for more; never shorten a stop."""
        until = copy_tag._clock() + min(max(DAY_S, wait), LONGEST_S)
        if until > self._state["until"]:
            self._state.update(until=until, why=why)
        self.save()

    def pause(self, why: str, wait: float = 0.0) -> None:
        """Stop for a rate limit; the other work that adds titles waits an hour then."""
        self.stop(why, wait)
        try:
            with add_budget.turn(self._paths, PHASE) as gate:
                gate.pause(why)
        except add_budget.locks.LockBusy:  # the run that has it adds titles just now, so it has to know at once
            add_budget.pause(self._paths, why)

    def ask(self, adds: int, quota: Any) -> str:
        """Take a place for ``adds`` adds; return why not, or "". ``quota`` is Mycelium's answer about the last hour.

        The gate is held for a moment only: this work can take long, and the lists must not wait for it.
        """
        if add_budget._count(quota) is None:
            self.stop("Mycelium did not say how many titles went into TorBox in the last hour")
            return self.stopped
        try:
            with add_budget.turn(self._paths, PHASE, wait=5.0) as gate:
                return gate.ask(adds, lambda: quota, MOST)
        except add_budget.locks.LockBusy:
            return "another run that adds titles is still busy"

    def begin(self, title: Title) -> dict[str, Any]:
        """Count a title for today and note it, before anything is asked of Mycelium for it."""
        if self.entries.get(title.id, {}).get("step") != "busy":
            self.entries[title.id] = _entry(title.name, "busy", begun=copy_tag._clock(), needed=dict(title.needed))
        self.save()
        return self.entries[title.id]

    def unbegun(self, title: Title) -> None:
        """Forget a title whose add was refused at the connection: Mycelium got nothing, so it costs no place of the day."""
        del self.entries[title.id]
        self.save()

    def opening(self, title: Title, key: str) -> None:
        """Note that a copy is opened now, so that it never happens twice."""
        self.begin(title)["opened"].append(key)
        self.save()

    def unopened(self, title: Title, key: str) -> None:
        """Take that note back: the connection was refused, so Mycelium did nothing."""
        self.entries[title.id]["opened"].remove(key)
        self.save()

    def later(self, title_id: str, why: str) -> None:
        """Wait one more run for something that only Mycelium or TorBox can change, but not for ever."""
        entry = self.entries[title_id]
        entry["looks"] += 1
        if entry["looks"] >= LOOKS:
            self.leave(title_id, entry["name"], why)
        self.save()

    def leave(self, title_id: str, name: str, why: str) -> None:
        """Leave a title out: for a week, or for 90 days when it was started."""
        begun = self.entries.get(title_id, {}).get("begun", 0.0)
        (self.failed if begun else self.left)[name] = why
        self.entries[title_id] = _entry(name, "left", why=why, begun=begun,
                                        until=copy_tag._clock() + (FAILED_S if begun else AGAIN_S))  # fmt: skip
        self.save()

    def sleep(self) -> None:
        """Wait between two copies."""
        time.sleep(GAP_S)

    def close(self) -> None:
        """End the run."""
        self._open = False


def _entry(name: str, step: str, **more: Any) -> dict[str, Any]:
    return {"name": name, "step": step, "why": "", "until": 0.0, "begun": 0.0, "looks": 0, "opened": [], "needed": {}, **more}


# ---------------------------------------------------------------- which titles


def _judge(desk: Desk, copies: copy_tag.Copies) -> None:
    """Look what became of the titles that were started, with what the tag job knows of their copies."""
    now = copy_tag._clock()
    for title_id, entry in list(desk.entries.items()):
        if entry["step"] == "left" and entry["until"] <= now:
            del desk.entries[title_id]
        if entry["step"] != "busy":
            continue
        whys = _whys(copies, entry["needed"])
        if final := next((w for w in whys if w and w not in WAITING), None):
            desk.leave(title_id, entry["name"], final)
        elif not any(whys):
            entry.update(step="ready", until=now, looks=0)
            desk.ready.append(entry["name"])
        elif not _opens(copies, entry["needed"], entry["opened"]):
            desk.later(title_id, WAITING[next(w for w in whys if w)])
    desk.save()


def _known(copies: copy_tag.Copies, key: str, more: list[str]) -> str:
    """Return why a copy does not count, or ""; by the tag job's own rule for the language, before it is opened for nothing."""
    why, _, marks = copies.rows.get(key, (NO_COPY, "", frozenset()))
    return copy_tag.FOREIGN if why in ("", copy_tag.SILENT) and not copy_tag.speaks(marks, copies.wanted, more) else why


def _whys(copies: copy_tag.Copies, needed: Mapping[str, list[str]]) -> list[str]:
    return [_known(copies, key, more) for key, more in needed.items()]


def _opens(copies: copy_tag.Copies, needed: Mapping[str, list[str]], opened: Any) -> tuple[tuple[str, str], ...]:
    """Return the copies to open now: none while another one is missing, as the whole title would be for nothing then."""
    whys = dict(zip(needed, _whys(copies, needed), strict=True))
    if {NO_COPY, copy_tag.ABSENT} & {*whys.values()}:
        return ()
    return tuple((key, copies.rows[key][1]) for key, why in whys.items() if why in OPENABLE and key not in opened)


def _ask(http: Any, path: str) -> list[dict[str, Any]]:
    res = http.get(path)
    rows = res.json() if res.status == 200 and res.text.strip() else None  # after an error of its own it answers 200 and nothing
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise copy_tag.Incomplete(f"Maintainerr gave no complete answer about its collections (HTTP {res.status})")
    return rows


def _names(settings: Any) -> list[str]:
    return [name for name in settings.paths.virtual_ready_collection.split("\n") if name]  # not splitlines(): it splits at more


def _chosen(ctx: JobContext, names: list[str]) -> dict[str, list[dict[str, Any]]]:
    """Return type -> members of the named collections, or raise when one of them is not known for sure."""
    _running(ctx, CHOOSER)
    http = copy_tag.app_hook(ctx, CHOOSER, "check").http
    listed, out = _ask(http, "/api/collections"), {}
    for name in names:
        kind, rows = _members(http, listed, name)
        if kind in out:
            raise copy_tag.Incomplete(f"the collections {' and '.join(names)} both hold {'films' if kind == 'movie' else 'series'}; "
                                      "with two names, one has to hold films and the other one series")  # fmt: skip
        out[kind] = rows
    return out


def _members(http: Any, listed: list[dict[str, Any]], name: str) -> tuple[str, list[dict[str, Any]]]:
    """Return the type and the members of the collection with that name, as Maintainerr has them in its own database."""
    found = [c for c in listed if str(c.get("title")).strip().casefold() == name.casefold()]
    if len(found) != 1:
        raise copy_tag.Incomplete(f"Maintainerr has {'more than one' if found else 'no'} collection with the name {name}")
    one = found[0]
    if one.get("type") not in KINDS:
        raise copy_tag.Incomplete(f"the collection {name} holds seasons or episodes; it has to hold films or whole series")
    if one.get("isActive") is not True:
        raise copy_tag.Incomplete(f"the collection {name} is switched off in Maintainerr")
    if type(one.get("id")) is not int:
        raise copy_tag.Incomplete("Maintainerr gave no complete answer about its collections")
    rows = _ask(http, f"/api/collections/media?collectionId={one['id']}")
    if len(rows) != one.get("mediaCount"):
        raise copy_tag.Incomplete(f"Maintainerr is changing the collection {name}, or did not give all of it")
    return one["type"], rows


def _judged(row: Mapping[str, Any]) -> bool:
    """Tell whether a member may be chosen as a new title.

    Maintainerr does not act on one its rules could not judge in the last run, unless a person put it there. It is still in the
    collection, so a title that was started goes on.
    """
    return row.get("ruleEvaluationFailed") is not True or row.get("isManual") is True


def _running(ctx: JobContext, app: str) -> None:
    rt = ctx.runtime
    if app not in records.installed_apps(rt.db) or not records.wants_running(rt.db, app):
        raise copy_tag.Incomplete(f"{rt.registry.get(app).name} is not installed, or it is stopped")


def _size(item: Mapping[str, Any]) -> float:
    size = item.get("sizeOnDisk", (item.get("statistics") or {}).get("sizeOnDisk"))
    return size if type(size) in (int, float) else 0


def _local(http: Any, app: str, item: dict[str, Any], wanted: set[str] | None, now: float) -> tuple[dict[str, list[str]], str]:
    """Return ``(the copies a title needs, why it cannot be prepared)``: every local file has to be one the tag job can match."""
    imdb = view.ids_of(imdb=item.get("imdbId")).get("imdb")
    if not imdb:
        return {}, "it has no IMDb id"
    if app == "radarr":
        files, episodes = {(): item.get("movieFile")} if item.get("hasFile") is True else {}, []
    else:
        files, episodes = copy_tag.series_files(http, item["id"])
    if not files:
        return {}, "it has no local file, a special, or a file with more than one episode"
    aired = datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    if any(e.get("seasonNumber") != 0 and not e.get("episodeFileId") and str(e.get("airDateUtc") or "9") <= aired for e in episodes):
        return {}, "an episode that was broadcast has no local file"
    if any(copy_tag._seconds(file) is None for file in files.values()):
        return {}, "the length of a local file is not known"
    more = {number: sorted(copy_tag.original_codes(item, files[number], wanted)) for number in sorted(files)}
    return {f"{imdb}:S{number[0]:02d}E{number[1]:02d}" if number else imdb: codes for number, codes in more.items()}, ""


def _titles(ctx: JobContext, names: list[str], desk: Desk, copies: copy_tag.Copies) -> list[Title]:
    """Return the titles for this run: those that were started, then new ones, the largest first.

    ``names`` are those the run began with: read again here, a field emptied in the meantime would make every title look gone.

    Started films go before started series, as a film needs one opening and a series can use up many runs. New films and series
    take turns, and the kind that was not the last one to start goes first: series are larger and would take every place.
    """
    paths, now = ctx.runtime.settings.paths, copy_tag._clock()
    chosen = _chosen(ctx, names)
    started, queues, seen = [], [], set()
    for kind, (app, shared) in KINDS.items():
        if kind not in chosen:
            continue
        _running(ctx, app)
        http = copy_tag.app_hook(ctx, app, "check").http
        tag, items = copy_tag.label_id(http), copy_tag._list(http, copy_tag.ARRS[app][0])
        member = {(k, r[k]): r for r in chosen[kind] for k in (shared, "tmdbId") if type(r.get(k)) is int and r[k] > 0}
        new = []
        for item in sorted(items, key=_size, reverse=True):
            row = member.get((shared, item.get(shared))) or member.get(("tmdbId", item.get("tmdbId")))
            if row is None:
                continue
            # by its IMDb id: the app's own number means another title once its database was made anew
            title_id = f"{app}:{view.ids_of(imdb=item.get('imdbId')).get('imdb') or item['id']}"
            entry = desk.entries.get(title_id, {})
            seen.add(title_id)
            if entry.get("step") == "busy":
                started.append((app, http, title_id, item, row, entry))
            elif not entry and _judged(row) and tag not in (item.get("tags") or ()):
                new.append((app, http, title_id, item, row, {}))
        queues.append((max((e["begun"] for i, e in desk.entries.items() if i.startswith(f"{app}:")), default=0.0), new))
    # from here on both collections and both lists are known, so a title that is not in them is really gone
    queues.sort(key=lambda q: q[0])
    new = [title for turn in zip_longest(*(q for _, q in queues)) for title in turn if title]
    for title_id, entry in list(desk.entries.items()):
        if entry["step"] == "busy" and title_id not in seen:
            desk.leave(title_id, entry["name"], "it is no longer in the collection")
    today = sum(1 for e in desk.entries.values() if e["step"] == "busy" or e["begun"] and now - e["begun"] < DAY_S)
    room, out = paths.virtual_ready_daily - today, []
    for app, http, title_id, item, row, entry in [*started, *new[:CHECKED if room > 0 else 0]]:
        if not entry and room <= 0:
            break
        ctx.check_cancel()
        name, tmdb = str(item.get("title"))[:200], item.get("tmdbId") or row.get("tmdbId")
        try:
            needed, why = (entry["needed"], "") if entry else _local(http, app, item, copies.wanted, now)
        except JobCancelled:
            raise
        except Exception as exc:  # it costs this title a week, unless the app gives no answer to a plain question either
            copy_tag.label_id(http)
            needed, why = {}, copy_tag._why(exc)
        opens = _opens(copies, needed, entry.get("opened", ())) if needed else ()
        if entry:
            if not opens:
                continue  # it waits for Mycelium
        elif not why:
            why = _unfit(copies, needed, tmdb)
        if why:
            desk.leave(title_id, name, why)
            continue
        room -= not entry
        word, imdb = "movie" if app == "radarr" else "tv", next(iter(needed)).partition(":")[0]
        out.append(Title(title_id, word, imdb, tmdb, name, needed, opens))
    return out


def _unfit(copies: copy_tag.Copies, needed: Mapping[str, list[str]], tmdb: Any) -> str:
    """Say why a new title is not started, by what is known of its copies."""
    whys = _whys(copies, needed)
    if final := next((w for w in whys if w and w not in WAITING), None):
        return final
    if all(w == NO_COPY for w in whys):
        return "" if type(tmdb) is int and tmdb > 0 else "its number at TMDB is not known"
    if NO_COPY in whys:
        return "Mycelium has only some of its episodes"
    if copy_tag.ABSENT in whys:
        return copy_tag.ABSENT
    return "" if any(whys) else "its copy is known already, and the tag job decides"


# ---------------------------------------------------------------- the run


def _waits(settings: Any, paths: Any) -> str:
    """Say what else is missing, or "". Without the local files first a Plex scan would open every new copy."""
    if not copy_tag._on(settings):
        return "the tag itself is off"
    if not settings.paths.virtual_library:
        return "'Local files first' is off, and Plex would open every new copy itself"
    direct = virtual_library.load_state(paths).get("direct")
    return "a Plex library still reads the streaming mount itself, and would open every new copy" if direct else ""


def _off(rt: Any) -> str:
    """Say why a run has to stop, by the settings as they are now, or ""."""
    return _waits(rt.settings, rt.paths) if _names(rt.settings) else "no collection is named any more"


def run(ctx: JobContext, copies: copy_tag.Copies) -> None:
    """Prepare some titles; whatever goes wrong here is written down, and the tag job ends well."""
    rt = ctx.runtime
    if not (names := _names(rt.settings)):
        return
    if why := _waits(rt.settings, rt.paths):
        ctx.log(f"no titles are prepared: {why}")
        return
    try:
        _run(ctx, names, _load(rt.paths, copy_tag._clock()), copies)
    except JobCancelled:
        raise
    except Exception as exc:  # most likely the record: without a good one a copy could be opened twice. The doctor tells
        ctx.log(f"no titles are prepared: {STATE} cannot be used ({type(exc).__name__})")


def _run(ctx: JobContext, names: list[str], state: dict[str, Any], copies: copy_tag.Copies) -> None:
    desk, before, problem = Desk(ctx.runtime.paths, state, partial(_off, ctx.runtime)), state.get("problem"), None
    try:
        _judge(desk, copies)
        if not desk.stopped:
            try:
                desk.titles = _titles(ctx, names, desk, copies)
            except JobCancelled:
                raise
            except Exception as exc:  # whatever it was: it is not known which titles are wanted
                problem = f"nothing was asked of Mycelium: {copy_tag._why(exc)}"
        if desk.titles:
            res = run_phase(ctx, APP, PHASE, desk, mode="redeploy")
            value = res.value if isinstance(res.value, dict) else {}
            if not res.ok:
                desk.stop(res.message.removeprefix("LinkFailed: "))
            problem = value.get("skipped")
            if value.get("closed"):
                ctx.log(f"the rest waits: {value['closed']}")
        problem = desk.stopped or problem
        state.update(at=copy_tag.now_iso(), problem=problem)
        desk.save()
    finally:
        desk.close()
    out = [f"{name}: {why}" for name, why in {**desk.failed, **desk.left}.items()]
    for line in (*(f"{name}: its streamed copy is ready" for name in desk.ready), *(f"left out, {line}" for line in out)):
        ctx.log(line)
    if problem:
        ctx.log(f"no more titles are prepared for now: {problem}")
    if desk.ready or desk.failed or problem != before:
        ctx.mark_acted()
        activity.record(ctx.runtime.db, actor="system", action=KIND, target=copy_tag.LABEL, detail={
            "ok": not problem, "ready": desk.ready[:SHOWN], "left_out": out[:SHOWN],
            **({"error": problem} if problem else {})})  # fmt: skip


# ---------------------------------------------------------------- the doctor


def check_copy_prepare(ctx: CheckContext) -> CheckResult | None:
    """Say what was prepared and why other titles were left out; silent while no collection is named."""
    if ctx.paths is None or not (names := _names(ctx.settings)):
        return None
    named = f"the collection{'s' if len(names) > 1 else ''} {' and '.join(names)}"
    if why := _waits(ctx.settings, ctx.paths):
        return CheckResult(KIND, "warn", f"no titles of {named} are prepared: {why}",
                           "change that under Settings, Storage, or take the folders of the mount out of that Plex library, or "
                           "empty the name of the collection")  # fmt: skip
    now = copy_tag._clock()
    try:
        state = _load(ctx.paths, now)
    except (OSError, ValueError):
        return CheckResult(KIND, "warn", f"no titles are prepared: {STATE} is damaged or cannot be read", "look at the owner and "
                           "the rights of that file; when it is damaged, move it away, and titles can be opened a second time")  # fmt: skip
    entries = state["titles"].values()
    steps, whys = Counter(e["step"] for e in entries), Counter(e["why"] for e in entries if e["step"] == "left")
    last = [e["name"] for e in sorted((e for e in entries if e["step"] == "ready"), key=lambda e: -e["until"])[:3]]
    text = (f"titles of {named}: {steps['ready']} have a streamed copy that is ready"
            + (f" (last: {', '.join(last)})" if last else "") + f", {steps['busy']} in progress, {steps['left']} left out"
            + (": " + "; ".join(f"{why} ({n})" for why, n in whys.most_common(5)) if whys else ""))  # fmt: skip
    facts = {"last_run": state.get("at"), **{k: steps[k] for k in ("ready", "busy", "left")}}
    if state["until"] > now:
        until = datetime.fromtimestamp(state["until"], UTC).strftime("%Y-%m-%d %H:%M UTC")
        return CheckResult(KIND, "warn", f"{text}. Paused until {until}: {state['why']}", "it goes on by itself after that time", facts)
    if state.get("problem"):
        return CheckResult(KIND, "warn", f"{text}. Last run: {state['problem']}", "it is tried again every hour", facts)
    if state.get("at") and copy_tag._age(state["at"]) > copy_tag.STALE_S:
        return CheckResult(KIND, "warn", f"{text}. The last run was at {state['at']}", "it is a part of the job "
                           f"{copy_tag.KIND}, and waits while that one cannot read Mycelium's list", facts)  # fmt: skip
    return CheckResult(KIND, "ok", text, data=facts)


register_check(KIND, check_copy_prepare, order=61, phases=["doctor"])
