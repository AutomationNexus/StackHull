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
ALL = "__all__"  # the folder of Clyde's mount that holds one folder per release
SHARE_TOPS = {"movies": 2, "series": 3}  # the folders of Mycelium's share, and how deep below the share a file's folder is
SOURCES = ("clyde", "mycelium")  # the apps a link may point to
VIDEO = frozenset({".mkv", ".mp4", ".m4v", ".avi", ".mov", ".ts", ".m2ts", ".mts", ".wmv", ".mpg", ".mpeg", ".webm",
                   ".flv", ".vob", ".iso"})  # fmt: skip
TITLE_BYTES = 150  # a file name holds 255 bytes; the year, the id, the episode and the ending come after the title
MASS_MIN, MASS_SHARE = 25, 0.25  # more than both at once is a mass change
MOST_MIN, MOST_SHARE = 2, 0.5  # the same for links whose file is away: a small view can lose nearly all below 25
SPAN = 50  # one file holds no more episodes than this

_IDS = {"tmdb": re.compile(r"[1-9][0-9]{0,11}"), "tvdb": re.compile(r"[1-9][0-9]{0,11}"),
        "imdb": re.compile(r"tt[0-9]{5,12}")}  # fmt: skip
_FOLDER = re.compile(r".*\{(tmdb|imdb|tvdb)-([0-9a-z]+)\}")
_SEASON = re.compile(r"Season ([0-9]{2,5})")
_EPISODE = re.compile(r".* - S([0-9]{2,5})E([0-9]{2,5})\.[0-9a-z]+")
_COPY = re.compile(r"(.+) \([0-9]+\)", re.DOTALL)
_FIRST = re.compile(r"(?<![0-9a-z])s([0-9]{1,4})[ ._-]*e([0-9]{1,4})(?![0-9])", re.IGNORECASE)
_NEXT = re.compile(r"([ ._-]{0,3})(?:s([0-9]{1,4})[ ._-]*)?e([0-9]{1,4})(?![0-9])", re.IGNORECASE)  # E02, -E02, " - S01E02"
_BARE = re.compile(r"-([0-9]{1,4})(?![0-9a-z])", re.IGNORECASE)  # the -02 of S01E01-02, not the one of -1080p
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
    trashed: frozenset[str] = frozenset()  # those of ``files`` that Plex has in its trash


@dataclass(frozen=True)
class Stream:
    """One title that can be streamed: where its link goes and what the link points to."""

    key: str
    kind: str
    ids: Ids
    season: int | None
    episode: int | None
    path: str  # below the view
    target: tuple[str, str]  # folder and file on the mount; the folder can have several parts (``target_of``)


@dataclass
class Streams:
    """What the streaming app offers."""

    titles: dict[str, Stream] = field(default_factory=dict)
    # titles it lists without a file on the mount now (being fetched, being replaced, or not found); no path, no target
    others: dict[str, Stream] = field(default_factory=dict)
    review: dict[str, str] = field(default_factory=dict)  # label -> why it gets no link
    missing: int = 0  # listed, but not on the mount


@dataclass
class Matches:
    """The local files of the titles that can be streamed, by title key."""

    files: dict[str, list[str]] = field(default_factory=dict)
    maybe: dict[str, list[str]] = field(default_factory=dict)  # it is not certain that these hold this title
    conflict: set[str] = field(default_factory=set)  # the ids contradict those of a local title


@dataclass
class Plan:
    """What one run changes, and the numbers it reports."""

    add: dict[str, str] = field(default_factory=dict)  # path -> link target
    remove: dict[str, str] = field(default_factory=dict)
    away: dict[str, str] = field(default_factory=dict)  # links whose file is not on the mount now, removed or not
    lost: dict[str, set[str]] = field(default_factory=dict)  # title -> the links it loses without getting another
    gained: dict[str, str] = field(default_factory=dict)  # title that had no link -> its new one
    before: int = 0
    repointed: int = 0
    playing: int = 0  # changes put off because the title is playing
    blocked: int = 0  # something else has the link's name

    @property
    def linked(self) -> int:
        """The number of links afterwards."""
        return self.before + len(self.add) - self.repointed - len(self.remove)

    @property
    def waiting(self) -> int:
        """The number of links that stay although their file is away."""
        return len(self.away.keys() - self.remove.keys())

    def keep(self, titles: Iterable[str]) -> None:
        """Leave the links of these titles in place after all."""
        for path in {p for k in titles for p in self.lost.pop(k, ())}:
            self.remove.pop(path, None)

    def put_off(self, titles: Iterable[str]) -> None:
        """Do not add these titles after all."""
        for key in titles:
            self.add.pop(self.gained.pop(key), None)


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


