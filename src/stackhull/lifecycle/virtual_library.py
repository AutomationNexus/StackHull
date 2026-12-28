"""The ``storage.virtual_library`` job: Plex sees a streamed title only while there is no local file of it.

Plex has no "local first" rule. So Plex gets a folder of links to the streaming mount (``storage.virtual_view``), and
this job keeps a link there for each title the streaming app has and Plex has no local file of. A local file that arrives
takes the link away; the link comes back when the local file is gone. It is the same Plex library, so Plex joins both
by their id and keeps the watch history.

The streaming app is Clyde or Mycelium. With both installed the view follows one of them (``_source``): two lists of one
title would fight for the same link.

Everything is read first and nothing is changed on a guess: ``Hold`` ends a run without a change and says why. A refusal
or an unknown may stop a new link, but never takes one away whose file is still on the mount. When too many links would
go at once, only those stay and the rest of the run goes on. Reads of the streaming mount and of the media folder run in
a child process with a time limit (``storage.virtual_probe``).

There is no limit on how many links may be added: a first fill, or a long list given to the app, looks just like that. Each
one needs an id, a file on the mount and no local file, and the next run takes a wrong one away.
"""

from __future__ import annotations

import http.client
import json
import logging
import os
import posixpath
import re
import sqlite3
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlencode

from stackhull.apps.registry import virtual_names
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
SOURCES, SERVER = view.SOURCES, "plex"
CLYDE, MYCELIUM = SOURCES
EVERY_S, JITTER_S = 600, 60
STATE = "virtual-library.json"
VIRTUAL, DATA = "/mnt/virtual", "/homeserver/data"  # where Plex has the virtual folder and the media folder
VIEW = f"{VIRTUAL}/{view.LIBRARY}"
MANY = 10  # no local title at all is suspicious when there were more than this
PAGE = 300  # titles per request: an answer is read up to 8 MiB
SCANS = 40  # folder scans per run; above that each view folder is scanned once
STALE_S = 3600
AWAY_S = 300  # a file must be missing for this long before its link goes
_clock = time.time
SAMPLES = 20
_COLLECTED, _FETCHING = ("Collected", "Upgrading"), ("Checking",)
_NEEDED = ("type", "state", "title", "imdb_id", "tmdb_id", "season_number", "episode_number", "filled_by_file")
_DATED = re.compile(r"(.+) \(([0-9]{4})\)", re.DOTALL)  # a film folder of Mycelium
_WANTED = ("year", "debrid_folder_name", "original_scraped_torrent_title", "real_debrid_original_title", "filled_by_title")
_LISTED = ("title", "strm_path", "imdb_id", "season", "episode", "year")  # the columns of Mycelium's list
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

    source: str = CLYDE  # the streaming app, whose ids the local titles are compared with
    local: list[view.Local] = field(default_factory=list)
    review: dict[str, str] = field(default_factory=dict)  # local titles that can't be compared -> why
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


# ---------------------------------------------------------------- the streaming app


def _installed(rt: Any) -> list[str]:
    have = records.installed_apps(rt.db)  # a removed app can keep its row
    return [a for a in SOURCES if a in have]


def _source(rt: Any, last: Mapping[str, Any]) -> str:
    """Return the app the view follows: the one it followed before, while that is installed, else the first that runs.

    It never changes by itself between two installed apps, so stopping one of them does not turn the whole view over.
    """
    installed = _installed(rt)
    before = last.get("source") or (CLYDE if last.get("at") else None)  # a record without a name is from before Mycelium
    if before in installed:
        return str(before)
    return next((a for a in installed if records.wants_running(rt.db, a)), (*installed, CLYDE)[0])


def _share_mounted(rt: Any, source: str) -> layout.MountTable:
    """Return the host's mount table once it shows the streaming app's mount in a virtual folder that is in order."""
    root = rt.settings.paths.virtual_root
    if why := layout.virtual_root_path_problem(root, owned=virtual_names()):
        raise Hold(f"the virtual media folder: {why}")
    table = layout.read_host_mount_table()
    if not table.available:
        raise Hold("the mount table is unavailable")
    if posixpath.join(root, source) not in {r.mount_point for r in table.records}:
        raise Hold("the streaming mount is away", f"read `{naming.cmd('logs', source)}`")
    return table


