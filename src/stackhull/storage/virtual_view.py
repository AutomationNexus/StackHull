"""The virtual library view: names, matching and planning, and the folder of links itself.

``<virtual_root>/library`` holds one relative link per streamed title that has no local file. Plex reads the whole
virtual folder at another path, so only a relative link resolves for it.

The first part of this module is pure: it reads nothing and decides everything. ``Tree`` is the only code that touches
the view. It works with directory descriptors and never follows a link, because the app that streams can write to the
virtual folder too. A link belongs to the view only when it lies at the right depth and points exactly where the view
points; every other file, folder and link in there is foreign and stays as it is.
"""

from __future__ import annotations

import os
import re
import stat
import unicodedata
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field

from stackhull.core import naming

LIBRARY = "library"  # the view's folder in ``virtual_root``; never an app id (``registry.VIEW_FOLDER``)
MOVIES, SHOWS = "Movies", "TV Shows"
ALL = "__all__"  # the folder of the streaming mount that holds one folder per release
VIDEO = frozenset({".mkv", ".mp4", ".m4v", ".avi", ".mov", ".ts", ".m2ts", ".mts", ".wmv", ".mpg", ".mpeg", ".webm",
                   ".flv", ".vob", ".iso"})  # fmt: skip
TITLE_BYTES = 150  # a file name holds 255 bytes; the year, the id, the episode and the ending come after the title
MASS_MIN, MASS_SHARE = 25, 0.25  # more than both at once is a mass change

_IDS = {"tmdb": re.compile(r"[1-9][0-9]{0,11}"), "tvdb": re.compile(r"[1-9][0-9]{0,11}"),
        "imdb": re.compile(r"tt[0-9]{5,12}")}  # fmt: skip
_FOLDER = re.compile(r".*\{(tmdb|imdb|tvdb)-([0-9a-z]+)\}")
_SEASON = re.compile(r"Season ([0-9]{2,5})")
_EPISODE = re.compile(r".* - S([0-9]{2,5})E([0-9]{2,5})\.[0-9a-z]+")
_COPY = re.compile(r"(.+) \([0-9]+\)", re.DOTALL)
_SPAN = re.compile(r"(?<![0-9a-z])s([0-9]{1,4})((?:[ ._-]*e[0-9]{1,4})+)(?![0-9])", re.IGNORECASE)
_RESOLUTION = ((re.compile(r"2160p|\b4k\b|\buhd\b", re.IGNORECASE), 4), (re.compile(r"1080[pi]", re.IGNORECASE), 3),
               (re.compile(r"720p", re.IGNORECASE), 2))  # fmt: skip

Ids = Mapping[str, frozenset[str]]


class ViewError(OSError):
    """The view's folder is not in a state the job may work in."""


@dataclass(frozen=True)
class Row:
    """One title in the streaming app's own list."""

    kind: str  # movie | episode
    title: str
    year: int | None
    ids: Mapping[str, str]  # the ids that are well formed; an episode has those of its show
    season: int | None
    episode: int | None
    file: str
    folders: tuple[str, ...]  # where the file may be, the best guess first
    exact: str | None = None  # the folder the app recorded, if it did
    ready: bool = True  # False: being fetched or replaced; an existing link stays, no new one


@dataclass(frozen=True)
class Local:
    """One film or episode with local files, as Plex lists it."""

    kind: str
    title: str
    ids: Ids
    season: int | None
    episode: int | None
    files: tuple[str, ...]


@dataclass(frozen=True)
class Stream:
    """One title that can be streamed: where its link goes and what the link points to."""

    key: str
    kind: str
    ids: Ids
    season: int | None
    episode: int | None
    path: str  # below the view
    target: tuple[str, str]  # folder and file on the mount


@dataclass
class Streams:
    """What the streaming app offers."""

    titles: dict[str, Stream] = field(default_factory=dict)
    # titles it lists without a file on the mount now (being fetched, being replaced, or not found); no path, no target
    others: dict[str, Stream] = field(default_factory=dict)
    review: dict[str, str] = field(default_factory=dict)  # label -> why it gets no link
    missing: int = 0  # listed, but not on the mount