def episodes(file: str) -> tuple[set[tuple[int, int]], set[tuple[int, int]]]:
    """Return the ``(season, episode)`` pairs a file name names, and those it may mean as well.

    It reads what Sonarr writes for a file with several episodes: ``S01E01-02-03`` (Extend), ``S01E01 - S01E02``
    (Duplicate), ``S01E01E02`` (Repeat), ``S01E01-E02`` (Scene), ``S01E01-03`` (Range) and ``S01E01-E03`` (Prefixed Range).

    The name alone does not settle everything. ``S01E01-03`` is a range or the episodes 1 and 3, a number without an "E"
    or an "E10" after a space can belong to the title, and a list may leave an episode out. Those are only possible: they
    count when Plex shows the file under that number.
    """
    name, at = file.rpartition("/")[2], 0
    named: set[tuple[int, int]] = set()
    possible: set[tuple[int, int]] = set()
    while hit := _FIRST.search(name, at):
        season, first = int(hit[1]), int(hit[2])
        at, last, marked = hit.end(), first, []  # marked: the further ones with an "E", and what stands before each
        named.add((season, first))
        while more := _NEXT.match(name, at) or _BARE.match(name, at):
            bare = more.re is _BARE
            number = int(more[1] if bare else more[3])
            own_season = not bare and more[2] is not None
            if (own_season and int(more[2]) != season) or abs(number - first) > SPAN or (bare and number <= last):
                break
            (possible if bare or (" " in more[1] and not own_season) else named).add((season, number))
            if not bare:
                marked.append((more[1], number))
            at, last = more.end(), number
            possible.update((season, n) for n in range(first + 1, number))
        if len(marked) == 1 and marked[0][0] == "-":  # S01E01-E03 and S01E01-S01E03
            named.update((season, n) for n in range(first, marked[0][1]))
    return named, possible - named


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
    return "../" * (path.count("/") + 1) + _home(app) + "/".join(target)


def _home(app: str) -> str:
    return f"{app}/" if app == "mycelium" else f"{app}/{ALL}/"


def share_folder(folder: str) -> bool:
    """Say whether this is a folder of Mycelium's share that holds films or episodes."""
    parts = folder.split("/")
    return (SHARE_TOPS.get(parts[0]) == len(parts) and not any(p in ("", ".", "..") or "\0" in p for p in parts)
            and (len(parts) == 2 or _SEASON.fullmatch(parts[2]) is not None))  # fmt: skip


def target_of(path: str, text: str, app: str) -> tuple[str, str] | None:
    """Return the folder and file a link points to, or ``None`` when it is not a link the view makes for ``app``.

    Clyde has one folder per release. The folder of a file from Mycelium is ``movies/<film>`` or ``series/<show>/<season>``.
    """
    prefix = "../" * (path.count("/") + 1) + _home(app)
    folder, _, file = text[len(prefix):].rpartition("/") if text.startswith(prefix) else ("", "", "")
    if key_of(path) is None or file in ("", ".", ".."):
        return None
    if not share_folder(folder) if app == "mycelium" else folder in ("", ".", "..") or "/" in folder:
        return None
    return folder, file


def is_link(path: str, text: str) -> bool:
    """Say whether the view makes such a link, for any app: those of an app that is gone are still the view's own."""
    return any(target_of(path, text, app) is not None for app in SOURCES)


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


def tracked(offer: Streams, current: Mapping[str, str]) -> list[Stream]:
    """Return every title to look for among the local ones: what can be streamed, and whatever has a link already."""
    linked = {k for p in current if (k := key_of(p))} - offer.titles.keys()
    return [*offer.titles.values(), *(offer.others.get(k) or _from_key(k) for k in sorted(linked))]


def _from_key(key: str) -> Stream:
    kind, tag, *numbers = key.split(":")
    scheme, _, value = tag.partition("-")
    season, episode = (int(numbers[0]), int(numbers[1])) if numbers else (None, None)
    return Stream(key, "movie" if kind == "movie" else "episode", {scheme: frozenset({value})}, season, episode, "", ("", ""))


