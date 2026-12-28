"""The ``app.list_sync`` job: start Mycelium's own sync of its MDBList lists, once a day, when the operator wants it.

Mycelium adds titles from those lists only when somebody presses "Sync now". With the app's setting ``list_sync`` on, this
job sends the same request (the app's ``list_sync`` hook). There is one request a day at most: the day is written to
``list-sync.json`` before the hook runs, so a restart, a crash halfway or "run now" sends no second one, and a request that
failed waits for the next day. A run that could not ask at all (stopped, not set up, no answer) gives the day back.

With ``list_newest_season`` on as well, the run of the day adds the titles itself and that request is never sent
(``list_newest``). The job ``app.list_watch`` then looks after the series it added, also while ``list_sync`` is off.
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
from stackhull.lifecycle import add_budget, list_newest, records
from stackhull.lifecycle.hookctx import run_phase

KIND, WATCH = "app.list_sync", "app.list_watch"
APP, NAME = "mycelium", "Mycelium"
SETTING = PHASE = "list_sync"
STATE = "list-sync.json"
DAILY_AT = "06:10"  # after the backups and the other daily checks
WATCH_S = 300  # a look at the record; a job is queued only when there is something to look after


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
            when = "in about an hour" if list_newest.on(rt.db) and list_newest.goes_on(rt.paths, today) else "tomorrow"
            raise RuntimeError(f"today's list sync had a problem, and the next try is {when}: {last['problem']}")
        ctx.log("the list sync was already started today; the next one is tomorrow")
        return
    if not records.wants_running(rt.db, APP):
        _skipped(ctx, last, f"{NAME} is stopped")
        return
    _save(rt, {**last, "day": today, "tried": now_iso(), "problem": "the last run did not finish"})
    newest = list_newest.on(rt.db)
    res = list_newest.add_titles(ctx, today) if newest else run_phase(ctx, APP, PHASE, mode="redeploy")
    value = res.value if isinstance(res.value, dict) else {}
    if res.ok and "added" not in value:
        _skipped(ctx, last, value.get("skipped") or res.message or f"{NAME} was not asked")
        return
    if newest:
        last = {**last, "newest": True}  # so the doctor can tell a record that is gone from one that never was
    if not res.ok:
        why = res.message.removeprefix("LinkFailed: ")
        _save(rt, {**last, "day": today, "tried": now_iso(), "problem": why})
        _record(rt, {"ok": False, "error": why})
        raise RuntimeError(f"the daily list sync failed: {why}")
    now = now_iso()
    _save(rt, {"day": today, "tried": now, "at": now, "added": value["added"], "problem": None,
              **({"newest": True} if last.get("newest") else {})})  # fmt: skip
    _record(rt, {"ok": True, "added": value["added"]})
    ctx.log(f"{NAME} added {value['added']} new title(s) from its lists")


def _skipped(ctx: JobContext, last: dict[str, Any], why: str) -> None:
    """Nothing was asked: keep the day free, and say it in the activity log once, not every day."""
    ctx.log(f"no list sync: {why}")
    _save(ctx.runtime, {**last, "tried": now_iso(), "problem": why})
    if last.get("problem") != why:
        _record(ctx.runtime, {"ok": False, "error": why})


def _watch(ctx: JobContext, params: dict[str, Any]) -> None:
    """Look after the series ``list_newest`` added, and go on with today's titles when the gate had closed."""
    rt = ctx.runtime
    if not list_newest.on(rt.db):
        ctx.log("the newest season for new series is off; nothing to do")
        return
    if not records.wants_running(rt.db, APP):
        ctx.log(f"nothing was looked at: {NAME} is stopped")
        return
    res = list_newest.look_after(ctx, _today())
    if not res.ok:
        raise RuntimeError(f"the series from the lists were not looked after: {res.message.removeprefix('LinkFailed: ')}")
    value = res.value if isinstance(res.value, dict) else {}
    if value.get("changed"):
        ctx.mark_acted()
    if value.get("skipped"):
        ctx.log(f"nothing was added: {value['skipped']}")
    if "added" not in value:  # it only looked after the series
        return
    if added := value["added"]:
        ctx.mark_acted()
        _record(rt, {"ok": True, "added": added})
        ctx.log(f"{NAME} added {added} more title(s) from its lists")
    try:
        state = _load(rt.paths)
    except ValueError:  # the run of the day reports a damaged record
        return
    now, before = now_iso(), 0 if state.get("problem") else state.get("added") or 0  # a failed run left an older number
    _save(rt, {**state, "tried": now, "at": now, "added": before + added, "problem": None})


