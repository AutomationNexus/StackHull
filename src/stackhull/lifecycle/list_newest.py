"""The newest season instead of season 1: StackHull's side of Mycelium's setting ``list_newest_season``.

Mycelium's own list sync starts every new series at season 1. With this setting on StackHull never presses that button. It
reads the chosen MDBList lists itself and adds each title through Mycelium's normal "add" call, a series with its newest
season that has started. The hook ``list_newest`` does the talking with Mycelium; this module gives it the lists, the gate
(``add_budget``) and the record.

After a success Mycelium sets a series to "all seasons" and then fetches the old ones at its next check, some hours later.
The hook sets it to "future" instead, which keeps the season and only adds new ones. A late success or a restart of
Mycelium can set "all" again, so ``app.list_watch`` looks every few minutes. ``list-newest.json`` holds the series that this
feature added, and only those are looked at. A series Mycelium refuses to change waits an hour; the others go on.

The record is not in a backup of StackHull: an older release refuses a set with a file it does not know.
"""

from __future__ import annotations

import json
import re
import time
import urllib.request
from typing import Any

from stackhull.core import redaction
from stackhull.core.atomic import atomic_write
from stackhull.lifecycle import add_budget, records
from stackhull.lifecycle.hookctx import run_phase
from stackhull.lifecycle.hooks import HookResult
from stackhull.updates.release_notes import NotesError, read_url

APP = "mycelium"
SETTING, PHASE = "list_newest_season", "list_newest"
STATE = "list-newest.json"
MDBLIST = "https://api.mdblist.com/lists/{list_id}/items?apikey={key}"  # the only address this module reads
LIST_S, LIST_CAP = 30.0, 16 * 1024 * 1024
KEY = re.compile(r"[A-Za-z0-9_-]{6,128}")
AGAIN_S = 3600  # after the gate closed or the run failed: the adds of the last hour have to pass first
HOLD_S = 3600  # for one series that Mycelium refused to change
CALM_S = 500  # when every series is as it should be: every second look, which then only reads Mycelium's database
NOTES = 20
_now = time.time
_read = read_url


def load(paths: Any) -> dict[str, Any]:
    """Return the record; ``ValueError`` for a damaged one, as nobody knows then which series are ours."""
    try:
        state = json.loads((paths.root / STATE).read_bytes())
    except FileNotFoundError:
        return {"series": {}}
    if not isinstance(state, dict) or not isinstance(state.get("series"), dict) or not all(
            isinstance(s, dict) and isinstance(s.get("season"), int) and isinstance(s.get("request"), int)
            for s in state["series"].values()):  # fmt: skip
        raise ValueError("not a record")
    return state


def on(db: Any) -> bool:
    """Return whether the setting is on for an installed Mycelium."""
    rec = records.get_app(db, APP)
    return bool(rec and rec.installed and (rec.options.get("settings") or {}).get(SETTING) is True)


def _adds(db: Any) -> bool:
    """Return whether titles are added at all: that is the setting ``list_sync``."""
    return on(db) and (records.get_app(db, APP).options.get("settings") or {}).get("list_sync") is True


def read_list(list_id: str, key: str) -> tuple[list[tuple[str, str, int, str]], str]:
    """Return ``([(kind, IMDb id, TMDB id, title), ...], problem)`` of one MDBList list; never raises.

    The key is part of the address, so no error text from below may leave this function: a problem is one of the fixed
    sentences here.
    """
    if not KEY.fullmatch(key):
        return [], "the MDBList key has characters that do not belong in one"
    redaction.register_secret_value(key)
    if not re.fullmatch(r"[0-9]{1,12}", list_id):
        return [], "a chosen list has no number"
    request = urllib.request.Request(MDBLIST.format(list_id=list_id, key=key), headers={"User-Agent": "stackhull"})  # noqa: S310 - fixed https host
    try:
        answer = json.loads(_read(request, timeout=LIST_S, cap=LIST_CAP, label="list service"))
        found = [(kind, item) for part, kind in (("movies", "movie"), ("shows", "tv")) for item in answer.get(part) or []]
    except NotesError as exc:  # its texts are fixed: a status, a redirect, a size or a time
        code = re.search(r"HTTP (\d{3})\b", str(exc))
        why = f"HTTP {code[1]}" if code else "no usable answer"
        return [], f"MDBList refused a list ({why})" + (": look at the key" if code and code[1] in ("401", "403") else "")
    except Exception:
        return [], "MDBList did not answer, or not with a list"
    out = []
    for kind, item in found:
        if not isinstance(item, dict):
            continue
        imdb, tmdb = item.get("imdb_id"), item.get("id") or item.get("tmdb_id")
        if re.fullmatch(r"tt[0-9]{5,12}", str(imdb)) and re.fullmatch(r"[1-9][0-9]{0,11}", str(tmdb)):
            out.append((kind, str(imdb), int(tmdb), str(item.get("title") or imdb).replace(key, redaction.MASK)[:200]))
    return out, ""


