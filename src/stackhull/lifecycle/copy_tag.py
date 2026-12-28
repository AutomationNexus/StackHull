"""The ``storage.copy_tag`` job: the tag ``virtual-ready`` in Radarr and Sonarr, only while a good streamed copy exists.

StackHull deletes nothing with it. The operator's own Maintainerr rules can require the tag before they delete a local
file, so a wrong one can cost somebody the only good copy. Hence what is not known counts as "no copy". A title gets the
tag when everything was right in two runs in a row, at least half an hour apart, and loses it in the first run in which
something is not. The label belongs to StackHull: one that somebody set by hand goes too.

The streamed side is Mycelium's own list and the folder names of its share. No file on the share is opened or even looked
at, because the first look at a title adds it at the provider again. ``duration_s`` is the length Mycelium measured when a
title was played for the first time. It never measures again, also not after it swapped the release, so the length counts
only with the release (``info_hash``) that StackHull first saw it with. A swap during playback also empties ``quality``. A
release that is gone changes none of these; Mycelium then only notes in ``playability_state`` that it found no stream.

The copy must also be good enough to replace the file: at least 1080p by the name of its release, which is all that Mycelium
notes, and with a soundtrack that is marked with the language chosen for Mycelium. A track without a language is not known.
The title's original language will do too, but only for a local file that surely has no soundtrack in the chosen one
(``original_codes``); else a copy without the English dub of a file would replace it.

Mycelium deletes each of these notes 14 days after its last change, so StackHull remembers what it read (``_proof``). A bad
note always wins; a good one counts for the release it was first seen with, and for a limited time. Without a note the memory
counts in the same way, but only while StackHull looked often enough that no other note can have come and gone unseen. After a
bad note only a later success counts, as an older one can come back with a backup of Mycelium's database. The memory goes on
while a title is away from the list or in it twice; it has no tag then, and a success from that time belongs to no known release.

Radarr or Sonarr without a complete list of titles is left as it is until the next run, and the doctor says so. A single
series that Sonarr says nothing about has no known copy, so it loses the tag and holds up nothing else. After the setting
is switched off the job takes its tag away everywhere, and tries that again until it worked.

This part opens no title. ``copy_prepare`` can do that, for the titles of one Maintainerr collection; it runs at the end of
this job, with the ``Copies`` that were read here.
"""

from __future__ import annotations

import json
import math
import re
import time
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from typing import Any, NamedTuple

from stackhull.core import activity, naming
from stackhull.core.atomic import atomic_write
from stackhull.core.checks import CheckContext, CheckResult, register_check
from stackhull.core.db import now_iso
from stackhull.core.jobs import JobCancelled, JobConflict, JobContext, register_kind
from stackhull.lifecycle import hookctx, records, virtual_library as library
from stackhull.lifecycle.hooks import HookRevoked
from stackhull.storage import virtual_view as view

KIND = "storage.copy_tag"  # the job, its schedule, its activity row and its doctor check
LABEL = "virtual-ready"
STATE = "copy-tag.json"
LOCK = "copy-tag-mount.lock"  # its own: a run of the virtual library at the same time must not cost every title its tag
EVERY_S, JITTER_S, STALE_S = 3600, 120, 3 * 3600
ANSWER_MAX = 64 * 1024 * 1024  # Radarr sends every film in one answer, several kB each
BUDGET_S, WRITE_S = 900.0, 300.0  # Sonarr needs two requests for each series; the changes after that have their own time
PROOF_S = 45 * 86400  # how long a success that Mycelium noted counts
LOOK_S = 7 * 86400  # the longest time between two looks; well under the 14 days after which Mycelium deletes a note
SEEN_S = 60 * 86400  # how long the length of a title that left the list is remembered
APART_S = 30 * 60  # two good runs right after each other would prove no more than one
CHUNK = 100  # titles in one change
SAMPLES = 20
ARRS = {"radarr": ("movie", "movieIds"), "sonarr": ("series", "seriesIds")}  # app -> its list, the ids in a change
SHARP = frozenset({"1080p", "2160p", "4k"})  # Mycelium's words for a picture that may replace a local file
SPOKEN = {"English": {"en", "eng"}, "Dutch": {"nl", "nld", "dut"}, "Dutch, then English": {"nl", "nld", "dut", "en", "eng"},
          "Russian": {"ru", "rus"}, "No preference": None}  # Mycelium's "Audio language" -> its codes  # fmt: skip