@dataclass
class Plan:
    """What one run changes, and the numbers it reports."""

    add: dict[str, str] = field(default_factory=dict)  # path -> link target
    remove: dict[str, str] = field(default_factory=dict)
    lost: set[str] = field(default_factory=set)  # titles without any link afterwards
    gained: set[str] = field(default_factory=set)
    linked: int = 0
    before: int = 0
    playing: int = 0  # changes put off because the title is playing
    blocked: int = 0  # something else has the link's name


# ---------------------------------------------------------------- names


def clean(text: str, limit: int = TITLE_BYTES) -> str:
    """Return ``text`` as a part of one file name: no separators, control characters, braces or leading dots."""
    text = unicodedata.normalize("NFC", text)
    text = "".join(" " if c in "/\\" or unicodedata.category(c)[0] == "C" else c for c in text)
    text = text.translate(str.maketrans("{}[]", "()()"))  # Plex reads an id in braces
    text = " ".join(text.split()).strip(". ")
    return text.encode()[:limit].decode("utf-8", "ignore").rstrip(". ") or "Untitled"


def ids_of(**raw: object) -> dict[str, str]:
    """Return the well-formed ids among ``raw`` (``tmdb=``, ``imdb=``, ``tvdb=``)."""
    out = {}
    for scheme, value in raw.items():
        text = str(value if value is not None else "").strip()
        if _IDS[scheme].fullmatch(text):
            out[scheme] = text
    return out


def guid_ids(guids: Iterable[str]) -> dict[str, frozenset[str]]:
    """Return the ids in Plex GUIDs, new (``tmdb://603``) and legacy (``com.plexapp.agents.imdb://tt0133093?lang=en``)."""
    out: dict[str, set[str]] = {}
    for guid in guids:
        scheme, sep, rest = str(guid).partition("://")
        scheme = scheme.rpartition(".")[2]
        scheme = {"themoviedb": "tmdb", "thetvdb": "tvdb"}.get(scheme, scheme)
        value = re.split(r"[/?]", rest, maxsplit=1)[0]
        if sep and scheme in _IDS and _IDS[scheme].fullmatch(value):
            out.setdefault(scheme, set()).add(value)
    return {k: frozenset(v) for k, v in out.items()}


def spanned(file: str, season: int) -> set[int]:
    """Return the episodes of ``season`` that a file name such as ``S01E01-E03`` or ``S01E01E02`` names."""
    out: set[int] = set()
    for hit in _SPAN.finditer(file.rpartition("/")[2]):
        if int(hit[1]) != season:
            continue
        numbers = [int(n) for n in re.findall(r"[0-9]+", hit[2])]
        first, last = numbers[0], numbers[-1]
        whole = "-" in hit[2] and first < last <= first + 50
        out.update(range(first, last + 1) if whole else numbers)
    return out


def _key(kind: str, scheme: str, value: str, season: int | None = None, episode: int | None = None) -> str:
    return f"movie:{scheme}-{value}" if kind == "movie" else f"tv:{scheme}-{value}:{season}:{episode}"


def key_of(path: str) -> str | None:
    """Return the title a link path of the view stands for; ``None`` when the view never makes such a path."""
    top, *rest = path.split("/")
    folder = _FOLDER.fullmatch(rest[0]) if rest else None
    if not folder or not _IDS[folder[1]].fullmatch(folder[2]):
        return None
    if top == MOVIES and len(rest) == 2:
        return _key("movie", folder[1], folder[2])
    if top == SHOWS and len(rest) == 3 and (season := _SEASON.fullmatch(rest[1])) and (
            episode := _EPISODE.fullmatch(rest[2])) and int(season[1]) == int(episode[1]):  # fmt: skip
        return _key("episode", folder[1], folder[2], int(season[1]), int(episode[2]))
    return None


def link_text(path: str, target: tuple[str, str], app: str) -> str:
    """Return the relative link from ``path`` in the view to a file on the mount of ``app``."""
    return "../" * (path.count("/") + 1) + "/".join((app, ALL, *target))


def target_of(path: str, text: str, app: str) -> tuple[str, str] | None:
    """Return the folder and file a link points to, or ``None`` when it is not a link the view makes."""
    prefix = "../" * (path.count("/") + 1) + f"{app}/{ALL}/"
    parts = text[len(prefix):].split("/") if text.startswith(prefix) else []
    if key_of(path) is None or len(parts) != 2 or any(p in ("", ".", "..") for p in parts):
        return None
    return parts[0], parts[1]


