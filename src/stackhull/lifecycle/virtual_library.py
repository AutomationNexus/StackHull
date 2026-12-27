"""The ``storage.virtual_library`` job: Plex sees a streamed title only while there is no local file of it.

Plex has no "local first" rule. So Plex gets a folder of links to the streaming mount (``storage.virtual_view``), and
this job keeps a link there for each title Clyde has collected and Plex has no local file of. A local file that arrives
takes the link away; the link comes back when the local file is gone. It is the same Plex library, so Plex joins both
by their id and keeps the watch history.

Everything is read first and nothing is changed on a guess: ``Hold`` ends a run without a change and says why. Reads of
the streaming mount and of the media folder run in a child process with a time limit (``storage.virtual_probe``).
"""

from __future__ import annotations

import http.client
import json
import logging
import posixpath
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlencode

from stackhull.core import activity, naming
from stackhull.core.atomic import atomic_write
from stackhull.core.checks import CheckContext, CheckResult, register_check
from stackhull.core.db import now_iso
from stackhull.core.jobs import JobConflict, JobContext, register_kind
from stackhull.core.redaction import redact
from stackhull.core.sqlitecopy import read_copy
from stackhull.lifecycle import records
from stackhull.lifecycle.hookctx import build_context
from stackhull.lifecycle.hooks import HookRevoked, ScopeError
from stackhull.storage import layout, virtual_probe, virtual_view as view

log = logging.getLogger(__name__)
KIND = "storage.virtual_library"  # the job, its schedule, its activity row and its doctor check
SOURCE, SERVER = "clyde", "plex"
EVERY_S, JITTER_S = 600, 60
STATE = "virtual-library.json"
VIRTUAL, DATA = "/mnt/virtual", "/homeserver/data"  # where Plex has the virtual folder and the media folder
VIEW = f"{VIRTUAL}/{view.LIBRARY}"
MANY = 10  # an empty answer is suspicious when there were more than this
PAGE = 300  # titles per request: an answer is read up to 8 MiB
SCANS = 40  # folder scans per run; above that each view folder is scanned once
STALE_S = 3600
SAMPLES = 20
_COLLECTED, _FETCHING = ("Collected", "Upgrading"), ("Checking",)
_NEEDED = ("type", "state", "title", "imdb_id", "tmdb_id", "season_number", "episode_number", "filled_by_file")
_WANTED = ("year", "debrid_folder_name", "original_scraped_torrent_title", "real_debrid_original_title", "filled_by_title")
_UNREADABLE = (OSError, LookupError, ValueError, TypeError, AttributeError, http.client.HTTPException, HookRevoked,
               ScopeError)  # fmt: skip


class Hold(Exception):
    """Something is unknown or unusual, so the run changes nothing."""

    def __init__(self, why: str, hint: str = "") -> None:
        super().__init__(why)
        self.hint = hint


@dataclass
class Library:
    """What Plex lists."""

    local: list[view.Local] = field(default_factory=list)
    no_ids: list[str] = field(default_factory=list)  # local titles without an id
    folders: list[str] = field(default_factory=list)  # the local folders of its libraries
    views: list[tuple[str, str]] = field(default_factory=list)  # (section, folder) that show the view
    direct: bool = False  # a library still reads the mount itself
    links: dict[str, set[str]] = field(default_factory=dict)  # Plex's own item id -> titles of the view in it


# ---------------------------------------------------------------- state


def load_state(paths: Any) -> dict[str, Any]:
    """Return what the last runs recorded; empty when there is nothing readable."""
    try:
        state = json.loads((paths.root / STATE).read_bytes())
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _save(rt: Any, state: Mapping[str, Any]) -> None:
    atomic_write(rt.paths.root / STATE, json.dumps(state, sort_keys=True).encode(), 0o600)


# ---------------------------------------------------------------- Clyde