# the names Radarr and Sonarr have for an original language, with its codes; one that is not here is not known
ORIGINAL = {name: frozenset(codes.split()) for name, _, codes in (part.strip().partition(": ") for part in """
Afrikaans: af afr; Albanian: sq sqi alb; Arabic: ar ara; Azerbaijani: az aze; Bengali: bn ben; Bosnian: bs bos; Bulgarian: bg bul;
Catalan: ca cat; Chinese: zh zho chi; Croatian: hr hrv; Czech: cs ces cze; Danish: da dan; Dutch: nl nld dut; English: en eng;
Estonian: et est; Finnish: fi fin; Flemish: nl nld dut; French: fr fra fre; Georgian: ka kat geo; German: de deu ger;
Greek: el ell gre; Hebrew: he heb; Hindi: hi hin; Hungarian: hu hun; Icelandic: is isl ice; Indonesian: id ind; Irish: ga gle;
Italian: it ita; Japanese: ja jpn; Kannada: kn kan; Korean: ko kor; Latvian: lv lav; Lithuanian: lt lit; Macedonian: mk mkd mac;
Malay: ms msa may; Malayalam: ml mal; Marathi: mr mar; Mongolian: mn mon; Norwegian: no nor nb nob nn nno; Persian: fa fas per;
Polish: pl pol; Portuguese: pt por; Portuguese (Brazil): pt por; Romanian: ro ron rum; Romansh: rm roh; Russian: ru rus;
Serbian: sr srp; Slovak: sk slk slo; Slovenian: sl slv; Spanish: es spa; Spanish (Latino): es spa; Swedish: sv swe;
Tagalog: tl tgl; Tamil: ta tam; Telugu: te tel; Thai: th tha; Turkish: tr tur; Ukrainian: uk ukr; Urdu: ur urd; Uzbek: uz uzb;
Vietnamese: vi vie""".split(";"))}
ASIDE = ("comment", "visual_impaired", "descriptions")  # ffprobe's marks of a soundtrack that is not the main one
# why a copy does not count yet, when opening it once can change that
UNOPENED, SILENT = "never opened, so its length is not known", "nothing recent says that it plays"
ABSENT = "it is not on the mount"
FOREIGN = "no soundtrack is marked with a language that will do"
BLURRED = "its picture is below 1080p, or its quality is not known"
UNFINISHED = "the last run did not finish, or it is still going, so the tags may be out of date"
_clock = time.time
_LENGTH = re.compile(r"(?:([0-9]+):)?([0-9]{1,2}):([0-9]{2})(?:\.[0-9]+)?")


class Incomplete(ValueError):
    """Radarr or Sonarr gave no complete answer."""


def _why(exc: Exception) -> str:
    """Say what went wrong with an app; of an error that is not ours only the type, as its text may hold anything."""
    if isinstance(exc, Incomplete):
        return str(exc)
    return "it took too long" if isinstance(exc, HookRevoked) else f"no complete answer ({type(exc).__name__})"


class Copy(NamedTuple):
    """One streamed copy that can count: its length in seconds and the languages of its soundtracks."""

    length: float | None  # ``None``: not measured, and then it never counts
    marks: frozenset[str]