# ---------------------------------------------------------------- what streams


def _found(row: Row, mount: Mapping[str, Mapping[str, int]]) -> tuple[str, str] | bool | None:
    """Return where the row's file is; ``None``: not on the mount; ``False``: more than one place fits."""
    if row.exact and row.file in mount.get(row.exact, {}):
        return row.exact, row.file
    for guess in row.folders:
        fits = [f for f in mount if (f == guess or ((m := _COPY.fullmatch(f)) and m[1] == guess)) and row.file in mount[f]]
        if fits:
            return (fits[0], row.file) if len(fits) == 1 else False
    return None


def wanted_folders(rows: Iterable[Row]) -> set[str]:
    """Return every folder name the rows may be in."""
    return {f for r in rows for f in (*r.folders, r.exact) if f}


def _aliases(rows: Iterable[Row]) -> tuple[dict[tuple[str, str], str], set[tuple[str, str, str]]]:
    """Return ``(kind, imdb id) -> tmdb id``, and the ids that contradict each other."""
    pairs = {(r.kind, r.ids["imdb"], r.ids["tmdb"]) for r in rows if len(r.ids) > 1}
    imdb, tmdb = Counter((k, i) for k, i, _ in pairs), Counter((k, t) for k, _, t in pairs)
    bad = {(k, "imdb", i) for (k, i), n in imdb.items() if n > 1} | {(k, "tmdb", t) for (k, t), n in tmdb.items() if n > 1}
    return {(k, i): t for k, i, t in pairs if imdb[k, i] == 1}, bad


def label(row: Row) -> str:
    """Name a row for the review list."""
    name = clean(row.title) + (f" ({row.year})" if row.year else "")
    return name if row.kind == "movie" or row.season is None or row.episode is None else (
        f"{name} S{row.season:02d}E{row.episode:02d}")  # fmt: skip


def _rank(row: Row, target: tuple[str, str], size: int) -> tuple[int, int, str, str]:
    """Sort key of one version of a title: the higher resolution, then the larger file, then the name."""
    level = next((n for rx, n in _RESOLUTION if rx.search(row.file) or rx.search(target[0])), 0)
    return -level, -size, *target


def streams(rows: Iterable[Row], mount: Mapping[str, Mapping[str, int]]) -> Streams:
    """Match the app's list with what is on the mount: one file per title, chosen the same way every time."""
    rows, out = list(rows), Streams()
    alias, bad = _aliases(rows)
    by_name = _by_name(mount)
    found: dict[str, list[tuple[Row, tuple[str, str]]]] = {}
    names: dict[tuple[str, str], Counter[tuple[str, int | None]]] = {}
    ids: dict[tuple[str, str], dict[str, set[str]]] = {}
    listed: dict[str, tuple[Row, tuple[str, str]]] = {}
    for row in rows:
        why = _refusal(row, bad)
        if why:
            out.review[label(row)] = why
            continue
        tmdb = row.ids.get("tmdb") or alias.get((row.kind, row.ids.get("imdb", "")))
        scheme, value = ("tmdb", tmdb) if tmdb else ("imdb", row.ids["imdb"])
        key, owner = _key(row.kind, scheme, value, row.season, row.episode), (row.kind, f"{scheme}-{value}")
        listed[key] = row, owner
        names.setdefault(owner, Counter())[clean(row.title), row.year] += 1
        for k, v in {**row.ids, scheme: value}.items():
            ids.setdefault(owner, {}).setdefault(k, set()).add(v)
        if not row.ready:
            continue
        nearby = {f: mount[f] for g in (*row.folders, row.exact) if g for f in by_name.get(g, ())}
        target = _found(row, nearby)
        if target is None:
            out.missing += 1
        elif target is False:
            out.review[label(row)] = "more than one folder on the mount fits"
        else:
            found.setdefault(key, []).append((row, target))
    for key, versions in found.items():
        row, target = min(versions, key=lambda v: _rank(v[0], v[1], mount[v[1][0]][v[1][1]]))
        tag = key.split(":")[1]
        owner = (row.kind, tag)
        name, year = min(names[owner], key=lambda n: (-names[owner][n], n[0], n[1] or 0))
        folder = name + (f" ({year})" if year else "") + f" {{{tag}}}"
        ending = os.path.splitext(target[1])[1].lower()
        path = f"{MOVIES}/{folder}/{folder}{ending}" if row.kind == "movie" else (
            f"{SHOWS}/{folder}/Season {row.season:02d}/{name} - S{row.season:02d}E{row.episode:02d}{ending}")
        out.titles[key] = Stream(key, row.kind, {k: frozenset(v) for k, v in ids[owner].items()}, row.season,
                                 row.episode, path, target)  # fmt: skip
        out.review.pop(label(row), None)  # another version of it was clear
    for key, (row, owner) in listed.items():
        if key not in found:
            out.others[key] = Stream(key, row.kind, {k: frozenset(v) for k, v in ids[owner].items()}, row.season,
                                     row.episode, "", ("", ""))  # fmt: skip
    return out