def _holds(item: Local, file: str) -> tuple[set[tuple[int | None, int | None]], bool]:
    """Return the episodes one local file holds, and whether that is certain.

    Its name says it. Plex's own number settles what the name leaves open, and is all there is for a name without
    numbers. When the two disagree nothing is certain.
    """
    own = (item.season, item.episode)
    named, possible = episodes(file) if item.kind == "episode" else (set(), set())
    return {*named, own}, file not in item.trashed and (not named or own in named or own in possible)


def match(titles: Iterable[Stream], local: Iterable[Local]) -> Matches:
    """Find the local files of each title.

    Only ids count, never a name. A film or show is the same when one id agrees and none disagrees.
    """
    index: dict[tuple[object, ...], list[tuple[Local, str, bool]]] = {}
    for item in local:
        for file in item.files:
            numbers, certain = _holds(item, file)
            for scheme, values in item.ids.items():
                for key in ((item.kind, scheme, v, *n) for v in values for n in numbers):
                    index.setdefault(key, []).append((item, file, certain))
    files: dict[str, set[str]] = {}
    maybe: dict[str, set[str]] = {}
    out = Matches()
    for t in titles:
        for item, file, certain in (h for k, vs in t.ids.items() for v in vs
                                    for h in index.get((t.kind, k, v, t.season, t.episode), ())):  # fmt: skip
            if any(k in item.ids and not item.ids[k] & vs for k, vs in t.ids.items()):
                out.conflict.add(t.key)
            else:
                (files if certain else maybe).setdefault(t.key, set()).add(file)
    out.files = {k: sorted(v) for k, v in files.items() if k not in out.conflict}
    out.maybe = {k: sorted(v) for k, v in maybe.items() if k not in out.conflict}
    return out


# ---------------------------------------------------------------- the plan


def plan(offer: Streams, current: Mapping[str, str], *, app: str, foreign: Iterable[str] = (),
         hidden: Iterable[str] = (), refused: Iterable[str] = (), frozen: Iterable[str] = (),
         playing: Iterable[str] = (), away: Mapping[str, str] | None = None, accept: bool = False,
         on_mount: Mapping[str, Mapping[str, int]]) -> Plan:  # fmt: skip
    """Decide the changes. ``current`` is the view's own links; the other names are sets of title keys.

    A link goes for two reasons only: a local file of its title is proven (``hidden``), or its own file is away for the
    second time (``away``: those the caller has seen missing for long enough; ``accept``: at once). A title that is
    ``refused`` (its ids contradict the local ones) or ``frozen`` (unknown) gets no new link and keeps the one it has, and
    so does a title the app no longer lists, or lists in another state. ``playing``: it stays as it is until it ends.
    A file that now has a link under another number of the same show needs the old one no more.
    """
    playing, unsure = set(playing), {*refused, *frozen}
    hidden = set(hidden) - unsure
    taken, seen = set(foreign), away or {}
    out = Plan(before=len(current))
    have, names = _by_title(offer, current, app)
    for key in sorted(offer.titles.keys() | have.keys()):
        links, title = have.get(key, {}), offer.titles.get(key)
        gone = {p: t for p, t in links.items() if not _lives(p, t, app, on_mount)}
        want: dict[str, str] = {}
        if key not in hidden:
            if title is not None and (key not in unsure or (links and len(gone) == len(links))):
                want = {title.path: link_text(title.path, title.target, app)}
            else:
                out.away |= gone
                want = {p: t for p, t in links.items() if p not in gone or not (accept or seen.get(p) == t)}
        if want == links:
            continue
        if playing & {key, *names.get(key, ())}:
            out.playing += 1
            continue
        if any("/".join(p.split("/")[:n]) in taken for p in want for n in range(1, p.count("/") + 2)):
            out.blocked += 1
            continue
        new = {p: t for p, t in want.items() if links.get(p) != t}
        out.add |= new
        out.repointed += len(new.keys() & links.keys())
        out.remove |= {p: t for p, t in links.items() if p not in want}
        if links and not want:
            out.lost[key] = set(links)
        if new and not links:
            out.gained[key] = next(iter(new))
    # a file that keeps or had a link under another id is neither lost nor gained
    def file(p: str, t: str) -> tuple[str, str]:
        return target_of(p, t, app) or ("", t)  # a link to the app the view followed before

    after = {file(p, t) for p, t in ({**current, **out.add}).items() if p not in out.remove}
    had = {file(p, t) for p, t in current.items()}
    out.lost = {k: ps for k, ps in out.lost.items() if any(file(p, current[p]) not in after for p in ps)}
    out.gained = {k: p for k, p in out.gained.items() if file(p, out.add[p]) not in had}
    for path, number in _renumbered(offer, current, out, app).items():
        if playing & {key_of(path), number}:
            out.playing += 1
        else:
            out.remove[path] = current[path]
    return out