@dataclass
class Copies:
    """The good streamed copies by IMDb id; none at all while anything about them is unknown.

    Whether the length and the language of one will do depends on the local file: ``_unlike``.
    """

    films: dict[str, Copy] = field(default_factory=dict)
    shows: dict[str, dict[tuple[int, int], Copy]] = field(default_factory=dict)
    wanted: set[str] | None = field(default_factory=set)  # the codes of the chosen language; ``None``: any will do
    seen: dict[str, Any] = field(default_factory=dict)  # row -> [length, the release it was first seen with, last listed at]
    proofs: dict[str, Any] = field(default_factory=dict)  # title -> its ``_proof``
    refused: Counter[str] = field(default_factory=Counter)  # why a title of the list does not count -> how many
    # title (``_key``) -> why it does not count or "", its row, the languages of its soundtracks
    rows: dict[str, tuple[str, str, frozenset[str]]] = field(default_factory=dict)

    def of(self, app: str) -> Mapping[str, Any]:
        """Return the copies that count for Radarr (films) or for Sonarr (series)."""
        return self.films if app == "radarr" else self.shows


@dataclass
class Result:
    """What one app has after a run, and what went wrong there."""

    runs: dict[str, float] = field(default_factory=dict)  # IMDb id -> when its first good run was; 0: it has the tag
    tagged: set[int] = field(default_factory=set)
    added: int = 0
    removed: int = 0
    refused: list[str] = field(default_factory=list)  # why a change did not work
    missed: list[str] = field(default_factory=list)  # why a series could not be checked
    unlike: Counter[str] = field(default_factory=Counter)  # why a copy cannot stand in for its local file -> how many titles


# ---------------------------------------------------------------- state


def _load(paths: Any) -> dict[str, Any]:
    """Return the record of the last runs; a damaged or unreadable one raises, as nobody knows then what was seen before."""
    try:
        state = json.loads((paths.root / STATE).read_bytes())
    except FileNotFoundError:
        return {}
    if not isinstance(state, dict) or not all(isinstance(state.get(k, {}), dict) for k in ("seen", "proofs", "runs")) or not all(
            isinstance(r, dict) and all(type(at) in (int, float) for at in r.values()) for r in state.get("runs", {}).values()):  # fmt: skip
        raise ValueError("not a record")
    return state


def _save(rt: Any, state: Mapping[str, Any]) -> None:
    atomic_write(rt.paths.root / STATE, json.dumps(state, sort_keys=True).encode(), 0o600)


def _on(settings: Any) -> bool:
    return bool(settings.paths.virtual_root and settings.paths.virtual_ready_tag)


def _settled(state: Mapping[str, Any]) -> bool:
    """Say whether no tag of ours can be left: it was never on, or the last removal worked."""
    return not state or state.get("clean") is True


def tags_left(paths: Any) -> bool:
    """Say whether a title may still have the tag; also when the record does not tell."""
    try:
        return not _settled(_load(paths))
    except (OSError, ValueError):
        return True


# ---------------------------------------------------------------- the streamed side


def _measured(tracks: Any) -> float | None:
    """Return ``duration_s`` of what Mycelium's probe wrote down; ``None``: it never measured the real stream."""
    try:
        length = json.loads(tracks)["duration_s"]
        return float(length) if not isinstance(length, bool) and math.isfinite(length) and length > 0 else None
    except (LookupError, TypeError, ValueError, OverflowError, RecursionError):
        return None


def _wanted(rt: Any) -> set[str] | None:
    """Return the codes of the language chosen for Mycelium, English when that is not known; ``None``: any will do."""
    rec = records.get_app(rt.db, "mycelium")
    chosen = ((rec.options.get("settings") or {}) if rec else {}).get("audio_language")
    return SPOKEN.get(chosen if isinstance(chosen, str) else "English", SPOKEN["English"])


def _marks(tracks: Any) -> frozenset[str]:
    """Return the languages of the soundtracks, "" for one without a mark; a commentary or a description is left out."""
    marks = set()
    try:
        for track in json.loads(tracks)["audio"]:
            tags, use = track.get("tags") or {}, track.get("disposition") or {}
            if any(use.get(k) for k in ASIDE) or "comment" in str(tags.get("title")).lower():
                continue
            marks.add(_code(tags.get("language") or track.get("language")))
    except (AttributeError, LookupError, TypeError, ValueError, RecursionError):
        pass
    return frozenset(marks)