def _check_hosts(rt: Any) -> str:
    """Return the virtual folder once everything a run stands on is in place."""
    settings, root = rt.settings, rt.settings.paths.virtual_root
    for app in (SOURCE, SERVER):
        if not records.wants_running(rt.db, app):
            raise Hold(f"{rt.registry.get(app).name} is not installed or is stopped")
    if why := layout.virtual_root_path_problem(root, owned={SOURCE, view.LIBRARY}):
        raise Hold(f"the virtual media folder: {why}")
    table = layout.read_host_mount_table()
    if not table.available:
        raise Hold("the mount table is unavailable")
    mounted, inside = {r.mount_point for r in table.records}, posixpath.join(root, view.LIBRARY)
    if any(p == inside or p.startswith(inside + "/") for p in mounted):
        raise Hold(f"something is mounted at or below {inside}")
    if posixpath.join(root, SOURCE) not in mounted:
        raise Hold("the streaming mount is away", f"read `{naming.cmd('logs', SOURCE)}`")
    try:
        layout.require_mounts(settings, ["data_root"], table=table)
        from stackhull.lifecycle.redeploy import app_declared_mounts  # lazy: redeploy imports most of the lifecycle

        rec = records.get_app(rt.db, SERVER)
        layout.require_mounted(app_declared_mounts(rt.registry.get(SERVER), rec.options if rec else {}, settings.paths),
                               table=table)  # fmt: skip
    except layout.MountUnavailableError as exc:
        raise Hold(f"the media folder is away: {exc}") from None
    if why := virtual_probe.problem(posixpath.join(root, SOURCE), str(rt.paths.locks / f"virtual-mount-{SOURCE}.lock")):
        raise Hold(f"the streaming mount: {why}", f"read `{naming.cmd('logs', SOURCE)}`")
    return root


def _keeps_hidden(ctx: JobContext) -> bool:
    """Say whether Clyde counts a title as collected without finding it in Plex.

    Otherwise it would fetch each title again that this job hides.
    """
    try:
        hook = build_context(ctx, SOURCE, mode="check")
        hook.arm(60)
        conf = json.loads(hook.files.read("config", "config.json") or b"null")
        return conf["Plex"]["disable_plex_library_checks"] is True
    except _UNREADABLE as exc:
        raise Hold(f"Clyde's settings can't be read ({type(exc).__name__})") from None


def _db_folder(rt: Any) -> str:
    from stackhull.render.compose import config_mount_source  # lazy, as every render import here

    m, rec = rt.registry.get(SOURCE), records.get_app(rt.db, SOURCE)
    mount = next(mo for mo in m.all_containers["main"].mounts if mo.kind == "config" and mo.subpath == "db_content")
    return config_mount_source(m, "main", mount, rt.settings.paths.config_root,
                               (rec.options if rec else {}).get("mount_sources") or {})  # fmt: skip


def _read_rows(con: sqlite3.Connection) -> list[dict[str, Any]]:
    have = {r[1] for r in con.execute("PRAGMA table_info(media_items)")}
    if missing := [c for c in _NEEDED if c not in have]:
        raise Hold(f"Clyde's list has no column {missing[0]}: this build of Clyde is not known to StackHull")
    columns = [*_NEEDED, *(c for c in _WANTED if c in have)]
    states = (*_COLLECTED, *_FETCHING)
    rows = con.execute(f"SELECT {', '.join(columns)} FROM media_items WHERE type IN ('movie', 'episode') "  # noqa: S608 # nosec B608 - fixed names
                       f"AND state IN ({', '.join('?' * len(states))})", states)  # fmt: skip
    return [dict(zip(columns, r, strict=True)) for r in rows]


def _number(value: Any) -> int | None:
    text = str(value if value is not None else "").strip().removesuffix(".0")
    return int(text) if text.isdecimal() and len(text) <= 5 else None