def _renumbered(offer: Streams, current: Mapping[str, str], out: Plan, app: str) -> dict[str, str]:
    """Return the links under a number the app no longer lists, whose file has a link under its new number: path -> title.

    A file whose name holds both numbers has two episodes, so both links are right. A name without numbers does not tell, so
    then the new link must come from this run: two links from earlier runs stay.
    """
    after = {p: t for p, t in {**current, **out.add}.items() if p not in out.remove}
    now: dict[tuple[str, str], list[Stream]] = {}
    for t in offer.titles.values():
        if t.kind == "episode" and target_of(t.path, after.get(t.path, ""), app) == t.target:
            now.setdefault(t.target, []).append(t)
    found: dict[str, str] = {}
    for path, text in current.items():
        own, target = key_of(path), target_of(path, text, app)
        if own is None or target is None or path not in after or own in offer.titles or own in offer.others:
            continue
        old = _from_key(own)
        holds = set().union(*episodes(target[1]))
        for t in now.get(target, ()):
            same_show = any(values & t.ids.get(k, frozenset()) for k, values in old.ids.items())
            told = bool(holds) or t.path in out.add
            if same_show and told and not {(old.season, old.episode), (t.season, t.episode)} <= holds:
                found[path] = t.key
    return found


def _by_title(offer: Streams, current: Mapping[str, str], app: str) -> tuple[dict[str, dict[str, str]], dict[str, set[str]]]:
    """Group the links by title, and return the keys of their own names too.

    The app may learn a better id for a file. The link under the old id then belongs to the title that now has the file.
    """
    owner = {(t.target, t.season, t.episode): k for k, t in offer.titles.items()}
    have: dict[str, dict[str, str]] = {}
    names: dict[str, set[str]] = {}
    for path, text in current.items():
        own = key_of(path)
        if own is None:
            continue
        as_link = _from_key(own)
        key = own if own in offer.titles else owner.get((target_of(path, text, app) or ("", ""), as_link.season,
                                                         as_link.episode), own)  # fmt: skip
        have.setdefault(key, {})[path] = text
        names.setdefault(key, set()).add(own)
    return have, names


def _lives(path: str, text: str, app: str, on_mount: Mapping[str, Mapping[str, int]]) -> bool:
    target = target_of(path, text, app)
    return target is not None and target[1] in on_mount.get(target[0], {})


def is_mass(changed: int, total: int) -> bool:
    """Say whether ``changed`` of ``total`` titles at once is more than a normal run changes."""
    return changed > MASS_MIN and changed > total * MASS_SHARE


def is_most(changed: int, total: int) -> bool:
    """Say whether ``changed`` of ``total`` links is too large a part, however small the view is."""
    return is_mass(changed, total) or (changed > MOST_MIN and changed > total * MOST_SHARE)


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
            elif is_link(path, entry):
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
            with os.scandir(top) as entries:
                others = sorted(e.name for e in entries if e.name not in (MOVIES, SHOWS))
            yield from ((name, "") for name in others)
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

    def make(self) -> None:
        """Make the two folders Plex is pointed at, even while there is nothing to link."""
        for name in (MOVIES, SHOWS):
            if (at := self._parent(f"{name}/x", create=True)) is not None:
                os.close(at)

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
                if have is None or not is_link(path, have):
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
        if not is_link(path, text):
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

    def prune(self) -> list[str]:
        """Delete the folders of the view that were already empty when it was read; return them.

        A folder that a run empties stays until the next run, so Plex can still scan it and see that it is empty.
        """
        for path in self._cut_off:
            if (at := self._parent(path, create=False)) is not None:
                try:
                    self._drop_temp(at)
                finally:
                    os.close(at)
        gone: list[str] = []
        for path in self._empty:
            while _is_view_folder(path) and self._rmdir(path):
                gone.append(path)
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