def _code(mark: Any) -> str:
    """Return the language in a mark such as ``en-US``; "" for none and for "undetermined"."""
    code = re.split("[-_]", mark.strip().lower())[0] if isinstance(mark, str) else ""
    return "" if code == "und" else code


def original_codes(item: Mapping[str, Any], file: Any, wanted: set[str] | None) -> frozenset[str]:
    """Return the codes of the title's original language when they will do for a copy of this local file, else none.

    That takes a file that surely has soundtracks in the original language only: any other one, the chosen language or a dub,
    would be lost with the file. Radarr and Sonarr write the languages as ``eng/ben`` and count the soundtracks, so one without
    a mark shows as a part that is missing or empty.
    """
    info = file.get("mediaInfo") if isinstance(file, dict) else None
    named, tongue = (info.get("audioLanguages") if isinstance(info, dict) else None), item.get("originalLanguage")
    if wanted is None or not isinstance(named, str) or not isinstance(tongue, dict):
        return frozenset()
    local, own = [_code(part) for part in named.split("/")], ORIGINAL.get(str(tongue.get("name")), frozenset())
    if not own.issuperset(local) or info.get("audioStreamCount") != len(local) or wanted.intersection(local):
        return frozenset()
    return own


def speaks(marks: frozenset[str], wanted: set[str] | None, more: Iterable[str]) -> bool:
    """Say whether a copy has a soundtrack in the chosen language, or in one of the codes of ``original_codes``."""
    return bool(marks if wanted is None else marks & {*wanted, *more})


def _recent(at: Any, most: float, now: float) -> bool:
    """Say whether a time is at most ``most`` seconds ago; one in the future is not, as then a clock was set back."""
    return type(at) in (int, float) and 0 <= now - at <= most