def _by_name(mount: Iterable[str]) -> dict[str, list[str]]:
    """Return each folder under its own name and under the name it is a numbered copy of."""
    out: dict[str, list[str]] = {}
    for folder in sorted(mount):
        for name in {folder, *([m[1]] if (m := _COPY.fullmatch(folder)) else [])}:
            out.setdefault(name, []).append(folder)
    return out


def _refusal(row: Row, bad: set[tuple[str, str, str]]) -> str | None:
    if not row.ids:
        return "it has no id"
    if any((row.kind, k, v) in bad for k, v in row.ids.items()):
        return "its ids contradict each other"
    if row.kind == "episode" and (row.season is None or row.episode is None):
        return "it has no season or episode number"
    if os.path.splitext(row.file)[1].lower() not in VIDEO:
        return "its file is not a known video type"
    return None


# ---------------------------------------------------------------- what is local


def match(titles: Iterable[Stream], local: Iterable[Local]) -> tuple[dict[str, list[str]], set[str]]:
    """Return the local files of each title that has some, and the titles whose ids contradict the local ones.

    Only ids count, never a name. A film or show is the same when one id agrees and none disagrees.
    """
    index: dict[tuple[object, ...], list[Local]] = {}
    for item in local:
        numbers = {item.episode} if item.kind == "episode" else {None}
        if item.kind == "episode" and item.season is not None:
            for f in item.files:
                numbers |= spanned(f, item.season)
        for scheme, values in item.ids.items():
            for value in values:
                for n in numbers:
                    index.setdefault((item.kind, scheme, value, item.season, n), []).append(item)
    files: dict[str, list[str]] = {}
    conflict: set[str] = set()
    for t in titles:
        hits = {id(i): i for k, vs in t.ids.items() for v in vs for i in index.get((t.kind, k, v, t.season, t.episode), ())}
        for item in hits.values():
            if any(k in item.ids and not item.ids[k] & vs for k, vs in t.ids.items()):
                conflict.add(t.key)
            else:
                files.setdefault(t.key, []).extend(item.files)
    return {k: sorted(set(v)) for k, v in files.items() if k not in conflict}, conflict


# ---------------------------------------------------------------- the plan


def plan(offer: Streams, current: Mapping[str, str], *, app: str, foreign: Iterable[str] = (),
         hidden: Iterable[str] = (), refused: Iterable[str] = (), frozen: Iterable[str] = (),
         playing: Iterable[str] = (), on_mount: Mapping[str, Mapping[str, int]]) -> Plan:  # fmt: skip
    """Decide the changes. ``current`` is the view's own links; the other names are sets of title keys.

    ``hidden``: a local file exists. ``refused``: its ids contradict the local ones. ``frozen``: unknown, so it stays as
    it is. ``playing``: it stays as it is until it ends.
    """
    hidden, refused, frozen, playing = set(hidden), set(refused), set(frozen), set(playing)
    taken = set(foreign)
    out = Plan(before=len(current))
    have: dict[str, dict[str, str]] = {}
    for path, text in current.items():
        have.setdefault(key_of(path) or "", {})[path] = text
    for key in sorted(offer.titles.keys() | have.keys()):
        links, title = have.get(key, {}), offer.titles.get(key)
        want: dict[str, str] = {}
        if key not in hidden and key not in refused:
            if title is not None:
                want = {title.path: link_text(title.path, title.target, app)}
            elif key in offer.others:  # being replaced, or no longer clear: a link that still works stays
                want = {p: t for p, t in links.items() if _lives(p, t, app, on_mount)}
        if want == links or key in frozen:
            continue
        if key in playing:
            out.playing += 1
            continue
        if any("/".join(p.split("/")[:n]) in taken for p in want for n in range(1, p.count("/") + 2)):
            out.blocked += 1
            continue
        out.add |= {p: t for p, t in want.items() if links.get(p) != t}
        out.remove |= {p: t for p, t in links.items() if p not in want}
        if links and not want:
            out.lost.add(key)
        if want and not links:
            out.gained.add(key)
    out.linked = len((current.keys() | out.add.keys()) - out.remove.keys())
    return out