def _share_answers(rt: Any, source: str) -> None:
    mount = posixpath.join(rt.settings.paths.virtual_root, source)
    if why := virtual_probe.problem(mount, str(rt.paths.locks / f"virtual-mount-{source}.lock")):
        raise Hold(f"the streaming mount: {why}", f"read `{naming.cmd('logs', source)}`")


def _check_hosts(rt: Any, source: str) -> str:
    """Return the virtual folder once everything a run stands on is in place."""
    settings, root = rt.settings, rt.settings.paths.virtual_root
    for app in (source, SERVER):
        if not records.wants_running(rt.db, app):
            name = rt.registry.get(app).name
            other = next((rt.registry.get(a).name for a in SOURCES if a != source and records.wants_running(rt.db, a)), "")
            raise Hold(f"{name} is not installed or is stopped", f"the virtual library follows {name}; it follows {other} "
                       f"once {name} is removed" if other and app == source else "")  # fmt: skip
    table, inside = _share_mounted(rt, source), posixpath.join(root, view.LIBRARY)
    if any(r.mount_point == inside or r.mount_point.startswith(inside + "/") for r in table.records):
        raise Hold(f"something is mounted at or below {inside}")
    try:
        layout.require_mounts(settings, ["data_root"], table=table)
        from stackhull.lifecycle.redeploy import app_declared_mounts  # lazy: redeploy imports most of the lifecycle

        rec = records.get_app(rt.db, SERVER)
        layout.require_mounted(app_declared_mounts(rt.registry.get(SERVER), rec.options if rec else {}, settings.paths),
                               table=table)  # fmt: skip
    except layout.MountUnavailableError as exc:
        raise Hold(f"the media folder is away: {exc}") from None
    _share_answers(rt, source)
    return root


def _keeps_hidden(ctx: JobContext) -> bool:
    """Say whether Clyde counts a title as collected without finding it in Plex.

    Otherwise it would fetch each title again that this job hides.
    """
    try:
        hook = build_context(ctx, CLYDE, mode="check")
        hook.arm(60)
        conf = json.loads(hook.files.read("config", "config.json") or b"null")
        return conf["Plex"]["disable_plex_library_checks"] is True
    except _UNREADABLE as exc:
        raise Hold(f"Clyde's settings can't be read ({type(exc).__name__})") from None


def _db_folder(rt: Any, source: str = CLYDE) -> str:
    from stackhull.render.compose import config_mount_source  # lazy, as every render import here

    m, rec = rt.registry.get(source), records.get_app(rt.db, source)
    subpath = {CLYDE: "db_content", MYCELIUM: "data"}[source]
    mount = next(mo for mo in m.all_containers["main"].mounts if mo.kind == "config" and mo.subpath == subpath)
    return config_mount_source(m, "main", mount, rt.settings.paths.config_root,
                               (rec.options if rec else {}).get("mount_sources") or {})  # fmt: skip


def _columns(con: sqlite3.Connection, table: str, needed: Iterable[str], name: str) -> set[str]:
    """Return the columns of the app's list; a list StackHull does not know is a ``Hold``."""
    made = con.execute("SELECT type, sql FROM sqlite_master WHERE name = ?", (table,)).fetchall()
    if len(made) != 1 or made[0][0] != "table" or not str(made[0][1]).upper().startswith("CREATE TABLE"):
        raise Hold(f"{name}'s list is no plain table: this build of {name} is not known to StackHull")
    have = {r[1] for r in con.execute("SELECT * FROM pragma_table_info(?)", (table,))}
    if missing := [c for c in needed if c not in have]:
        raise Hold(f"{name}'s list has no column {missing[0]}: this build of {name} is not known to StackHull")
    return have


def _read_rows(con: sqlite3.Connection) -> list[dict[str, Any]]:
    have = _columns(con, "media_items", _NEEDED, "Clyde")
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