def _proof(note: tuple[Any, Any] | None, old: Any, release: str, now: float) -> list[Any] | None:
    """Return what is known about whether a title plays: its release, status, last success and StackHull's last look.

    ``release`` is empty while it is not clear which one a new success would belong to.
    """
    whose, status, last, look = old if isinstance(old, list) and len(old) == 4 else (release, "playable", None, None)
    last = last if type(last) in (int, float) else None
    if status != "playable":  # a look in the future: a clock was set back, and no real success could be later than that
        look = min(look, now) if type(look) in (int, float) else now
    if note is None:
        if status != "playable":  # after that time an older success is too old anyway
            return [whose, status, last, look] if now - look <= PROOF_S else None
        if last is None or now - last > PROOF_S:
            return None
        # after too long without a look a failure can have come and gone, so then only a later success counts
        return [whose, status if _recent(look, LOOK_S, now) else "unknown", last, now]
    try:
        ok = datetime.strptime(note[1], "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC).timestamp()
    except (TypeError, ValueError):
        ok = None
    if note[0] != "playable" or ok is None:
        return [whose, "unknown" if note[0] == "playable" else str(note[0]), last if ok is None else ok, now]
    if status != "playable" and ok <= look:
        return [whose, status, last, look]  # from before the failure: Mycelium's database was restored
    # not later than the last success, so nothing new: a swap leaves the note as it is, and it is still about the release of that
    # time, or still from before the failure. A last success in the future must not hold back the real ones
    if last is not None and (ok == last or ok < last <= now):
        return [whose, status, last, now]
    return [release, "playable", ok, now]


def _lengths(before: Mapping[str, Any], now: float) -> dict[str, list[Any]]:
    """Return the lengths seen before that are not damaged; one without a time is from an older version."""
    good = {key: old for key, old in before.items() if isinstance(old, list) and len(old) in (2, 3)}
    return {key: [*old[:2], min(old[2], now) if len(old) == 3 and type(old[2]) in (int, float) else now]
            for key, old in good.items()}  # fmt: skip


def _copies(rt: Any, last: Mapping[str, Any], now: float) -> Copies:
    """Return the copies that can stand in for a local file; ``Hold``: that is not known now."""
    before, proofs = _lengths(last.get("seen", {}), now), last.get("proofs", {})
    listed, there, notes = library.mycelium_list(rt, ("id", "spore_tracks", "quality", "info_hash"), LOCK)
    read = _clock()  # a title can be opened while this runs; measured from ``now`` that success would be in the future
    rows = [(row, raw) for row, raw in listed if row]
    ids = {str(raw["id"]) for _, raw in listed}  # also the rows without a path: they keep their old length too
    out = Copies(seen={key: [*old[:2], now if key in ids else old[2]]
                       for key, old in before.items() if key in ids or now - old[2] <= SEEN_S}, wanted=_wanted(rt))  # fmt: skip
    paths, owners = Counter((row.exact, row.file) for row, _ in rows), {}
    titles = Counter(key for row, raw in listed for key in {_noted(raw), _key(row) if row else None})
    named = {_key(row): str(raw["info_hash"] or "").lower() for row, raw in rows if "imdb" in row.ids}
    for key in {*proofs, *named}:  # also a title that is away, or there twice: its note goes on, but not for a known release
        if proof := _proof(notes.get(key), proofs.get(key), named.get(key, "") if titles[key] == 1 else "", now):
            out.proofs[key] = proof
    played = Counter(_played(row, raw) for row, raw in rows)
    # when no file of a pack has the number of an episode, Mycelium plays the largest one for it
    doubtful = {row.ids.get("imdb") for row, raw in rows if (file := _played(row, raw)) and played[file] > 1}
    for row, _ in rows:  # a film or show folder belongs to one title
        owners.setdefault(_home(row), set()).update(row.ids.values())
    for row, raw in rows:
        key, length, release = str(raw["id"]), _measured(raw["spore_tracks"]), str(raw["info_hash"] or "").lower()
        if length is not None and (key not in out.seen or out.seen[key][0] != length):
            out.seen[key] = [length, release if raw["quality"] is not None else None, now]
        proof = out.proofs.get(_key(row))
        marks, title = _marks(raw["spore_tracks"]), _key(row)
        why = _refusal(row, there, twice=paths[row.exact, row.file] > 1 or len(owners[_home(row)]) > 1)
        if not why and titles[title] > 1:
            why = "Mycelium lists it more than once and does not say which one plays"
        if not why:
            why = _flaw(raw, Copy(length, marks), out.seen.get(key), out.proofs.get(title), out.wanted, read)
        if not why and row.kind == "episode" and row.ids["imdb"] in doubtful:
            why = "several episodes of the series seem to play the same file"
        out.rows[title] = why or "", key, marks
        if why:
            out.refused[why] += 1
        elif row.kind == "movie":
            out.films[row.ids["imdb"]] = Copy(length, marks)
        else:
            out.shows.setdefault(row.ids["imdb"], {})[row.season or 0, row.episode or 0] = Copy(length, marks)
    return out


def _flaw(raw: Mapping[str, Any], copy: Copy, seen: Any, proof: Any, wanted: set[str] | None, now: float) -> str:
    """Return why a copy is not good enough by itself, or ""; ``_unlike`` then compares it with the local file."""
    release, sharp = str(raw["info_hash"] or "").lower(), str(raw["quality"]).strip().lower() in SHARP
    if copy.length is None:  # the picture first: opening a title does not make it better
        return UNOPENED if sharp else BLURRED
    if raw["quality"] is None or not release or seen[1] != release:
        return "its release was swapped after its length was measured"
    if not sharp:
        return BLURRED
    if not proof or proof[:2] != [release, "playable"] or not _recent(proof[2], PROOF_S, now):
        return SILENT
    # whether a mark is the right one depends on the local file too
    return "" if (copy.marks if wanted is None else copy.marks - {""}) else FOREIGN


def _key(row: view.Row) -> str:
    """Return the name of a title in Mycelium's ``playability_state``."""
    number = f":S{row.season or 0:02d}E{row.episode or 0:02d}" if row.kind == "episode" else ""
    return f"{row.ids.get('imdb')}{number}"


def _noted(raw: Mapping[str, Any]) -> str | None:
    """Return the name under which Mycelium notes how a row of its list played; one without a path has a name too."""
    imdb, season, episode = view.ids_of(imdb=raw["imdb_id"]).get("imdb"), raw["season"], raw["episode"]
    return f"{imdb}:S{season:0>2}E{episode:0>2}" if imdb and season and episode else imdb


def _played(row: view.Row, raw: Mapping[str, Any]) -> tuple[Any, ...] | None:
    """Return what tells the file behind an episode: its release and its exact length."""
    length = _measured(raw["spore_tracks"])
    if row.kind != "episode" or length is None:
        return None
    return row.ids.get("imdb"), str(raw["info_hash"] or "").lower(), length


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
    return None if row.exact in there else ABSENT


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


def _unlike(item: Mapping[str, Any], file: Any, copy: Copy | None, wanted: set[str] | None, *, film: bool) -> str:
    """Return why a copy cannot stand in for a local file, or ""."""
    local = _seconds(file)
    if copy is None or copy.length is None:
        return "not every local file has a good copy"
    if local is None or abs(local - copy.length) > (min(local * 0.02, 180) if film else max(local * 0.03, 60)):
        return "the lengths differ, or that of the local file is not known"
    return "" if speaks(copy.marks, wanted, original_codes(item, file, wanted)) else FOREIGN


def series_files(http: Any, show: int) -> tuple[dict[tuple[Any, Any], Any], list[dict[str, Any]]]:
    """Return ``(season and number -> local file, all episodes)``; no files unless each one is one ordinary episode."""
    files = {f["id"]: f for f in _list(http, f"episodefile?seriesId={show}")}
    episodes, holds = _list(http, f"episode?seriesId={show}"), {}
    for e in episodes:
        if e.get("episodeFileId"):
            holds.setdefault(e["episodeFileId"], []).append((e.get("seasonNumber"), e.get("episodeNumber")))
    plain = holds.keys() == files.keys() and all(len(numbers) == 1 and numbers[0][0] != 0 for numbers in holds.values())
    return ({numbers[0]: files[f] for f, numbers in holds.items()} if plain else {}), episodes


def _whole_series(http: Any, item: Mapping[str, Any], copies: Mapping[tuple[int, int], Copy], wanted: set[str] | None) -> str:
    """Return "" when every local file of the series is one ordinary episode with a good copy, else why not."""
    files, _ = series_files(http, item["id"])
    if not files:
        return "it has no local file, a special, or a file with more than one episode"
    return next((why for number, file in files.items() if (why := _unlike(item, file, copies.get(number), wanted, film=False))), "")


def app_hook(ctx: JobContext, app: str, mode: str) -> Any:
    """Return the armed context of an app; for Radarr and Sonarr with the key."""
    hook = hookctx.build_context(ctx, app, mode=mode, transport=partial(hookctx._transport, limit=ANSWER_MAX))
    hook.arm(BUDGET_S)
    if app in ARRS:
        hook.http.headers["X-Api-Key"] = hook.secrets.get("api_key").reveal()
    return hook


def label_id(http: Any) -> int | None:
    """Return the id of the tag in an app; ``None``: there is no such label."""
    return next((t["id"] for t in _list(http, "tag") if str(t.get("label")).lower() == LABEL), None)


def _mark(ctx: JobContext, http: Any, app: str, tag: int, word: str, some: Iterable[int], names: Mapping[int, str],
          out: Result) -> set[int]:  # fmt: skip
    """Add or remove the tag on some titles, a part at a time; return those where it worked."""
    (path, ids), order, done = ARRS[app], sorted(some), []
    for at in range(0, len(order), CHUNK):
        part = order[at:at + CHUNK]
        try:
            _change(http, "PUT", f"{path}/editor", {ids: part, "tags": [tag], "applyTags": word})
        except JobCancelled:
            raise
        except Exception as exc:  # whatever it was: the other parts can still work
            out.refused.append(_why(exc))
        else:
            done += part
    sign = "+" if word == "add" else "-"
    for item in done[:SAMPLES]:
        ctx.log(f"{sign} {names[item]}")
    if len(done) > SAMPLES:
        ctx.log(f"{sign} ... and {len(done) - SAMPLES} more")
    return set(done)


def _sync(ctx: JobContext, app: str, copies: Copies, before: Mapping[str, float], now: float) -> Result:
    """Bring the tag in one app in line; without its complete list of titles an error, and nothing is written."""
    path, out = ARRS[app][0], Result()
    hook = app_hook(ctx, app, "reconcile")
    http = hook.http
    tag = label_id(http)
    if tag is None and not copies.of(app):
        return out
    items = _list(http, path)
    if any(not isinstance(i.get("tags"), list) for i in items):
        raise Incomplete(f"no complete answer to {path}: a title without its tags")
    names, have = {i["id"]: str(i.get("title")) for i in items}, {i["id"] for i in items if tag in i["tags"]}
    ids = [(view.ids_of(imdb=i.get("imdbId")).get("imdb"), i) for i in items]
    times = Counter(imdb for imdb, _ in ids)
    streamed = {imdb: i for imdb, i in ids if imdb in copies.of(app) and times[imdb] == 1}
    asked = {i["id"] for i in streamed.values()}
    if tag is None:  # so no title has it
        lost = set()
    else:  # what needs no further question goes first: the answers about the rest can take long, or never come
        lost = _mark(ctx, http, app, tag, "remove", have - asked, names, out)
    want: set[int] = set()
    for imdb, item in streamed.items():
        ctx.check_cancel()
        try:
            if app == "sonarr":
                why = _whole_series(http, item, copies.shows[imdb], copies.wanted)
            elif item.get("hasFile") is True:
                why = _unlike(item, item.get("movieFile"), copies.films[imdb], copies.wanted, film=True)
            else:
                why = "there is no local file"
        except JobCancelled:
            raise
        except Exception as exc:  # nothing is known about this series, so it counts as one without a copy
            out.missed.append(_why(exc))
            continue
        if why:
            out.unlike[why] += 1
            continue
        first = before.get(imdb)
        if first is None or first > now or (first == 0 and item["id"] not in have):  # new, a clock set back, or it lost the tag
            first = now
        out.runs[imdb] = first
        if now - first >= APART_S:
            want.add(item["id"])
    hook.arm(WRITE_S)
    if tag is not None:
        lost |= _mark(ctx, http, app, tag, "remove", have & asked - want, names, out)
    new: set[int] = set()
    if want - have and not out.refused:  # an app that refused to take a tag away gets no new ones
        try:
            tag = tag if tag is not None else _change(http, "POST", "tag", {"label": LABEL}).json()["id"]
            new = _mark(ctx, http, app, tag, "add", want - have, names, out)
        except JobCancelled:
            raise
        except Exception as exc:  # the label could not be made
            out.refused.append(_why(exc))
    out.tagged, out.added, out.removed = have - lost | new, len(new), len(lost)
    out.runs = {imdb: 0 if streamed[imdb]["id"] in want & out.tagged else at for imdb, at in out.runs.items()}
    return out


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
    now = _clock()
    copies, why, hint, known = Copies(), broken, "", False
    memory = {k: last.get(k, {}) for k in ("seen", "proofs")}  # a look that fails renews nothing
    if on and not unreadable:
        try:
            copies = _copies(rt, last, now)
            memory, known = {"seen": copies.seen, "proofs": copies.proofs}, True
        except library.Hold as exc:
            why, hint = "; ".join(filter(None, (broken, f"{exc}, so no title keeps the tag"))), exc.hint
        except Exception as exc:  # whatever it was: it is not known what can be streamed. Only the type, never a value
            copies, why = Copies(), f"what can be streamed is not known ({type(exc).__name__}), so no title keeps the tag"
    # what is left of the runs before when an app gives no answer: the titles that have the tag and can still be streamed
    runs = {app: {imdb: at for imdb, at in last.get("runs", {}).get(app, {}).items() if at == 0 and imdb in copies.of(app)}
            for app in ARRS}  # fmt: skip
    if on and not unreadable:
        try:  # before a tag is set: a run that is cut off keeps the duty to remove it, and the doctor says so
            _save(rt, {**last, **memory, "clean": False, "runs": runs, "problem": UNFINISHED, "hint": ""})  # fmt: skip
        except OSError as exc:
            known = False
            copies, why = Copies(), f"{STATE} cannot be written ({exc.strerror or type(exc).__name__}), so no title keeps the tag"
        for reason, n in copies.refused.most_common():
            ctx.log(f"{n} in Mycelium do not count: {reason}")
    counts, added, removed, failed = {}, 0, 0, []
    installed = records.installed_apps(rt.db)
    for app in (a for a in ARRS if a in installed):
        name = rt.registry.get(app).name
        try:
            if not records.wants_running(rt.db, app):
                raise Incomplete("it is stopped")
            got = _sync(ctx, app, copies, last.get("runs", {}).get(app, {}), now)
        except JobCancelled:
            raise
        except Exception as exc:  # whatever it was, Docker's errors too: the other app still gets its turn
            failed.append(f"the tags in {name} may be out of date: {_why(exc)}")
            continue
        runs[app], counts[app] = got.runs, len(got.tagged)
        added, removed = added + got.added, removed + got.removed
        for reason, n in got.unlike.most_common():
            ctx.log(f"{n} in {name} have a streamed copy that does not count: {reason}")
        if got.refused:
            failed.append(f"the tags in {name} may be out of date: {'; '.join(dict.fromkeys(got.refused))}")
        if got.missed:
            failed.append(f"{len(got.missed)} series in {name} could not be checked, so they get no tag: "
                          + "; ".join(dict.fromkeys(got.missed)))  # fmt: skip
    why = "; ".join(filter(None, (why, *failed))) or None
    ctx.log(f"{sum(counts.values())} titles have the tag {LABEL}; {added} got it, {removed} lost it" + (f"; {why}" if why else ""))
    if added or removed or why != last.get("problem"):
        ctx.mark_acted()
        activity.record(rt.db, actor="system", action=KIND, target=LABEL, detail={
            "ok": not why, "added": added, "removed": removed, **({"error": why} if why else {})})  # fmt: skip
    if on and not unreadable:
        _save(rt, {**memory, "clean": False, "runs": runs, "counts": counts, "at": now_iso(), "problem": why, "hint": hint})  # fmt: skip
    elif not unreadable:  # what could not be read may still hold the duty to take the tags away
        _save(rt, {**memory, "clean": not failed, "problem": "; ".join(failed) or None})
    if broken:  # a job that succeeds would not show that something was wrong
        raise RuntimeError(broken)
    if known:  # last, with all tags done and written down: what goes wrong there changes none of them
        from stackhull.lifecycle import copy_prepare  # it imports this module

        copy_prepare.run(ctx, copies)


def _tick(rt: Any) -> int | None:
    if not _on(rt.settings) and not tags_left(rt.paths):
        return None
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
    if state.get("problem"):
        return CheckResult(KIND, "warn", f"the tag {LABEL}: {state['problem']} (last complete run: {state.get('at') or 'none'})",
                           state.get("hint") or f"it runs every hour; {again}", facts)  # fmt: skip
    if not state.get("at"):
        return CheckResult(KIND, "ok", f"the tag {LABEL} is on; the first run comes within the hour", data=facts)
    if _age(state["at"]) > STALE_S:
        return CheckResult(KIND, "warn", f"the tag {LABEL} was last checked at {state['at']}, so it may be wrong by now",
                           f"it should run every hour; {again}", facts)  # fmt: skip
    return CheckResult(KIND, "ok", f"the tag {LABEL} is on: {counts.get('radarr', 0)} films and {counts.get('sonarr', 0)} "
                       f"series have it (last run {state['at']})", data=facts)  # fmt: skip


register_kind(KIND, _job, locks=lambda params, rt: [], single_flight=True, quiet=True)
register_check(KIND, check_copy_tag, order=60, phases=["doctor"])
