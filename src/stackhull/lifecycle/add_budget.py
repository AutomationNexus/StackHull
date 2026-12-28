"""The shared gate before StackHull starts anything that can add a title to TorBox.

TorBox takes 60 new torrents an hour for one key and answers 429 after that. Mycelium stops itself at 58, but opening
titles in Plex uses the same hour, so StackHull starts work of its own only while 40 is not passed. One run at a time
holds the gate (``turn``) and asks for each title (``Budget.ask``) just before it starts it.

A title that was started is not in Mycelium's count yet: the torrent is added when somebody, or a Plex scan, opens it.
So what was let through keeps its place here for an hour, next to that count. Some titles are counted twice then, which
only makes the gate stricter. Everything that is not known closes it: no count, a strange count, a damaged record.

``add-budget.json`` holds the places and the pause, so a restart forgets neither; ``add-pause.json`` holds the pause of a run
that met a rate limit without the gate, and the run that has it looks there before each title. Work that takes long should take the
gate again for each part, as every other run waits for it.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from stackhull.core import locks
from stackhull.core.atomic import atomic_write
from stackhull.core.paths import ensure_dir

LIMIT = 40  # of TorBox's 60 in an hour
WINDOW_S = 3600
PAUSE_S = 3600
STATE, NOTE, LOCK = "add-budget.json", "add-pause.json", "add-budget"
_now = time.time


def _load(path: Path, now: float) -> dict[str, Any]:
    """Return ``{"taken": [[at, adds], ...], "until": time, "why": text}``; ``ValueError`` when it is not that."""
    try:
        raw = json.loads(path.read_bytes())
    except FileNotFoundError:
        return {"taken": [], "until": 0.0, "why": ""}
    try:
        taken = [[min(float(at), now), int(adds)] for at, adds in raw["taken"]]
        until, why = float(raw["until"]), str(raw["why"])
    except (KeyError, TypeError, OverflowError):
        raise ValueError("not a record") from None
    if not all(math.isfinite(at) and adds > 0 for at, adds in taken) or not math.isfinite(until):
        raise ValueError("not a record")
    # a clock that was set back must not close the gate for longer than the pause itself
    return {"taken": [t for t in taken if now - t[0] < WINDOW_S], "until": min(until, now + PAUSE_S), "why": why}


def pause(paths: Any, why: str) -> None:
    """Start nothing for an hour, without the gate: the run that holds it stops too, before its next title."""
    _note(paths.root / NOTE, why)


def _note(path: Path, why: str) -> None:
    atomic_write(path, json.dumps({"taken": [], "until": _now() + PAUSE_S, "why": why}).encode(), 0o600)


def _noted(path: Path) -> dict[str, Any]:
    """Return that pause; a damaged one starts again, as the record itself does."""
    try:
        return _load(path, _now())
    except ValueError:
        _note(path, "its record was damaged")
        return _load(path, _now())


def _count(answer: Any) -> int | None:
    """Return the adds of the last hour in Mycelium's answer; ``None`` when it does not say it plainly."""
    count = answer.get("count") if isinstance(answer, dict) else None
    return count if type(count) is int and count >= 0 else None


class Budget:
    """The gate while one run holds it; it stays closed once that run is over."""

    limit = LIMIT  # a title that needs more never fits

    def __init__(self, path: Path) -> None:
        """Read the record; a damaged one starts a pause, as nobody knows then what was started."""
        self._path, self._open = path, True
        try:
            self._state = _load(path, _now())
        except ValueError:
            self._state = {"taken": [], "until": 0.0, "why": ""}
            self.pause("its record was damaged")

    def _save(self) -> None:
        atomic_write(self._path, json.dumps(self._state, sort_keys=True).encode(), 0o600)

    def paused(self) -> str:
        """Return why nothing starts now, or ""."""
        noted = _noted(self._path.with_name(NOTE))
        if noted["until"] > self._state["until"]:
            self._state.update(until=noted["until"], why=noted["why"])
        left = self._state["until"] - _now()
        return f"paused for {math.ceil(left / 60)} more minutes: {self._state['why']}" if left > 0 else ""

    def pause(self, why: str, wait: float = 0.0) -> None:
        """Start nothing for an hour: something looked like TorBox's rate limit.

        ``wait`` is the ``Retry-After`` of Mycelium. It changes nothing here, as none of its own limits lasts over an hour.
        """
        self._state.update(until=_now() + PAUSE_S, why=why)
        self._save()

    def ask(self, adds: int, read: Callable[[], Any], most: int = LIMIT) -> str:
        """Take a place for a title that can cause ``adds`` adds; return why not, or "" when it may start now.

        ``read`` asks Mycelium for its count of the last hour; it runs for every title, and may call ``pause``. ``most`` is a
        lower limit than ``LIMIT``, for work that can wait.
        """
        if not self._open:
            return "this run is over"
        if type(adds) is not int or adds < 1:
            return "it is not known how much the title can add"
        if why := self.paused():
            return why
        try:
            count = _count(read())
        except Exception:  # whatever went wrong, the count is not known
            count = None
        if why := self.paused():
            return why
        if count is None:
            return "Mycelium did not say how many titles went into TorBox in the last hour"
        now = _now()
        self._state["taken"] = [t for t in self._state["taken"] if now - t[0] < WINDOW_S]
        held = sum(n for _, n in self._state["taken"])
        most = min(most, LIMIT)
        if count + held + adds > most:
            return (f"TorBox took {count} in the last hour, StackHull started titles for {held} more and this one can need "
                    f"{adds}; it stops at {most} an hour")  # fmt: skip
        self._state["taken"].append([now, adds])
        self._save()  # before the title starts: a crash after this only makes the gate stricter
        return ""

    def close(self) -> None:
        """End the run: a hook that ran out of time may still have this object."""
        self._open = False


@contextmanager
def turn(paths: Any, owner: str, *, wait: float = 0.0) -> Iterator[Budget]:
    """Hold the gate for one run; ``LockBusy`` when another run still has it after ``wait`` seconds."""
    if not paths.locks.exists():
        ensure_dir(paths.locks)
    fd = locks._take(paths.locks / f"{LOCK}.lock", LOCK, time.monotonic() + wait, owner)
    try:
        budget = Budget(paths.root / STATE)
        try:
            yield budget
        finally:
            budget.close()
    finally:
        locks._unlock(fd)


def paused(paths: Any) -> str:
    """Return why nothing is started now, or "" (for the doctor; it changes nothing)."""
    now = _now()
    try:
        state = max((_load(paths.root / name, now) for name in (STATE, NOTE)), key=lambda s: s["until"])
    except (OSError, ValueError):
        return "its record cannot be read"
    return str(state["why"]) if state["until"] > now else ""