class Desk:
    """What the hook gets for one run: the lists, the gate and the record, which is written at every change."""

    def __init__(self, paths: Any, state: dict[str, Any], budget: add_budget.Budget, today: str, *, adding: bool) -> None:
        """Take the loaded ``state``; ``adding`` is off when the run only looks after the series."""
        self._paths, self._state, self._open = paths, state, True
        self.budget, self.today, self.adding, self.now = budget, today, adding, _now()
        self.items = read_list

    @property
    def series(self) -> dict[str, dict[str, Any]]:
        """The series this feature added: IMDb id -> what is known of it."""
        return self._state["series"]

    @property
    def started(self) -> int:
        """How many titles were started today, for Mycelium's own cap."""
        return int(self._state.get("started") or 0)

    def save(self) -> None:
        """Write the record, unless the run is over (a hook that ran out of time may still have this object)."""
        if not self._open:
            raise RuntimeError("this run is over")
        atomic_write(self._paths.root / STATE, json.dumps(self._state, sort_keys=True).encode(), 0o600)

    def start(self) -> None:
        """Count one title of today, before it is sent."""
        self._state["started"] = self.started + 1
        self.save()

    def keep(self, imdb: str, **fields: Any) -> None:
        """Note a series of this feature, or change what is known of it."""
        self.series.setdefault(imdb, {}).update(fields)
        self.save()

    def forget(self, imdb: str) -> None:
        """Leave a series alone from now on."""
        if self.series.pop(imdb, None) is not None:
            self.save()

    def held(self, imdb: str) -> bool:
        """Return whether a series waits after Mycelium refused to change it."""
        return _held(self.series[imdb], _now())

    def refused(self, imdb: str) -> None:
        """Let one series wait an hour."""
        self.keep(imdb, hold=_now() + HOLD_S)

    def close(self) -> None:
        """End the run."""
        self._open = False


def _held(series: dict[str, Any], now: float) -> bool:
    hold = series.get("hold")
    return isinstance(hold, (int, float)) and hold - HOLD_S <= now < hold


def goes_on(paths: Any, today: str) -> bool:
    """Return whether ``app.list_watch`` still goes on with the titles of today."""
    try:
        state = load(paths)
    except (OSError, ValueError):
        return False
    return state.get("day") == today and state.get("again") is not None


def _more_today(state: dict[str, Any], today: str, now: float) -> bool:
    again = state.get("again")
    return state.get("day") == today and isinstance(again, (int, float)) and not again - AGAIN_S <= now < again


def _run(ctx: Any, today: str, *, first: bool, wait: float) -> HookResult:
    """Run the hook once with the gate held, and note how it went."""
    paths = ctx.runtime.paths
    with add_budget.turn(paths, PHASE, wait=wait) as budget:
        state = load(paths)
        adding = first or (_adds(ctx.runtime.db) and _more_today(state, today, _now()))
        if first and state.get("day") != today:
            state.update(day=today, started=0)
        if adding:
            state.update(again=None)
        desk = Desk(paths, state, budget, today, adding=adding)
        desk.save()  # a record that cannot be written stops the run here, before anything is asked
        try:
            res = run_phase(ctx, APP, PHASE, desk, mode="redeploy")
            value = res.value if isinstance(res.value, dict) else {}
            now = _now()
            state.update(watched=now, problem=None if res.ok else res.message.removeprefix("LinkFailed: "))
            if adding:  # the job keeps the day of a first run that was skipped free
                later = not res.ok or value.get("again") or (not first and value.get("skipped"))
                state.update(again=now + AGAIN_S if later else None)
            before = [] if first else state.get("notes") or []  # those of today stay
            state["notes"] = list(dict.fromkeys([*before, *(value.get("notes") or [])]))[:NOTES]
            desk.save()
        finally:
            desk.close()
    return res


def _guarded(ctx: Any, today: str, *, first: bool, wait: float) -> HookResult:
    try:
        return _run(ctx, today, first=first, wait=wait)
    except add_budget.locks.LockBusy:
        return HookResult(True, "ok", value={"skipped": "another run that adds titles is still busy"})
    except ValueError:
        return HookResult(False, "failed", f"{STATE} is damaged, so StackHull does not know which series it added; nothing was changed")


def add_titles(ctx: Any, today: str) -> HookResult:
    """Do the run of the day: look after the series, then add new titles. The result is that of the hook ``list_sync``."""
    return _guarded(ctx, today, first=True, wait=60.0)


def look_after(ctx: Any, today: str) -> HookResult:
    """Look after the series, and go on with today's titles when the gate closed on them an hour ago."""
    return _guarded(ctx, today, first=False, wait=0.0)


def due(rt: Any, today: str) -> bool:
    """Return whether a look is needed now; costs one small file. A damaged record is the doctor's to tell."""
    if not on(rt.db):
        return False
    try:
        state = load(rt.paths)
    except (OSError, ValueError):
        return False
    now = _now()
    if _adds(rt.db) and _more_today(state, today, now):
        return True
    if any(not s.get("settled") and not _held(s, now) for s in state["series"].values()):
        return True
    watched = state.get("watched")
    return bool(state["series"]) and not (isinstance(watched, (int, float)) and 0 <= now - watched < CALM_S)
