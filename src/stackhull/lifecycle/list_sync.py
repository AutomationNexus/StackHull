"""The ``app.list_sync`` job: start Mycelium's own sync of its MDBList lists, once a day, when the operator wants it.

Mycelium adds titles from those lists only when somebody presses "Sync now". With the app's setting ``list_sync`` on, this
job sends the same request (the app's ``list_sync`` hook). There is one request a day at most: the day is written to
``list-sync.json`` before the hook runs, so a restart, a crash halfway or "run now" sends no second one, and a request that
failed waits for the next day. A run that could not ask at all (stopped, not set up, no answer) gives the day back.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from stackhull.core import activity
from stackhull.core.atomic import atomic_write
from stackhull.core.checks import CheckContext, CheckResult, register_check
from stackhull.core.db import now_iso
from stackhull.core.jobs import JobConflict, JobContext, register_kind
from stackhull.lifecycle import records
from stackhull.lifecycle.hookctx import run_phase

KIND = "app.list_sync"
APP, NAME = "mycelium", "Mycelium"
SETTING = PHASE = "list_sync"
STATE = "list-sync.json"
DAILY_AT = "06:10"  # after the backups and the other daily checks


def _today() -> str:
    return datetime.now().astimezone().date().isoformat()  # the host's day, as the schedule counts it


def _load(paths: Any) -> dict[str, Any]:
    """Return the record of the last runs; a damaged or unreadable one raises, as nobody knows then whether today is done."""
    try:
        state = json.loads((paths.root / STATE).read_bytes())
    except FileNotFoundError:
        return {}
    if not isinstance(state, dict):
        raise ValueError("not a record")
    return state


def _save(rt: Any, state: dict[str, Any]) -> None:
    atomic_write(rt.paths.root / STATE, json.dumps(state, sort_keys=True).encode(), 0o600)


def _on(db: Any) -> bool:
    rec = records.get_app(db, APP)
    return bool(rec and rec.installed and (rec.options.get("settings") or {}).get(SETTING) is True)


def _record(rt: Any, detail: dict[str, Any]) -> None:
    activity.record(rt.db, actor="system", action=KIND, target=APP, detail=detail)


def _job(ctx: JobContext, params: dict[str, Any]) -> None:
    rt = ctx.runtime
    if not _on(rt.db):
        ctx.log("the daily list sync is off; nothing to do")
        return
    today = _today()
    try:
        last = _load(rt.paths)
    except ValueError:  # today may be done already: start a new record and wait for tomorrow
        why = f"{STATE} was damaged and was started again; the next try is tomorrow"
        _save(rt, {"day": today, "tried": now_iso(), "problem": why})
        _record(rt, {"ok": False, "error": why})
        raise RuntimeError(f"the daily list sync did not run: {why}") from None
    if last.get("day") == today:
        if last.get("problem"):  # a job that succeeds would take the failure out of "Needs attention"
            raise RuntimeError(f"today's list sync had a problem, and the next try is tomorrow: {last['problem']}")
        ctx.log("the list sync was already started today; the next one is tomorrow")
        return
    if not records.wants_running(rt.db, APP):
        _skipped(ctx, last, f"{NAME} is stopped")
        return
    _save(rt, {**last, "day": today, "tried": now_iso(), "problem": "the last run did not finish"})
    res = run_phase(ctx, APP, PHASE, mode="redeploy")
    value = res.value if isinstance(res.value, dict) else {}
    if res.ok and "added" not in value:
        _skipped(ctx, last, value.get("skipped") or res.message or f"{NAME} was not asked")
        return
    if not res.ok:
        why = res.message.removeprefix("LinkFailed: ")
        _save(rt, {**last, "day": today, "tried": now_iso(), "problem": why})
        _record(rt, {"ok": False, "error": why})
        raise RuntimeError(f"the daily list sync failed: {why}")
    now = now_iso()
    _save(rt, {"day": today, "tried": now, "at": now, "added": value["added"], "problem": None})
    _record(rt, {"ok": True, "added": value["added"]})
    ctx.log(f"{NAME} added {value['added']} new title(s) from its lists")


def _skipped(ctx: JobContext, last: dict[str, Any], why: str) -> None:
    """Nothing was asked: keep the day free, and say it in the activity log once, not every day."""
    ctx.log(f"no list sync: {why}")
    _save(ctx.runtime, {**last, "tried": now_iso(), "problem": why})
    if last.get("problem") != why:
        _record(ctx.runtime, {"ok": False, "error": why})


def _tick(rt: Any) -> int | None:
    if not _on(rt.db):
        return None
    try:
        return rt.runner.submit(KIND, {}, app_id=APP, actor="scheduler")
    except JobConflict:  # the last one still runs
        return None


def register_schedule(scheduler: Any) -> None:
    """Once a day; a day the host was off at that time is left out."""
    from stackhull.core.scheduler import Daily

    scheduler.register(KIND, Daily(DAILY_AT, jitter=600), _tick)


def check_list_sync(ctx: CheckContext) -> CheckResult | None:
    """Say how the last list sync went; silent while the setting is off."""
    if ctx.paths is None or ctx.db is None or not _on(ctx.db):
        return None
    try:
        state = _load(ctx.paths)
    except OSError as exc:
        return CheckResult(KIND, "warn", f"the daily list sync of {NAME} does not run: {STATE} cannot be read "
                           f"({exc.strerror or exc})", "look at the owner and the rights of that file")  # fmt: skip
    except ValueError:
        return CheckResult(KIND, "warn", f"the daily list sync of {NAME}: {STATE} is damaged",
                           "the next run starts a new record, and the sync goes on the day after")  # fmt: skip
    facts = {"tried": state.get("tried"), "last_run": state.get("at"), "added": state.get("added")}
    if state.get("problem"):
        return CheckResult(KIND, "warn", f"the daily list sync of {NAME} had a problem at the last try ({state.get('tried')}): "
                           f"{state['problem']}", f"it tries once a day, at about {DAILY_AT}; when it could not ask at all, "
                           f"'hull schedule run {KIND}' tries again at once", facts)  # fmt: skip
    if not state.get("at"):
        return CheckResult(KIND, "ok", f"the daily list sync of {NAME} is on; it runs at about {DAILY_AT}", data=facts)
    return CheckResult(KIND, "ok", f"the daily list sync of {NAME} added {state.get('added')} new titles at the last run "
                       f"({state['at']})", "" if state.get("added") else
                       "a key that MDBList refuses also gives 0: look in Mycelium when you expected new titles", facts)  # fmt: skip


register_kind(KIND, _job, locks=lambda params, rt: [], single_flight=True)
register_check(KIND, check_list_sync, order=60, phases=["doctor"])