def _row(raw: Mapping[str, Any]) -> view.Row:
    """Turn one of Clyde's rows into a ``Row``; the folders are in the order in which Clyde itself looks for the file."""
    def part(value: Any) -> str | None:  # one plain file name
        text = str(value or "").strip("/").rpartition("/")[2]
        return None if text in ("", ".", "..") or "\0" in text else text

    file, folders = part(raw["filled_by_file"]) or "", []
    for name in ("original_scraped_torrent_title", "real_debrid_original_title", "filled_by_title", "filled_by_file"):
        if value := part(raw.get(name)):
            folders += [value, posixpath.splitext(value)[0]]
    exact = part(raw.get("debrid_folder_name"))
    return view.Row(raw["type"], str(raw["title"] or ""), _number(raw.get("year")),
                    view.ids_of(tmdb=raw["tmdb_id"], imdb=raw["imdb_id"]),
                    _number(raw["season_number"]) if raw["type"] == "episode" else None,
                    _number(raw["episode_number"]) if raw["type"] == "episode" else None,
                    file, tuple(dict.fromkeys([*([exact] if exact else []), *folders])), exact,
                    ready=raw["state"] in _COLLECTED)  # fmt: skip


def _rows(rt: Any) -> list[view.Row]:
    try:
        return [_row(r) for r in read_copy(_db_folder(rt), "media_items.db", _read_rows)]
    except OSError as exc:
        raise Hold(f"Clyde's list can't be read ({exc.strerror or exc})") from None


# ---------------------------------------------------------------- Plex


class _Plex:
    def __init__(self, ctx: JobContext) -> None:
        try:
            self._hook = build_context(ctx, SERVER, mode="check")
            self._hook.arm(900)
            token = self._hook.secrets.get("token").reveal()
        except _UNREADABLE:
            raise Hold("StackHull has no Plex token", "claim the Plex server first") from None
        self._hook.remember(token)
        self._hook.http.headers.update({"X-Plex-Token": token, "Accept": "application/json"})
        self.data = str(self._hook.paths.data_dir or "")

    def get(self, path: str, **headers: str) -> dict[str, Any]:
        """Return one ``MediaContainer``; anything but a complete answer is a ``Hold``."""
        what = path.partition("?")[0]
        try:
            got = self._hook.http.get(path, headers=headers)
            box = got.json().get("MediaContainer") if got.status == 200 else None
        except _UNREADABLE as exc:
            raise Hold(f"Plex did not answer {what} ({type(exc).__name__})") from None
        if not isinstance(box, dict):
            raise Hold(f"Plex answered {what} with status {got.status}")
        return box

    def items(self, section: str, kind: int) -> list[dict[str, Any]]:
        """Return every item of one type in a section, page by page; a list that changes meanwhile is a ``Hold``."""
        out: list[dict[str, Any]] = []
        total = None
        while total is None or len(out) < total:
            box = self.get(f"/library/sections/{quote(section, safe='')}/all?type={kind}&includeGuids=1",
                           **{"X-Plex-Container-Start": str(len(out)), "X-Plex-Container-Size": str(PAGE)})  # fmt: skip
            page, size = box.get("Metadata") or [], box.get("totalSize", box.get("size"))
            if not isinstance(size, int) or (total is not None and size != total) or (not page and len(out) < size):
                raise Hold("Plex gave an incomplete list of its library")
            total = size
            out += page
        if len({i.get("ratingKey") for i in out}) != total:
            raise Hold("Plex gave an incomplete list of its library")
        return out

    def scan(self, section: str, folder: str) -> bool:
        """Ask for a scan of one folder."""
        try:
            got = self._hook.http.get(f"/library/sections/{quote(section, safe='')}/refresh?{urlencode({'path': folder})}")
        except _UNREADABLE:
            return False
        return got.status == 200