def _read_items(con: sqlite3.Connection, more: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """Read Mycelium's list, with the columns ``more`` as well. Never its ``token``: that gives access without a login."""
    columns = (*_LISTED, *more)
    _columns(con, "virtual_items", columns, "Mycelium")
    rows = con.execute(f"SELECT {', '.join(columns)} FROM virtual_items")  # noqa: S608 # nosec B608 - fixed names
    return [dict(zip(columns, r, strict=True)) for r in rows]


def _playability(con: sqlite3.Connection) -> dict[str, tuple[Any, Any]]:
    """Return the status and the last success of each title: ``tt0000001`` for a film, ``tt0000001:S01E02`` for an episode."""
    _columns(con, "playability_state", ("content_key", "status", "last_ok_at"), "Mycelium")
    rows = con.execute("SELECT content_key, status, last_ok_at FROM playability_state")
    return {str(key): (status, ok) for key, status, ok in rows}


def _item(raw: Mapping[str, Any]) -> view.Row | None:
    """Turn one of Mycelium's rows into a ``Row``; ``None``: it is not on the share.

    The share has the path of the row from ``movies`` or ``series`` on, always with the ending ``.mkv``. A title may have
    one of these names as well, so the start is the one from which the whole path has the shape of a film or an episode. The
    names in it are the title too: the row itself has the episode in its title.
    """
    parts = [p for p in str(raw["strm_path"] or "").split("/") if p not in ("", ".")]
    at = next((i for i in range(len(parts)) if view.share_folder("/".join(parts[i:-1]))), len(parts))
    folder, file = "/".join(parts[at:-1]), posixpath.splitext(parts[-1])[0] + ".mkv" if parts else ""
    if not view.share_folder(folder) or "\0" in file:
        return None
    ids, name = view.ids_of(imdb=raw["imdb_id"]), parts[at + 1]
    if parts[at] == "movies":
        dated = _DATED.fullmatch(name)
        return view.Row("movie", dated[1] if dated else name, int(dated[2]) if dated else _number(raw["year"]), ids,
                        None, None, file, (), folder)  # fmt: skip
    season, episode = _number(raw["season"]), _number(raw["episode"])
    if season is None or episode is None:
        named, _ = view.episodes(file)
        season, episode = min(named, default=(None, None))
    return view.Row("episode", name, _number(raw["year"]), ids, season, episode, file, (), folder)


def _rows(rt: Any, source: str) -> list[view.Row]:
    try:
        if source == MYCELIUM:
            return [r for raw in read_copy(_db_folder(rt, source), "requests.db", _read_items) if (r := _item(raw))]
        return [_row(r) for r in read_copy(_db_folder(rt), "media_items.db", _read_rows)]
    except OSError as exc:
        raise Hold(f"{rt.registry.get(source).name}'s list can't be read ({exc.strerror or exc})") from None


def mycelium_list(rt: Any, more: tuple[str, ...], lock: str) -> (
        tuple[list[tuple[view.Row | None, dict[str, Any]]], set[str], dict[str, tuple[Any, Any]]]):  # fmt: skip
    """Return Mycelium's titles with the columns ``more``, which of their folders are on the mount, and its ``_playability``.

    A title without a path on the share is there too, with ``None`` as its row.
    ``lock`` is the name of the caller's own lock file for the look at the mount. Only folder names are read there.

    Raises
    ------
    Hold
        Mycelium is stopped, its mount is away, or its list can't be read.
    """
    if not records.wants_running(rt.db, MYCELIUM):
        raise Hold("Mycelium is not installed or is stopped")
    _share_mounted(rt, MYCELIUM)
    _share_answers(rt, MYCELIUM)
    try:
        listed, plays = read_copy(_db_folder(rt, MYCELIUM), "requests.db", lambda con: (_read_items(con, more), _playability(con)))
    except OSError as exc:
        raise Hold(f"Mycelium's list can't be read ({exc.strerror or exc})") from None
    rows = [(_item(raw), raw) for raw in listed]
    return rows, set(_mount(rt, rt.settings.paths.virtual_root, [row for row, _ in rows if row], {}, MYCELIUM, lock)), plays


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
            page, size = box.get("Metadata") or [], box.get("totalSize")
            if size is None and box.get("size") == len(page) < PAGE:  # no total: only a page that is not full is the last
                size = len(out) + len(page)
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


def _files(item: Mapping[str, Any], *, trashed: bool = False) -> list[str]:
    """Return the item's files, or only those that Plex has in its trash."""
    return [p["file"] for m in item.get("Media") or [] for p in m.get("Part") or [] if p.get("file")
            and (not trashed or item.get("deletedAt") or m.get("deletedAt") or p.get("deletedAt"))]  # fmt: skip


def _guids(item: Mapping[str, Any]) -> dict[str, frozenset[str]]:
    return view.guid_ids([g.get("id", "") for g in item.get("Guid") or []] or [item.get("guid") or ""])


def _library(plex: _Plex, source: str = CLYDE, others: Iterable[str] = ()) -> Library:
    """Read Plex's libraries; ``others``: streaming apps the view does not follow, so Plex may read their folders itself."""
    out = Library(source=source)
    try:
        for section in plex.get("/library/sections").get("Directory") or []:
            if section.get("type") not in ("movie", "show"):
                continue
            key = str(section["key"])
            for folder in (loc["path"].rstrip("/") for loc in section.get("Location") or []):
                if _below(folder, VIEW):
                    out.views.append((key, folder))
                elif _below(VIEW, folder or "/"):  # a folder around the view, so around the mount too
                    out.views.append((key, VIEW))
                    out.direct = True
                elif _below(folder, VIRTUAL):
                    out.direct |= not any(_below(folder, f"{VIRTUAL}/{app}") for app in others)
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
        out.review[f"{view.clean(title)} (local)"] = "Plex has no id for it" if not ids else "Plex has no episode number for it"
        return
    if out.source == MYCELIUM and "imdb" not in ids:
        out.review[f"{view.clean(title)} (local)"] = "Plex has no IMDb id for it, and Mycelium has no other"
    elif out.source == CLYDE and ids.keys() == {"tvdb"}:
        out.review[f"{view.clean(title)} (local)"] = "Plex has only a TVDB id for it, and Clyde has none of those"
    out.local.append(view.Local(kind, title, ids, season, episode, local, frozenset(_files(item, trashed=True))))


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


def _on_disk(rt: Any, root: str, found: view.Matches, library: Library, data: str) -> tuple[set[str], set[str], set[str]]:
    """Return the titles with a local file that exists, those where that can't be said, and those of them that lie outside.

    Plex keeps listing a file after it is gone, because its trash is not emptied by itself here.
    """
    if not found.files and not found.maybe:
        return set(), set(), set()
    if not data:
        raise Hold("Plex has no media folder StackHull knows")
    host = {f: _host_path(f, data) for names in (found.files, found.maybe) for fs in names.values() for f in fs}
    folders = {f: h for f in library.folders if (h := _host_path(f, data))}
    try:
        state, away = virtual_probe.existing({h for h in host.values() if h}, set(folders.values()), data, root,
                                             str(rt.paths.locks / "virtual-library-local.lock"))  # fmt: skip
    except OSError as exc:
        raise Hold(f"the media folder: {exc}") from None
    if data in away:
        raise Hold("the media folder is missing or empty")
    hidden, frozen, outside = set(), set(), set()
    for key in found.files.keys() | found.maybe.keys():
        answers = {_answer(host[f], state, away) for f in found.files.get(key, ())}
        if "yes" in answers:
            hidden.add(key)
            continue
        answers |= {"unknown" if a == "yes" else a for f in found.maybe.get(key, ()) for a in [_answer(host[f], state, away)]}
        if answers != {"no"}:
            frozen.add(key)
            if "unknown" not in answers:
                outside.add(key)
    return hidden, frozen, outside


def _answer(path: str | None, state: Mapping[str, str], away: Iterable[str]) -> str:
    if path is None:
        return "outside"
    got = state.get(path, "unknown")
    return "unknown" if got == "no" and any(_below(path, folder) for folder in away) else got


def _mount(rt: Any, root: str, rows: list[view.Row], current: Mapping[str, str], source: str,
           lock_name: str = "virtual-library-mount.lock") -> dict[str, dict[str, int]]:  # fmt: skip
    names = view.wanted_folders(rows) | {t[0] for p, x in current.items() if (t := view.target_of(p, x, source))}
    lock = str(rt.paths.locks / lock_name)
    try:
        if source == MYCELIUM:
            # the share is made from the rows, so a row whose folder is there has its file; to list the files themselves
            # would ask TorBox for the size of each one, at every run
            count, there = virtual_probe.folders(posixpath.join(root, source), view.SHARE_TOPS, names, lock)
            folders: dict[str, dict[str, int]] = {f: {} for f in there}
            for row in rows:
                if row.exact in folders:
                    folders[row.exact][row.file] = 0
        else:
            count, folders = virtual_probe.listing(posixpath.join(root, source, view.ALL), names, lock)
    except OSError as exc:
        raise Hold(f"the streaming mount: {exc}") from None
    if not count and (current or any(r.ready for r in rows)):
        raise Hold("the streaming mount is empty")
    return folders


def _missing(last: Mapping[str, Any], now: float) -> dict[str, tuple[str, float]]:
    """Return the links whose file the last run did not find, and when it was first missed: path -> (text, time).

    A time that lies ahead says that the clock was set back. It proves nothing, so the count starts again.
    """
    away = last.get("away")
    return {p: (v[0], v[1]) for p, v in (away.items() if isinstance(away, dict) else ())
            if isinstance(v, list) and len(v) == 2 and isinstance(v[1], int | float) and v[1] <= now}  # fmt: skip


_WORD = f"when that is right, accept it once: `{naming.cmd('storage', 'library', '--accept')}`"


def _doubt(last: Mapping[str, Any], *, rows: int, links: int, local: int, name: str = "Clyde") -> Hold | None:
    """Return why a complete answer is too odd to act on without somebody's word."""
    seen = int(last.get("local") or 0)
    if not rows and links:
        return Hold(f"{name}'s list is empty, but the view has {links} titles",
                    f"look in {name} whether its collection is still there; the runs go on by themselves once its list is "
                    "back. If you emptied it on purpose, take the view out of your Plex libraries and switch the virtual "
                    "library off")  # fmt: skip
    if seen > MANY and (not local or view.is_mass(seen - local, seen)):
        return Hold(f"Plex lists {local} local titles, and {seen} at the last run", _WORD)
    return None


def _hold_back(plan: view.Plan, last: Mapping[str, Any], hidden: set[str]) -> tuple[list[str], set[str]]:
    """Take a mass change out of the plan; return why, and the titles that count as hidden until somebody accepts it."""
    why, known = [], set(last.get("hidden") or [])
    if view.is_mass(len(plan.lost), plan.before):
        why.append(f"{len(plan.lost)} of {plan.before} titles would leave the view at once")
        plan.keep(list(plan.lost))
    elif view.is_most(len(plan.away), plan.before):
        why.append(f"the files of {len(plan.away)} of {plan.before} links are not on the mount")
        plan.keep(plan.lost.keys() - hidden)
    back = plan.gained.keys() & known
    if not view.is_mass(len(back), len(known)):
        return why, set()
    plan.put_off(back)
    return [*why, f"{len(back)} of {len(known)} local titles are gone at once"], back


def _run(ctx: JobContext, *, preview: bool, accept: bool) -> None:
    rt, last = ctx.runtime, load_state(ctx.runtime.paths)
    ctx.step("read")
    source = _source(rt, last)
    name, others = rt.registry.get(source).name, [a for a in _installed(rt) if a != source]
    root = _check_hosts(rt, source)
    for app in others:
        ctx.log(f"note: the view follows {name}; the titles of {rt.registry.get(app).name} are not in it")
    if source == CLYDE and not _keeps_hidden(ctx):  # Mycelium never looks in Plex
        if not preview:
            raise Hold("Clyde still looks for each title in Plex, and would fetch hidden titles again",
                       f"run `{naming.cmd('links', 'sync', CLYDE)}`; Clyde restarts once")  # fmt: skip
        ctx.log("note: a real run waits until Clyde stops looking for its titles in Plex")
    rows = _rows(rt, source)
    plex = _Plex(ctx)
    library = _library(plex, source, others)
    ctx.check_cancel()
    with view.Tree(root, source) as tree:
        current = tree.read()
        mount = _mount(rt, root, rows, current, source)
        offer = view.streams(rows, mount)
        found = view.match(view.tracked(offer, current), library.local)
        hidden, frozen, outside = _on_disk(rt, root, found, library, plex.data)
        playing = _playing(plex, library)  # last: somebody may have started a title meanwhile
        now = _clock()
        missed = _missing(last, now)
        plan = view.plan(offer, current, app=source, foreign=tree.foreign, hidden=hidden,
                         refused=found.conflict, frozen=frozen, playing=playing, accept=accept, on_mount=mount,
                         away={p: text for p, (text, since) in missed.items() if now - since >= AWAY_S})  # fmt: skip
        odd = None if accept else _doubt(last, rows=len(rows), links=len(current), local=len(library.local),
                                        name=name)  # fmt: skip
        held, back = ([], set()) if accept or odd else _hold_back(plan, last, hidden)
        review = {**offer.review, **{k: "its ids contradict those of a local title" for k in found.conflict},
                  **library.review}  # fmt: skip
        counts = {"linked": plan.linked, "hidden": len(hidden), "review": len(review), "missing": offer.missing,
                  "unknown": len(frozen - outside), "outside": len(outside), "waiting": plan.waiting,
                  "playing": plan.playing, "blocked": plan.blocked,
                  "added": len(plan.add), "removed": len(plan.remove)}  # fmt: skip
        _report(ctx, counts, review, library, plan, preview)
        if odd:
            raise odd
        for why in held:
            ctx.log(f"{'a real run would hold' if preview else 'held'} back: {why}")
        if preview:
            return
        ctx.step("apply")
        pending = _folders([*plan.add, *plan.remove]) | set(last.get("scan") or [])
        try:
            done, pruned = _apply(tree, plan)
            pending |= {parent for p in pruned if (parent := p.rpartition("/")[0]) not in pruned}
        finally:  # what was changed is recorded even when a step failed
            _save(rt, {**last, "source": source, "scan": sorted(pending)[:SCANS + 1]})
        counts |= {"added": done[0], "removed": done[1]}
        counts["blocked"] += len(plan.add) - done[0]
        links = tree.read()
        counts["linked"] = len(links)
    ctx.step("scan")
    left, asked = _scan(plex, library, pending)
    ctx.log(f"asked Plex for {asked} scans")
    why = "; ".join(held) or None
    away = {p: [text, missed[p][1] if missed.get(p, ("",))[0] == text else now] for p, text in plan.away.items()
            if p not in plan.remove}  # fmt: skip
    hidden |= back | (frozen & set(last.get("hidden") or []))  # hidden until the opposite is certain
    _save(rt, {"source": source, "at": now_iso(), "tried": now_iso(), "held": why, "hint": _WORD if held else "",
               "partly": bool(held), "counts": counts, "hidden": sorted(hidden), "away": away,
               "local": len(library.local), "review": dict(sorted(review.items())[:SAMPLES]), "scan": left,
               "in_plex": bool(library.views), "direct": library.direct})  # fmt: skip
    if done != (0, 0) or last.get("held") != why:
        ctx.mark_acted()
        activity.record(rt.db, actor="system", action=KIND, target=view.LIBRARY,
                        detail={"ok": not held, **counts, **({"error": why} if held else {})})  # fmt: skip


def _report(ctx: JobContext, counts: Mapping[str, int], review: Mapping[str, str], library: Library, plan: view.Plan,
            preview: bool) -> None:  # fmt: skip
    ctx.log(("preview, nothing is changed: " if preview else "") +
            "{linked} linked, {hidden} hidden because there is a local file, {added} to add, {removed} to remove, "
            "{review} for review, {missing} not on the mount, {unknown} unknown, {outside} with a local file outside the media "
            "folder, {waiting} links whose file is away, {playing} playing, {blocked} blocked"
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


def _apply(tree: view.Tree, plan: view.Plan) -> tuple[tuple[int, int], list[str]]:
    """Add the new links first, so a title that changes its name is never gone in between; return the pruned folders too."""
    tree.make()
    added = sum(tree.add(path, text) for path, text in sorted(plan.add.items()))
    removed = sum(tree.remove(path, text) for path, text in sorted(plan.remove.items()))
    return (added, removed), tree.prune()


def _folders(paths: Iterable[str]) -> set[str]:
    """Return the film and show folders of the changed links."""
    return {"/".join(p.split("/")[:2]) for p in paths}


def _scan(plex: _Plex, library: Library, folders: set[str]) -> tuple[list[str], int]:
    """Ask Plex to scan the changed folders; return those it did not take, for the next run, and the number asked."""
    left, asked, whole = [], 0, set()
    folders = {f for f in folders if f.partition("/")[0] == f or f.partition("/")[0] not in folders}  # the parent covers it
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
    _save(rt, {**last, "tried": now_iso(), "held": why, "hint": hint, "partly": False, "away": {}})  # it was not seen missing all the time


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


def _switched_off(ctx: CheckContext, root: str) -> CheckResult | None:
    """Look at the folder itself: the numbers of the last run say nothing about what somebody did since."""
    folder = f"{root}/{view.LIBRARY}"
    left = others = 0
    try:
        with view.Tree(root, CLYDE) as tree:  # it reads the links to every app
            left, others = len(tree.read()), len(tree.foreign)
    except OSError as exc:
        if not isinstance(exc, FileNotFoundError) or os.path.lexists(root):
            return CheckResult(KIND, "warn", f"{folder} cannot be read ({exc.strerror or exc}), so it is not known what the "
                               "virtual library left there", "look at the owner and the rights of the folder, and delete "
                               "nothing in it before it can be read", {"on": False, "linked": None, "foreign": None})  # fmt: skip
    if not (left or others or any(records.get_app(ctx.db, app) for app in SOURCES)):
        return None
    facts = {"on": False, "linked": left, "foreign": others}
    if others:
        return CheckResult(KIND, "ok", f"the virtual library is off; {folder} still holds {left} links it made and {others} "
                           "entries it did not make", "take the folder out of your Plex libraries. Do not delete it as a "
                           "whole: look at the other entries first", facts)  # fmt: skip
    if not left:
        return CheckResult(KIND, "ok", "the virtual library is off", data=facts)
    return CheckResult(KIND, "ok", f"the virtual library is off; the {left} links it made are still in {folder}",
                       "take the folder out of your Plex libraries, then you can delete it: it holds only links", facts)  # fmt: skip


def check_virtual_library(ctx: CheckContext) -> CheckResult | None:
    """Say whether the view is on, when it was last right, its numbers and why it holds still."""
    paths = ctx.settings.paths
    on = bool(getattr(paths, "virtual_library", False))
    if not getattr(paths, "virtual_root", None) or ctx.paths is None or ctx.db is None:
        return None
    if not on:
        return _switched_off(ctx, paths.virtual_root)
    state = load_state(ctx.paths)
    counts = state.get("counts")
    counts = counts if isinstance(counts, dict) else {}
    facts = {"on": on, "last_run": state.get("at"), "held": state.get("held"), **counts}
    numbers = (f"{counts.get('linked', 0)} streamed titles linked, {counts.get('hidden', 0)} hidden because there is a "
               f"local file, {counts.get('review', 0)} for review")  # fmt: skip
    if counts.get("outside"):
        numbers += f", {counts['outside']} left as they are because their local file lies outside {DATA}"
    if state.get("held"):
        return CheckResult(KIND, "warn", f"the virtual library {'holds back a large change' if state.get('partly') else 'holds still'}: "
                           f"{state['held']}", state.get("hint") or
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
        mount = f"{VIRTUAL}/{state.get('source') or CLYDE}"
        return CheckResult(KIND, "warn", f"a Plex library still reads {mount} itself, so it shows titles twice",
                           f"take the folders below {mount} out of your Plex libraries; the ones below {VIEW} "
                           "replace them", facts)  # fmt: skip
    if counts.get("unknown"):
        return CheckResult(KIND, "warn", f"the virtual library can't tell for {counts['unknown']} titles whether their local "
                           f"file is still there, and leaves them as they are ({numbers})",
                           "a folder of a Plex library is missing, empty or not mounted: mount its disk, or take the "
                           "folder out of the library when you no longer use it. If all are there, look for files in "
                           "Plex's trash, for files StackHull may not read (an NFS share can refuse root) and for files whose "
                           "name has another episode number than Plex shows", facts)  # fmt: skip
    return CheckResult(KIND, "ok", f"the virtual library is on: {numbers} (last run {state['at']})", data=facts)


register_kind(KIND, _job, locks=lambda params, rt: [], single_flight=True, quiet=True)
register_check(KIND, check_virtual_library, order=59, phases=["doctor"])