def _watch_tick(rt: Any) -> int | None:
    if not list_newest.due(rt, _today()) or not records.wants_running(rt.db, APP):
        return None
    try:
        return rt.runner.submit(WATCH, {}, app_id=APP, actor="scheduler")
    except JobConflict:
        return None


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


def register_watch(scheduler: Any) -> None:
    """Every five minutes: soon after a series was added, before Mycelium's own check can want its old seasons."""
    from stackhull.core.scheduler import Interval

    scheduler.register(WATCH, Interval(WATCH_S, jitter=30), _watch_tick)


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
                       f"({state['at']})", "" if state.get("added") or list_newest.on(ctx.db) else
                       "a key that MDBList refuses also gives 0: look in Mycelium when you expected new titles", facts)  # fmt: skip


def _gone(paths: Any) -> bool:
    """Return whether the record of the series is missing although a run wrote one before."""
    try:
        return not (paths.root / list_newest.STATE).exists() and bool(_load(paths).get("newest"))
    except (OSError, ValueError):  # ``check_list_sync`` tells that
        return False


def check_list_watch(ctx: CheckContext) -> CheckResult | None:
    """Say how it goes with the newest season; silent while that setting is off."""
    if ctx.paths is None or ctx.db is None or not list_newest.on(ctx.db):
        return None
    try:
        state = list_newest.load(ctx.paths)
    except (OSError, ValueError):
        return CheckResult(WATCH, "warn", f"the newest season of {NAME}: {list_newest.STATE} cannot be read, so StackHull does "
                           "not know which series it added; it adds and changes nothing",
                           "remove the file: StackHull starts a new one, but no longer looks after the series it added before, "
                           "so check their seasons in Mycelium. A backup does not hold it")  # fmt: skip
    if _gone(ctx.paths):
        return CheckResult(WATCH, "warn", f"the newest season of {NAME}: {list_newest.STATE} is gone, so StackHull no longer "
                           "looks after the series it added before", "check the seasons of those series in Mycelium; the next "
                           "run of the day starts a new record")  # fmt: skip
    kept, notes = state["series"], [str(n) for n in state.get("notes") or []]
    notes += [f"{s.get('title')}: Mycelium refused to leave its older seasons out; StackHull tries again after an hour"
              for s in kept.values() if s.get("hold")]  # fmt: skip
    facts = {"series": len(kept), "waiting": sum(not s.get("settled") for s in kept.values()), "notes": notes}
    if state.get("problem"):
        return CheckResult(WATCH, "warn", f"the newest season of {NAME}: the last look had a problem: {state['problem']}",
                           "StackHull tries again by itself, every few minutes while a series needs it", facts)  # fmt: skip
    if closed := add_budget.paused(ctx.paths):
        return CheckResult(WATCH, "warn", f"the newest season of {NAME}: StackHull adds nothing for an hour ({closed})",
                           "it goes on by itself; open few new titles until then", facts)  # fmt: skip
    if notes:
        return CheckResult(WATCH, "warn", f"the newest season of {NAME}: {len(notes)} remark(s) at the last run: "
                           f"{'; '.join(notes)}", "add or change such a title in Mycelium by hand when you want it", facts)  # fmt: skip
    return CheckResult(WATCH, "ok", f"the newest season of {NAME} is on; StackHull looks after {len(kept)} series", data=facts)


register_kind(KIND, _job, locks=lambda params, rt: [], single_flight=True)
register_kind(WATCH, _watch, locks=lambda params, rt: [], single_flight=True, quiet=True)
register_check(KIND, check_list_sync, order=60, phases=["doctor"])
register_check(WATCH, check_list_watch, order=60, phases=["doctor"])