def _below(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def _files(item: Mapping[str, Any]) -> list[str]:
    return [p["file"] for m in item.get("Media") or [] for p in m.get("Part") or [] if p.get("file")]


def _guids(item: Mapping[str, Any]) -> dict[str, frozenset[str]]:
    return view.guid_ids([g.get("id", "") for g in item.get("Guid") or []] or [item.get("guid") or ""])


def _library(plex: _Plex) -> Library:
    out = Library()
    try:
        for section in plex.get("/library/sections").get("Directory") or []:
            if section.get("type") not in ("movie", "show"):
                continue
            key = str(section["key"])
            for folder in (loc["path"].rstrip("/") for loc in section.get("Location") or []):
                if _below(folder, VIEW):
                    out.views.append((key, folder))
                elif _below(folder, VIRTUAL):
                    out.direct = True
                else:
                    out.folders.append(folder)
            if section["type"] == "movie":
                for item in plex.items(key, 1):
                    _sort(out, item, "movie", _guids(item), str(item.get("title") or ""), None, None)
                continue
            shows = {str(s["ratingKey"]): (_guids(s), str(s.get("title") or "")) for s in plex.items(key, 2)}
            for item in plex.items(key, 4):
                ids, title = shows.get(str(item.get("grandparentRatingKey"))) or ({}, str(item.get("grandparentTitle")))
                _sort(out, item, "episode", ids, title, item.get("parentIndex"), item.get("index"))
    except (KeyError, TypeError, AttributeError) as exc:
        raise Hold(f"Plex gave a library list StackHull does not understand ({type(exc).__name__})") from None
    return out


def _sort(out: Library, item: Mapping[str, Any], kind: str, ids: view.Ids, title: str, season: Any, episode: Any) -> None:
    files = _files(item)
    keys = {k for f in files if _below(f, VIEW) and (k := view.key_of(f[len(VIEW) + 1:]))}
    if keys:
        out.links[str(item["ratingKey"])] = keys
    local = tuple(f for f in files if not _below(f, VIRTUAL))
    if not local:
        return
    if not ids or (kind == "episode" and (not isinstance(season, int) or not isinstance(episode, int))):
        out.no_ids.append(view.clean(title))
        return
    out.local.append(view.Local(kind, title, ids, season, episode, local))


def _playing(plex: _Plex, library: Library) -> set[str]:
    """Return the titles of the view that are playing now."""
    out: set[str] = set()
    for item in plex.get("/status/sessions").get("Metadata") or []:
        if item.get("type") not in ("movie", "episode"):
            continue
        here = {k for f in _files(item) if _below(f, VIEW) and (k := view.key_of(f[len(VIEW) + 1:]))}
        out |= here | library.links.get(str(item.get("ratingKey")), set())
    return out


# ---------------------------------------------------------------- the run


def _host_path(path: str, data: str) -> str | None:
    """Return a path in Plex's media folder as the host sees it; ``None`` when it lies somewhere else."""
    if not data or posixpath.normpath(path) != path or not _below(path, DATA):
        return None
    return data.rstrip("/") + path[len(DATA):]


def _on_disk(rt: Any, root: str, files: Mapping[str, list[str]], library: Library, data: str) -> tuple[set[str], set[str]]:
    """Return the titles with a local file that exists, and those where that can't be said.

    Plex keeps listing a file after it is gone, because its trash is not emptied by itself here.
    """
    if not files:
        return set(), set()
    if not data:
        raise Hold("Plex has no media folder StackHull knows")
    host = {f: _host_path(f, data) for fs in files.values() for f in fs}
    folders = {f: h for f in library.folders if (h := _host_path(f, data))}
    try:
        state, away = virtual_probe.existing({h for h in host.values() if h}, {data, *folders.values()}, root,
                                             str(rt.paths.locks / "virtual-library-local.lock"))  # fmt: skip
    except OSError as exc:
        raise Hold(f"the media folder: {exc}") from None
    if data in away:
        raise Hold("the media folder is missing or empty")
    hidden, frozen = set(), set()
    for key, names in files.items():
        answers = {_answer(host[f], state, away) for f in names}
        if "yes" in answers:
            hidden.add(key)
        elif "unknown" in answers:
            frozen.add(key)
    return hidden, frozen


def _answer(path: str | None, state: Mapping[str, str], away: Iterable[str]) -> str:
    if path is None:
        return "unknown"
    got = state.get(path, "unknown")
    return "unknown" if got == "no" and any(_below(path, folder) for folder in away) else got


def _mount(rt: Any, root: str, rows: list[view.Row], current: Mapping[str, str]) -> dict[str, dict[str, int]]:
    names = view.wanted_folders(rows) | {t[0] for p, x in current.items() if (t := view.target_of(p, x, SOURCE))}
    try:
        count, folders = virtual_probe.listing(posixpath.join(root, SOURCE, view.ALL), names,
                                               str(rt.paths.locks / "virtual-library-mount.lock"))  # fmt: skip
    except OSError as exc:
        raise Hold(f"the streaming mount: {exc}") from None
    if not count and (current or any(r.ready for r in rows)):
        raise Hold("the streaming mount is empty")
    return folders


def _suspicious(last: Mapping[str, Any], *, rows: int, links: int, local: int, plan: view.Plan) -> Hold | None:
    """Return why an odd but complete answer is not acted on without somebody's word."""
    word = f"when that is right, accept it once: `{naming.cmd('storage', 'library', '--accept')}`"
    seen = int(last.get("local") or 0)
    if not rows and links > MANY:
        return Hold(f"Clyde's list is empty, but the view has {links} titles", word)
    if seen > MANY and (not local or view.is_mass(seen - local, seen * 2)):
        return Hold(f"Plex lists {local} local titles, and {seen} at the last run", word)
    if view.is_mass(len(plan.lost), plan.before):
        return Hold(f"{len(plan.lost)} of {plan.before} titles would leave the view at once", word)
    hidden = set(last.get("hidden") or [])
    if view.is_mass(back := len(plan.gained & hidden), len(hidden)):
        return Hold(f"{back} of {len(hidden)} local titles are gone at once", word)
    return None


def _run(ctx: JobContext, *, preview: bool, accept: bool) -> None:
    rt, last = ctx.runtime, load_state(ctx.runtime.paths)
    ctx.step("read")
    root = _check_hosts(rt)
    if not _keeps_hidden(ctx):
        if not preview:
            raise Hold("Clyde still looks for each title in Plex, and would fetch hidden titles again",
                       f"run `{naming.cmd('links', 'sync', SOURCE)}`; Clyde restarts once")  # fmt: skip
        ctx.log("note: a real run waits until Clyde stops looking for its titles in Plex")
    rows = _rows(rt)
    plex = _Plex(ctx)
    library = _library(plex)
    ctx.check_cancel()
    with view.Tree(root, SOURCE) as tree:
        current = tree.read()
        mount = _mount(rt, root, rows, current)
        offer = view.streams(rows, mount)
        linked = {view.key_of(p) for p in current}
        files, refused = view.match([*offer.titles.values(), *(t for k, t in offer.others.items() if k in linked)],
                                    library.local)  # fmt: skip
        hidden, frozen = _on_disk(rt, root, files, library, plex.data)
        playing = _playing(plex, library)  # last: somebody may have started a title meanwhile
        plan = view.plan(offer, current, app=SOURCE, foreign=tree.foreign, hidden=hidden, refused=refused, frozen=frozen,
                         playing=playing, on_mount=mount)  # fmt: skip
        review = {**offer.review, **{k: "its ids contradict those of a local title" for k in refused},
                  **{f"{t} (local)": "Plex has no id for it" for t in library.no_ids}}  # fmt: skip
        counts = {"linked": plan.linked, "hidden": len(hidden), "review": len(review), "missing": offer.missing,
                  "unknown": len(frozen), "playing": plan.playing, "blocked": plan.blocked,
                  "added": len(plan.add), "removed": len(plan.remove)}  # fmt: skip
        _report(ctx, counts, review, library, plan, preview)
        odd = _suspicious(last, rows=len(rows), links=len(current), local=len(library.local), plan=plan)
        if odd and not accept:
            raise odd
        if preview:
            return
        ctx.step("apply")
        try:
            done = _apply(tree, plan)
        finally:  # what was changed is recorded even when a step failed
            pending = _folders([*plan.add, *plan.remove]) | set(last.get("scan") or [])
            _save(rt, {**last, "scan": sorted(pending)[:SCANS + 1]})
        counts |= {"added": done[0], "removed": done[1]}
        counts["blocked"] += len(plan.add) - done[0]
        links = tree.read()
        counts["linked"] = len(links)
    ctx.step("scan")
    left, asked = _scan(plex, library, pending)
    ctx.log(f"asked Plex for {asked} scans")
    _save(rt, {"at": now_iso(), "tried": now_iso(), "held": None, "hint": "", "counts": counts, "hidden": sorted(hidden),
               "local": len(library.local), "review": dict(sorted(review.items())[:SAMPLES]), "scan": left,
               "in_plex": bool(library.views), "direct": library.direct})  # fmt: skip
    if done != (0, 0) or last.get("held"):
        ctx.mark_acted()
        activity.record(rt.db, actor="system", action=KIND, target=view.LIBRARY, detail={"ok": True, **counts})


def _report(ctx: JobContext, counts: Mapping[str, int], review: Mapping[str, str], library: Library, plan: view.Plan,
            preview: bool) -> None:  # fmt: skip
    ctx.log(("preview, nothing is changed: " if preview else "") +
            "{linked} linked, {hidden} hidden because there is a local file, {added} to add, {removed} to remove, "
            "{review} for review, {missing} not on the mount, {unknown} unknown, {playing} playing, {blocked} blocked"
            .format(**counts))  # fmt: skip
    for sign, paths in (("+", plan.add), ("-", plan.remove)):
        for path in sorted(paths)[:SAMPLES]:
            ctx.log(f"{sign} {path}")
        if len(paths) > SAMPLES:
            ctx.log(f"{sign} ... and {len(paths) - SAMPLES} more")
    for name, why in sorted(review.items())[:SAMPLES]:
        ctx.log(f"review: {name}: {why}")
    if not library.views:
        ctx.log(f"no Plex library has a folder of the view yet: add {VIEW}/{view.MOVIES} and {VIEW}/{view.SHOWS}")
    if library.direct:
        ctx.log("a Plex library still reads the streaming mount itself, so it shows every title twice")


def _apply(tree: view.Tree, plan: view.Plan) -> tuple[int, int]:
    """Add the new links first, so a title that changes its name is never gone in between."""
    added = sum(tree.add(path, text) for path, text in sorted(plan.add.items()))
    removed = sum(tree.remove(path, text) for path, text in sorted(plan.remove.items()))
    tree.prune()
    return added, removed


def _folders(paths: Iterable[str]) -> set[str]:
    """Return the film and show folders of the changed links."""
    return {"/".join(p.split("/")[:2]) for p in paths}


def _scan(plex: _Plex, library: Library, folders: set[str]) -> tuple[list[str], int]:
    """Ask Plex to scan the changed folders; return those it did not take, for the next run, and the number asked."""
    left, asked, whole = [], 0, set()
    for folder in sorted(folders):
        path = f"{VIEW}/{folder}"
        homes = [(s, f) for s, f in library.views if _below(path, f)]
        if len(folders) > SCANS:
            whole |= set(homes)
            continue
        for section, _ in homes:
            asked += 1
            if not plex.scan(section, path):
                left.append(folder)
    for section, path in sorted(whole):
        asked += 1
        if not plex.scan(section, path):
            left = sorted(folders)[:SCANS + 1]  # still more than SCANS: the next run scans the whole folder too
    return left, asked


def _job(ctx: JobContext, params: dict[str, Any]) -> None:
    rt, preview = ctx.runtime, bool(params.get("preview"))
    paths = rt.settings.paths
    if not paths.virtual_root or not (paths.virtual_library or preview):
        ctx.log("the virtual library is switched off; nothing to do")
        return
    try:
        _run(ctx, preview=preview, accept=bool(params.get("accept")))
    except Hold as why:
        _held(ctx, str(why), why.hint, preview)
    except OSError as exc:  # a step on the view itself
        _held(ctx, f"the view: {exc.strerror or exc}", "", preview)


def _held(ctx: JobContext, why: str, hint: str, preview: bool) -> None:
    why = redact(why)
    ctx.log(f"nothing was changed: {why}" if not preview else f"a real run would change nothing: {why}")
    if hint:
        ctx.log(hint)
    if preview:
        return
    rt, last = ctx.runtime, load_state(ctx.runtime.paths)
    if last.get("held") != why:
        ctx.mark_acted()
        activity.record(rt.db, actor="system", action=KIND, target=view.LIBRARY, detail={"ok": False, "error": why})
    _save(rt, {**last, "tried": now_iso(), "held": why, "hint": hint})


# ---------------------------------------------------------------- schedule and status


def _tick(rt: Any) -> int | None:
    paths = rt.settings.paths
    if not (paths.virtual_root and paths.virtual_library):
        return None
    try:
        return rt.runner.submit(KIND, {}, actor="scheduler")
    except JobConflict:  # the last one still runs
        return None


def register_schedule(scheduler: Any) -> None:
    """Add the run every ten minutes; there is none while the setting is off."""
    from stackhull.core.scheduler import Interval

    scheduler.register(KIND, lambda s: Interval(EVERY_S, jitter=JITTER_S) if s.paths.virtual_root and s.paths.virtual_library
                       else None, _tick)  # fmt: skip


def _age(at: Any) -> float:
    try:
        return (datetime.now(UTC) - datetime.fromisoformat(str(at))).total_seconds()
    except (TypeError, ValueError):
        return float("inf")


def check_virtual_library(ctx: CheckContext) -> CheckResult | None:
    """Say whether the view is on, when it was last right, its numbers and why it holds still."""
    paths = ctx.settings.paths
    on = bool(getattr(paths, "virtual_library", False))
    if not getattr(paths, "virtual_root", None) or ctx.paths is None or ctx.db is None:
        return None
    state = load_state(ctx.paths)
    counts = state.get("counts")
    counts = counts if isinstance(counts, dict) else {}
    facts = {"on": on, "last_run": state.get("at"), "held": state.get("held"), **counts}
    if not on:
        if not records.get_app(ctx.db, SOURCE) and not state:
            return None
        rest = f"; the {counts['linked']} links it made are still in the folder" if counts.get("linked") else ""
        return CheckResult(KIND, "ok", f"the virtual library is off{rest}", data=facts)
    numbers = (f"{counts.get('linked', 0)} streamed titles linked, {counts.get('hidden', 0)} hidden because there is a "
               f"local file, {counts.get('review', 0)} for review")  # fmt: skip
    if state.get("held"):
        return CheckResult(KIND, "warn", f"the virtual library holds still: {state['held']}", state.get("hint") or
                           f"it tries again every ten minutes; `{naming.cmd('storage', 'library', '--preview')}` shows "
                           "what it would do", facts)  # fmt: skip
    if _age(state.get("tried")) > STALE_S:
        when = f"since {state['tried']}" if state.get("tried") else "yet"
        return CheckResult(KIND, "warn", f"the virtual library has not run {when}",
                           f"run it now: `{naming.cmd('storage', 'library')}`", facts)  # fmt: skip
    if not state.get("in_plex"):
        return CheckResult(KIND, "warn", f"no Plex library shows the virtual library ({numbers})",
                           f"add {VIEW}/{view.MOVIES} to your film library in Plex and {VIEW}/{view.SHOWS} to your "
                           "show library", facts)  # fmt: skip
    if state.get("direct"):
        return CheckResult(KIND, "warn", f"a Plex library still reads {VIRTUAL}/{SOURCE} itself, so it shows titles twice",
                           f"take the folders below {VIRTUAL}/{SOURCE} out of your Plex libraries; the ones below {VIEW} "
                           "replace them", facts)  # fmt: skip
    return CheckResult(KIND, "ok", f"the virtual library is on: {numbers} (last run {state['at']})", data=facts)


register_kind(KIND, _job, locks=lambda params, rt: [], single_flight=True, quiet=True)
register_check(KIND, check_virtual_library, order=59, phases=["doctor"])