def _lives(path: str, text: str, app: str, on_mount: Mapping[str, Mapping[str, int]]) -> bool:
    target = target_of(path, text, app)
    return target is not None and target[1] in on_mount.get(target[0], {})


def is_mass(changed: int, total: int) -> bool:
    """Say whether ``changed`` of ``total`` titles at once is more than a normal run changes."""
    return changed > MASS_MIN and changed > total * MASS_SHARE


# ---------------------------------------------------------------- the folder

DIR_MODE = 0o755
_TEMP = f".{naming.PREFIX}view.tmp"  # one name: only one run works at a time
_MAX_ENTRIES = 500_000


class Tree:
    """The view's folder, opened once; use it as a context manager.

    Every step goes through a directory descriptor opened without following links, so a folder that is swapped for a
    link under way stops the step instead of moving it somewhere else.
    """

    def __init__(self, virtual_root: str, app: str) -> None:
        self._root, self._app = virtual_root, app
        self._fd = self._dev = -1
        self._empty: list[str] = []
        self._cut_off: list[str] = []  # temporary links of a run that was cut off
        self.foreign: set[str] = set()

    def __enter__(self) -> Tree:
        """Open the virtual folder."""
        if os.symlink not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW"):
            raise ViewError("the virtual library needs Linux")
        self._fd = os.open(self._root, _DIR)
        self._dev = os.fstat(self._fd).st_dev
        return self

    def __exit__(self, *_exc: object) -> None:
        """Close it."""
        os.close(self._fd)

    def read(self) -> dict[str, str]:
        """Return the view's own links as ``{path: text}``; note foreign names and the empty folders it left before."""
        links: dict[str, str] = {}
        self.foreign, self._empty, self._cut_off = set(), [], []
        left = _MAX_ENTRIES
        for path, entry in self._walk():
            left -= 1
            if left < 0:
                raise ViewError(f"{LIBRARY} holds more than {_MAX_ENTRIES} entries")
            if entry is None:
                self._empty.append(path)
            elif target_of(path, entry, self._app) is not None:
                links[path] = entry
            else:
                self.foreign.add(path)
        return links

    def _walk(self) -> Iterator[tuple[str, str | None]]:
        """Yield ``(path, link text)``, ``(path, None)`` for an empty folder and ``(path, "")`` for anything foreign."""
        top = self._top(create=False)
        if top is None:
            return
        try:
            for name in (MOVIES, SHOWS):
                at = self._below(top, name, strict=True)
                if at is not None:
                    yield from self._folder(at, name, 2 if name == SHOWS else 1)
        finally:
            os.close(top)

    def _folder(self, at: int, path: str, depth: int) -> Iterator[tuple[str, str | None]]:
        try:
            with os.scandir(at) as entries:
                names = sorted(e.name for e in entries)
            if not names and path not in (MOVIES, SHOWS):
                yield path, None
            for name in names:
                here = f"{path}/{name}"
                if name == _TEMP and self._link(at, name) is not None:
                    self._cut_off.append(here)
                    continue
                if depth and (inner := self._below(at, name)) is not None:
                    yield from self._folder(inner, here, depth - 1)
                else:
                    yield here, "" if depth else self._link(at, name) or ""
        finally:
            os.close(at)

    def _link(self, at: int, name: str) -> str | None:
        """Return the text of a link the manager made; ``None`` for anything else."""
        st = os.stat(name, dir_fd=at, follow_symlinks=False)
        return os.readlink(name, dir_fd=at) if stat.S_ISLNK(st.st_mode) and st.st_uid == os.geteuid() else None

    def _below(self, at: int, name: str, *, strict: bool = False) -> int | None:
        """Open a folder of the view; ``None`` when it is absent or (without ``strict``) not one of the view's."""
        try:
            fd = os.open(name, _DIR, dir_fd=at)
        except FileNotFoundError:
            return None
        except OSError as exc:
            if strict:
                raise ViewError(f"{name} in the view is a link or a file, not a folder") from exc
            return None
        st = os.fstat(fd)
        if st.st_dev == self._dev and st.st_uid == os.geteuid() and not st.st_mode & 0o022:
            return fd
        os.close(fd)
        if strict:
            raise ViewError(f"{name} must be an ordinary folder that only root can change")
        return None

    def _top(self, *, create: bool) -> int | None:
        if create:
            self._mkdir(self._fd, LIBRARY)
        return self._below(self._fd, LIBRARY, strict=True)

    @staticmethod
    def _mkdir(at: int, name: str) -> None:
        try:
            os.mkdir(name, DIR_MODE, dir_fd=at)
        except FileExistsError:
            return
        fd = os.open(name, _DIR, dir_fd=at)
        try:
            os.fchmod(fd, DIR_MODE)  # the service's umask is 077, and Plex reads as another user
        finally:
            os.close(fd)

    def _parent(self, path: str, *, create: bool) -> int | None:
        at = self._top(create=create)
        for name in path.split("/")[:-1]:
            if at is None:
                return None
            try:
                if create:
                    self._mkdir(at, name)
                inner = self._below(at, name, strict=create)
            finally:
                os.close(at)
            at = inner
        return at

    def add(self, path: str, text: str) -> bool:
        """Make or repoint one link in one step; ``False`` when something foreign has the name."""
        if target_of(path, text, self._app) is None:
            raise ValueError("not a link of the view")
        at = self._parent(path, create=True)
        if at is None:
            return False
        name = path.rpartition("/")[2]
        try:
            try:
                have = self._link(at, name)
                if have is None or target_of(path, have, self._app) is None:
                    return False
            except FileNotFoundError:
                pass
            self._drop_temp(at)
            os.symlink(text, _TEMP, dir_fd=at)
            try:
                os.rename(_TEMP, name, src_dir_fd=at, dst_dir_fd=at)
            except BaseException:
                os.unlink(_TEMP, dir_fd=at)
                raise
            return True
        finally:
            os.close(at)

    def _drop_temp(self, at: int) -> None:
        try:
            if self._link(at, _TEMP) is not None:
                os.unlink(_TEMP, dir_fd=at)
        except FileNotFoundError:
            pass

    def remove(self, path: str, text: str) -> bool:
        """Delete one link of the view if it still is the link that was read; nothing else, ever."""
        if target_of(path, text, self._app) is None:
            raise ValueError("not a link of the view")
        at = self._parent(path, create=False)
        if at is None:
            return False
        name = path.rpartition("/")[2]
        try:
            if self._link(at, name) != text:
                return False
            os.unlink(name, dir_fd=at)
            return True
        except FileNotFoundError:
            return False
        finally:
            os.close(at)

    def prune(self) -> int:
        """Delete the folders of the view that were already empty when it was read; return how many.

        A folder that a run empties stays until the next run, so Plex can still scan it and see that it is empty.
        """
        for path in self._cut_off:
            if (at := self._parent(path, create=False)) is not None:
                try:
                    self._drop_temp(at)
                finally:
                    os.close(at)
        gone = 0
        for path in self._empty:
            while _is_view_folder(path) and self._rmdir(path):
                gone += 1
                path = path.rpartition("/")[0]  # the show, when that was its last season
        return gone

    def _rmdir(self, path: str) -> bool:
        at = self._parent(path, create=False)
        if at is None:
            return False
        name = path.rpartition("/")[2]
        try:
            inner = self._below(at, name)
            if inner is None:
                return False
            os.close(inner)
            os.rmdir(name, dir_fd=at)  # refuses a folder that is not empty, and a link
            return True
        except OSError:
            return False
        finally:
            os.close(at)


def _is_view_folder(path: str) -> bool:
    top, *rest = path.split("/")
    return bool(rest) and _FOLDER.fullmatch(rest[0]) is not None and (
        len(rest) == 1 or (top == SHOWS and len(rest) == 2 and _SEASON.fullmatch(rest[1]) is not None))  # fmt: skip


_DIR = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
