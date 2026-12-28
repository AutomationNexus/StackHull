"""The tag ``virtual-ready``: only while every local file of a title has a good streamed copy, and never on a guess.

Windows gets the stand-ins of ``test_virtual_library_mycelium`` for the mount; on Linux the child processes are real.
"""

from __future__ import annotations

import builtins
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from _links_helpers import LinkCtx
from test_virtual_library import POSIX
from test_virtual_library_mycelium import _folders

from stackhull.core import activity
from stackhull.core.checks import CheckContext
from stackhull.core.jobs import JobCancelled, JobConflict
from stackhull.core.mountinfo import MountRecord, MountTable
from stackhull.core.scheduler import Interval
from stackhull.docker.controller import DockerError, DockerUnavailable
from stackhull.lifecycle import copy_tag, hookctx, records, virtual_library as vl
from stackhull.storage import layout, virtual_probe

FILM, SHOW = "tt0133093", "tt0411008"
FILM_DIR, SHOW_DIR = "movies/The Matrix (1999)", "series/Lost"
TOKEN = "fake-stream-token-1"  # noqa: S105
COLUMNS = ("id INTEGER PRIMARY KEY", "token TEXT", "title TEXT", "media_type TEXT", "strm_path TEXT", "imdb_id TEXT",
           "season INTEGER", "episode INTEGER", "year INTEGER", "spore_tracks TEXT", "quality TEXT", "info_hash TEXT")  # fmt: skip
PLAYS = ("content_key TEXT PRIMARY KEY", "status TEXT NOT NULL DEFAULT 'unknown'", "last_ok_provider TEXT", "last_ok_at TEXT",
         "last_fail_reason TEXT", "consecutive_failures INTEGER NOT NULL DEFAULT 0", "updated_at TEXT")  # fmt: skip
OURS, OTHER = 7, 3  # tag ids
ENGLISH = {"codec_name": "eac3", "tags": {"language": "eng"}}  # a soundtrack, as Mycelium's probe writes it down


def _tracks(length, *audio):
    return json.dumps({"duration_s": length, "audio": list(audio) or [ENGLISH]})


class Arr:
    """Radarr or Sonarr: a list of titles, their files and tags, and the calls that came in."""

    def __init__(self, key, path):
        self.key, self.path, self.items = key, path, {}
        self.tags = {OTHER: "keep-me", OURS: "virtual-ready"}
        self.files, self.episodes = {}, {}  # series -> its files, its episodes
        self.calls, self.writes = [], []
        self.answers = {}  # (method, resource) -> an answer, or an error, instead of the real one

    def handle(self, method, url, headers, body):
        u = urlsplit(url)
        path = u.path.removeprefix("/api/v3/")
        self.calls.append((method, path))
        assert headers["X-Api-Key"] == self.key
        data = json.loads(body) if body else None
        if method != "GET":
            self.writes.append((method, path, data))
        if (method, path) in self.answers:
            got = self.answers[method, path]
            if isinstance(got, Exception):
                raise got
            return got[0], [], got[1] if isinstance(got[1], bytes) else json.dumps(got[1]).encode()
        return 200 if method == "GET" else 202, [], json.dumps(self.answer(method, path, parse_qs(u.query), data)).encode()

    def answer(self, method, path, query, data):
        if (method, path) == ("GET", "tag"):
            return [{"id": n, "label": label} for n, label in self.tags.items()]
        if (method, path) == ("POST", "tag"):
            self.tags[OURS] = data["label"]
            return {"id": OURS, "label": data["label"]}
        if (method, path) == ("GET", self.path):
            return list(self.items.values())
        if (method, path) == ("PUT", f"{self.path}/editor"):
            ids, = (v for k, v in data.items() if k.endswith("Ids"))
            for n in ids:
                have = set(self.items[n]["tags"])
                self.items[n]["tags"] = sorted(have | set(data["tags"]) if data["applyTags"] == "add"
                                               else have - set(data["tags"]))  # fmt: skip
            return []
        assert method == "GET" and path in ("episodefile", "episode"), (method, path)
        return (self.files if path == "episodefile" else self.episodes)[int(query["seriesId"][0])]

    def tagged(self):
        return {n for n, item in self.items.items() if OURS in item["tags"]}


class Box:
    """Mycelium with a film and a series that can be streamed, and Radarr and Sonarr with the same as local files."""

    def __init__(self, env, tmp_path, db=None):
        self.rt, self.root = env.rt, (tmp_path / "v").as_posix()
        self.share, self.db = Path(self.root, "mycelium"), db or tmp_path / "requests"
        self.share.mkdir(parents=True)
        self.db.mkdir(exist_ok=True)
        self.mounted, self.logs, self.acted = [self.share.as_posix()], [], False
        self.now = 1_800_000_000.0
        self.radarr, self.sonarr = Arr(env.key("radarr", "api_key"), "movie"), Arr(env.key("sonarr", "api_key"), "series")
        self.setting(virtual_root=self.root, virtual_ready_tag=True)
        self.sql(f"CREATE TABLE virtual_items ({', '.join(COLUMNS)})")
        self.sql(f"CREATE TABLE playability_state ({', '.join(PLAYS)})")
        self.stream(1, f"{FILM_DIR}/The Matrix (1999)", FILM, 6000.4)
        self.stream(2, f"{SHOW_DIR}/Season 01/Lost S01E02", SHOW, 2400, 1, 2)
        self.stream(3, f"{SHOW_DIR}/Season 02/Lost S02E01", SHOW, 2450, 2, 1)
        self.film(11, FILM, "1:40:00")
        self.radarr.items[12] = {"id": 12, "title": "Only here", "imdbId": "tt0000012", "tags": [OTHER], "hasFile": True,
                                 "movieFile": {"id": 912, "mediaInfo": {"runTime": "1:40:00"}}}  # fmt: skip
        self.sonarr.items = {21: {"id": 21, "title": "Lost", "imdbId": SHOW, "tags": [OTHER]},
                             22: {"id": 22, "title": "Not streamed", "imdbId": "tt0000022", "tags": []}}  # fmt: skip
        self.sonarr.files[21] = [{"id": 101, "mediaInfo": {"runTime": "40:00"}}, {"id": 102, "mediaInfo": {"runTime": "0:41:00"}}]
        self.sonarr.episodes[21] = [self.episode(1, 2, 101), self.episode(2, 1, 102), self.episode(2, 2, 0)]

    @staticmethod
    def episode(season, number, file):
        return {"id": season * 100 + number, "seasonNumber": season, "episodeNumber": number, "episodeFileId": file}

    def film(self, n, imdb, length, title="The Matrix"):
        self.radarr.items[n] = {"id": n, "title": title, "imdbId": imdb, "tags": [OTHER], "hasFile": True,
                                "movieFile": {"id": 900 + n, "mediaInfo": {"runTime": length}}}  # fmt: skip

    def setting(self, **values):
        for key, value in values.items():
            object.__setattr__(self.rt.settings.paths, key, value)  # native paths are not POSIX on Windows

    def sql(self, text, *values):
        with closing(sqlite3.connect(self.db / "requests.db")) as con:
            con.execute(text, values)
            con.commit()

    def stream(self, n, path, imdb, length, season=None, episode=None):
        """Add a title to Mycelium's list; its folder on the share stays empty, so a look at the file would fail."""
        tracks = json.dumps({"duration_s": length, "audio": [ENGLISH]}) if length is not None else None
        self.sql(f"INSERT INTO virtual_items VALUES ({', '.join('?' * len(COLUMNS))})", n, TOKEN, path.rpartition("/")[2],
                 "movie" if path.startswith("movies") else "series", f"/data/media/{path}.strm", imdb, season, episode, None,
                 tracks, "1080p", f"{n:040x}")  # fmt: skip
        self.plays(imdb if season is None else f"{imdb}:S{season:02d}E{episode:02d}")
        (self.share / path).parent.mkdir(parents=True, exist_ok=True)

    def plays(self, key, status="playable", ok=0.0):
        """Write down how it went when Mycelium last looked for the stream of a title; ``ok``: seconds from now, or a text."""
        if isinstance(ok, float):
            ok = datetime.fromtimestamp(self.now + ok, UTC).strftime("%Y-%m-%d %H:%M:%S")
        self.sql("INSERT OR REPLACE INTO playability_state (content_key, status, last_ok_at) VALUES (?, ?, ?)", key, status, ok)

    def forget(self, *keys):
        """Delete notes, as Mycelium does 14 days after their last change."""
        for key in keys:
            self.sql("DELETE FROM playability_state WHERE content_key = ?", key)

    def no_path(self, n, imdb, season=None, episode=None):
        """Add a title that is not on the share; Mycelium notes how it played under the same name as one that is."""
        self.sql("INSERT INTO virtual_items (id, imdb_id, season, episode, quality, info_hash) VALUES (?, ?, ?, ?, '720p', ?)",
                 n, imdb, season, episode, f"{n:040x}")  # fmt: skip

    def change(self, n, **values):
        for column, value in values.items():
            self.sql(f"UPDATE virtual_items SET {column} = ? WHERE id = ?", value, n)  # noqa: S608

    def run(self, later=3600):
        """Run the job once, with the next run ``later`` seconds after it; return the error it ended with, or None."""
        ctx = LinkCtx(self.rt)
        self.radarr.writes, self.sonarr.writes, self.radarr.calls, self.sonarr.calls = [], [], [], []
        try:
            copy_tag._job(ctx, {})
        except RuntimeError as exc:
            return str(exc)
        finally:
            self.logs += ctx.lines
            self.acted = ctx.acted
            self.now += later
        return None

    def ready(self):
        """Run twice, so that both titles have the tag."""
        self.run()
        self.run()
        assert self.tagged == ({11}, {21}), self.logs
        return self

    @property
    def tagged(self):
        return self.radarr.tagged(), self.sonarr.tagged()

    @property
    def writes(self):
        return self.radarr.writes + self.sonarr.writes

    @property
    def state(self):
        return json.loads((self.rt.paths.root / copy_tag.STATE).read_text("utf-8"))

    @property
    def doctor(self):
        rt = self.rt
        return copy_tag.check_copy_tag(CheckContext(rt.settings, rt.docker, rt.paths, 8080, None, db=rt.db))

    @property
    def rows(self):
        return [r.detail for r in activity.list_recent(self.rt.db, 50, action=copy_tag.KIND)]


@pytest.fixture
def box(pilot, tmp_path, monkeypatch):
    env = pilot("mycelium", "radarr", "sonarr")
    b = Box(env, tmp_path)
    for app in ("mycelium", "radarr", "sonarr"):
        records.set_desired_state(b.rt.db, app, "running")

    def transport(method, url, headers, body, timeout, *, limit):
        assert limit == copy_tag.ANSWER_MAX
        return {"radarr": b.radarr, "sonarr": b.sonarr}[urlsplit(url).hostname].handle(method, url, headers, body)

    monkeypatch.setattr(hookctx, "_transport", transport)
    monkeypatch.setattr(copy_tag, "_clock", lambda: b.now)
    monkeypatch.setattr(vl, "_db_folder", lambda rt, source="clyde": str(b.db))
    monkeypatch.setattr(layout, "_only_root_writes", lambda st: True)
    monkeypatch.setattr(layout, "read_host_mount_table",
                        lambda: MountTable(tuple(MountRecord(p, "cifs", "x") for p in b.mounted)))  # fmt: skip
    if not POSIX:
        monkeypatch.setattr(layout, "virtual_root_path_problem", lambda path, owned: None)
        monkeypatch.setattr(virtual_probe, "problem", lambda path, lock: None)
        monkeypatch.setattr(virtual_probe, "folders", _folders)
    return b


# ---------------------------------------------------------------- the tag comes


def test_the_tag_comes_at_the_second_good_run_and_touches_no_other_tag(box):
    assert box.run() is None
    assert box.tagged == (set(), set()) and box.writes == [] and box.doctor.status == "ok"
    assert box.run() is None
    assert box.radarr.writes == [("PUT", "movie/editor", {"movieIds": [11], "tags": [OURS], "applyTags": "add"})]
    assert box.sonarr.writes == [("PUT", "series/editor", {"seriesIds": [21], "tags": [OURS], "applyTags": "add"})]
    assert box.radarr.items[11]["tags"] == [OTHER, OURS] and box.radarr.items[12]["tags"] == [OTHER]
    assert box.acted and "+ The Matrix" in box.logs and "+ Lost" in box.logs
    assert "1 films and 1 series have it" in box.doctor.summary
    assert box.run() is None
    assert box.writes == [] and box.tagged == ({11}, {21}) and not box.acted and len(box.rows) == 1


def test_a_series_that_mycelium_does_not_have_costs_no_request(box):
    box.run()
    assert box.sonarr.calls.count(("GET", "episodefile")) == box.sonarr.calls.count(("GET", "episode")) == 1


def test_the_label_is_made_only_when_a_title_gets_it(box):
    del box.radarr.tags[OURS]
    box.run()
    assert box.writes == []
    box.run()
    assert box.radarr.writes[0] == ("POST", "tag", {"label": "virtual-ready"}) and box.tagged == ({11}, {21})


def test_the_two_runs_must_follow_each_other(box):
    box.run()
    box.change(1, quality=None)
    box.run()
    box.change(1, quality="1080p")
    box.run()
    assert box.tagged == (set(), {21})
    box.run()
    assert box.tagged == ({11}, {21})


@pytest.mark.parametrize(("later", "tagged"), [(1799, False), (1800, True), (-60, False)])
def test_two_good_runs_need_half_an_hour_between_them(box, later, tagged):
    for key in (FILM, *EPISODES):
        box.plays(key, ok=-3600.0)
    box.run(later)
    box.run(0)
    assert box.tagged == (({11}, {21}) if tagged else (set(), set()))


def test_runs_in_quick_succession_keep_the_time_of_the_first_good_one(box):
    for _ in range(3):
        box.run(900)
    assert box.tagged == ({11}, {21})


def test_after_a_clock_was_set_back_the_count_starts_again(box):
    box.run(-30 * 86400)
    for key in (FILM, *EPISODES):  # until it is opened again, its last success is in the future
        box.plays(key)
    box.run()
    assert box.tagged == (set(), set())
    box.run()
    assert box.tagged == ({11}, {21})


def test_a_title_that_lost_the_tag_elsewhere_needs_two_runs_again(box):
    box.ready().radarr.items[11]["tags"].remove(OURS)
    box.run()
    assert box.tagged == (set(), {21})
    box.run()
    assert box.tagged == ({11}, {21})


@pytest.mark.parametrize(("local", "length", "good"), [
    ("1:40:00", 6120, True), ("1:40:00", 5880, True), ("1:40:00", 6121, False),  # 2 % of 100 minutes are 2 minutes
    ("4:00:00", 14580, True), ("4:00:00", 14581, False),  # 2 % would be 288 seconds, but 3 minutes is the most
    ("1:40:00.5000000", 6000, True), ("", 6000, False), (None, 6000, False), ("0:00:00", 1, False), ("a:b:c", 6000, False),
])  # fmt: skip
def test_how_far_the_lengths_of_a_film_may_differ(box, local, length, good):
    box.film(11, FILM, local)
    box.change(1, spore_tracks=_tracks(length))
    box.run()
    box.run()
    assert box.radarr.tagged() == ({11} if good else set())


@pytest.mark.parametrize(("local", "length", "good"), [
    ("20:00", 1260, True), ("20:00", 1261, False),  # 60 seconds, as 3 % are only 36
    ("1:00:00", 3708, True), ("1:00:00", 3709, False),  # 3 % are 108 seconds
])  # fmt: skip
def test_how_far_the_lengths_of_an_episode_may_differ(box, local, length, good):
    box.sonarr.files[21][0]["mediaInfo"]["runTime"] = local
    box.change(2, spore_tracks=_tracks(length))
    box.run()
    box.run()
    assert box.sonarr.tagged() == ({21} if good else set())


# ---------------------------------------------------------------- one thing is wrong or unknown


def _drop(rows, n):
    return lambda b: getattr(b.sonarr, rows)[21].pop(n)


def _length(value):
    return lambda b: b.change(1, spore_tracks=value)


FILM_FAULTS = {
    "never-measured": _length(None),
    "length-missing": _length('{"audio": []}'),
    "length-zero": _length(_tracks(0)),
    "length-true": _length(_tracks(True)),
    "length-text": _length(_tracks("6000")),
    "length-not-a-number": _length(_tracks(float("nan"))),
    "length-damaged": _length('{"duration_s": 60'),
    "wrong-length": _length(_tracks(5000)),
    "swapped-while-playing": lambda b: b.change(1, quality=None),
    "no-release": lambda b: b.change(1, info_hash=None),
    "folder-gone": lambda b: (b.share / FILM_DIR).rmdir(),
    "other-id-in-mycelium": lambda b: b.change(1, imdb_id="tt7654321"),
    "no-id-in-mycelium": lambda b: b.change(1, imdb_id=None),
    "other-id-in-radarr": lambda b: b.radarr.items[11].update(imdbId="tt7654321"),
    "no-id-in-radarr": lambda b: b.radarr.items[11].pop("imdbId"),
    "two-ids-for-one-folder": lambda b: b.stream(9, f"{FILM_DIR}/The Matrix (1999) 2", "tt7654321", 6000),
    "id-twice-in-radarr": lambda b: b.film(13, FILM, "1:40:00", "The Matrix again"),
    "dropped-by-mycelium": lambda b: b.sql("DELETE FROM virtual_items WHERE id = 1"),
    "listed-twice-in-mycelium": lambda b: b.stream(9, "movies/The Matrix/The Matrix", FILM, 6000.4),
    "listed-again-without-a-path": lambda b: b.no_path(9, FILM),
    "did-not-play": lambda b: b.plays(FILM, "degraded"),
    "not-known-to-play": lambda b: b.plays(FILM, "unknown"),
    "played-at-no-known-time": lambda b: b.plays(FILM, ok=None),
    "played-at-a-damaged-time": lambda b: b.plays(FILM, ok="2027-01-15"),
    "no-local-file": lambda b: b.radarr.items[11].update(hasFile=False, movieFile=None),
    "local-length-unknown": lambda b: b.radarr.items[11]["movieFile"].pop("mediaInfo"),
}


def _audio(*marks):
    return lambda b: b.change(1, spore_tracks=_tracks(6000.4, *({"tags": {"language": m}} if m else {"index": 1} for m in marks)))


FILM_FAULTS |= {
    "quality-720p": lambda b: b.change(1, quality="720p"),
    "quality-480p": lambda b: b.change(1, quality="480p"),
    "quality-unknown": lambda b: b.change(1, quality="unknown"),
    "quality-empty": lambda b: b.change(1, quality=""),
    "other-language": _audio("rus"),
    "language-not-marked": _audio(None),
    "language-undetermined": _audio("rus", "und"),
    "language-not-a-text": _audio(7),
    "only-a-commentary": lambda b: b.change(1, spore_tracks=_tracks(6000.4, {"tags": {"language": "rus"}},
                                                                    {**ENGLISH, "disposition": {"comment": 1}})),
    "only-a-commentary-by-its-title": lambda b: b.change(1, spore_tracks=_tracks(
        6000.4, {"tags": {"language": "eng", "title": "Director's Commentary"}})),
    "only-a-description-for-the-blind": lambda b: b.change(1, spore_tracks=_tracks(
        6000.4, {**ENGLISH, "disposition": {"visual_impaired": 1}})),
    "nested-too-deep": _length("[" * 200_000),
    "no-soundtrack-noted": _length('{"duration_s": 6000.4}'),
    "soundtracks-empty": _length('{"duration_s": 6000.4, "audio": []}'),
    "soundtracks-damaged": _length('{"duration_s": 6000.4, "audio": ["eng"]}'),
}


@pytest.mark.parametrize("fault", FILM_FAULTS)
def test_a_film_with_anything_wrong_or_unknown_never_gets_the_tag(box, fault):
    FILM_FAULTS[fault](box)
    for _ in range(3):
        box.run()
    assert box.tagged == (set(), {21})  # and the series is not held back by it


@pytest.mark.parametrize("fault", [*FILM_FAULTS, "release-replaced"])
def test_a_film_loses_the_tag_in_the_first_run_in_which_something_is_wrong(box, fault):
    box.ready()
    {**FILM_FAULTS, "release-replaced": lambda b: b.change(1, info_hash="f" * 40)}[fault](box)
    assert box.run() is None
    assert box.radarr.writes == [("PUT", "movie/editor", {"movieIds": [11], "tags": [OURS], "applyTags": "remove"})]
    assert box.tagged == (set(), {21}) and box.radarr.items[11]["tags"] == [OTHER]
    assert "- The Matrix" in box.logs and box.rows[0]["removed"] == 1


@pytest.mark.parametrize("first", ["length", "success"])
def test_a_replaced_release_counts_again_only_with_a_new_length_and_a_new_success(box, first):
    """Mycelium keeps the length and the note of the release it replaced, so both prove nothing for the new one."""
    box.ready().change(1, info_hash="f" * 40)
    news = {"length": lambda: box.change(1, spore_tracks=_tracks(6010)), "success": lambda: box.plays(FILM)}
    for new in (lambda: None, news.pop(first)):
        new()
        for _ in range(3):
            box.run()
            assert box.radarr.tagged() == set()
    news.popitem()[1]()
    box.run()
    box.run()
    assert box.radarr.tagged() == {11}


def test_a_copy_that_plays_again_needs_two_runs(box):
    box.ready().plays(FILM, "degraded")
    box.run()
    box.plays(FILM)
    box.run()
    assert box.tagged == (set(), {21})
    box.run()
    assert box.tagged == ({11}, {21})


@pytest.mark.parametrize("change", [{"info_hash": "e" * 40}, {"spore_tracks": _tracks(2400.001)}])
def test_episodes_of_one_pack_or_of_one_length_are_not_the_same_file(box, change):
    box.change(3, **{"info_hash": f"{2:040x}", "spore_tracks": _tracks(2400), **change})
    box.ready()


def test_a_length_first_seen_after_a_swap_never_counts(box):
    box.change(1, quality=None)
    box.run()
    box.change(1, quality="1080p")  # the same old length, with whatever release came in its place
    for _ in range(3):
        box.run()
    assert box.tagged == (set(), {21})


SHOW_FAULTS = {
    "bad-episode-in-another-season": lambda b: b.change(3, spore_tracks=_tracks(1200)),
    "episode-never-opened": lambda b: b.change(3, spore_tracks=None),
    "episode-not-in-mycelium": lambda b: b.sql("DELETE FROM virtual_items WHERE id = 3"),
    "season-folder-gone": lambda b: (b.share / SHOW_DIR / "Season 02").rmdir(),
    "other-number-in-mycelium": lambda b: b.change(3, episode=2),
    "two-numbers-in-mycelium": lambda b: b.change(3, strm_path=f"/data/media/{SHOW_DIR}/Season 02/Lost S02E05.strm"),
    "episode-did-not-play": lambda b: b.plays(f"{SHOW}:S02E01", "degraded"),
    "two-episodes-play-one-file": lambda b: b.change(3, info_hash=f"{2:040x}", spore_tracks=_tracks(2400)),
    "episode-listed-again-without-a-path": lambda b: b.no_path(9, SHOW, 2, 1),
    "episode-with-another-id": lambda b: b.change(3, imdb_id="tt7654321"),
    "a-local-special": lambda b: (b.sonarr.files[21].append({"id": 103, "mediaInfo": {"runTime": "40:00"}}),
                                  b.sonarr.episodes[21].append(b.episode(0, 1, 103)),
                                  b.stream(4, f"{SHOW_DIR}/Season 00/Lost S00E01", SHOW, 2400, 0, 1)),
    "a-file-with-two-episodes": lambda b: (b.sonarr.episodes[21].append(b.episode(1, 3, 101)),
                                           b.stream(4, f"{SHOW_DIR}/Season 01/Lost S01E03", SHOW, 2400, 1, 3)),
    "a-file-of-no-episode": lambda b: b.sonarr.files[21].append({"id": 103, "mediaInfo": {"runTime": "40:00"}}),
    "a-file-that-is-not-listed": _drop("files", 0),
    "no-local-file": lambda b: (b.sonarr.files[21].clear(), b.sonarr.episodes[21].clear()),
    "other-id-in-sonarr": lambda b: b.sonarr.items[21].update(imdbId="tt7654321"),
}  # fmt: skip


@pytest.mark.parametrize("fault", SHOW_FAULTS)
def test_one_episode_that_is_bad_or_unknown_holds_the_whole_series_back(box, fault):
    SHOW_FAULTS[fault](box)
    for _ in range(3):
        box.run()
    assert box.tagged == ({11}, set())


@pytest.mark.parametrize("fault", SHOW_FAULTS)
def test_one_episode_that_is_bad_or_unknown_takes_the_tag_of_the_series(box, fault):
    box.ready()
    SHOW_FAULTS[fault](box)
    box.run()
    assert box.sonarr.writes == [("PUT", "series/editor", {"seriesIds": [21], "tags": [OURS], "applyTags": "remove"})]
    assert box.tagged == ({11}, set())


# ---------------------------------------------------------------- Mycelium deletes its notes after 14 days

DAY, EPISODES = 86400, (f"{SHOW}:S01E02", f"{SHOW}:S02E01")


def test_a_title_without_a_note_never_gets_the_tag(box):
    box.forget(FILM, EPISODES[1])
    box.plays(SHOW)  # a note about the series says nothing about its episode
    for _ in range(3):
        box.run()
    assert box.tagged == (set(), set())


def test_a_title_nobody_opens_keeps_the_tag_after_its_note_is_gone_until_day_45(box):
    start = box.now
    box.ready()
    for day in range(1, 48):
        box.now = start + day * DAY
        if day == 14:
            box.forget(FILM, *EPISODES)
        box.run()
        assert box.tagged == (({11}, {21}) if day <= 45 else (set(), set())), day
    assert not box.state["proofs"]


@pytest.mark.parametrize(("since", "kept"), [(7 * DAY, True), (7 * DAY + 1, False)])
def test_without_a_note_the_last_look_must_be_at_most_seven_days_ago(box, since, kept):
    box.ready().forget(FILM)
    box.now = box.state["proofs"][FILM][3] + since
    for _ in range(3):  # what was too long ago once does not come back
        box.run()
        assert box.tagged == ({11} if kept else set(), {21})


@pytest.mark.parametrize(("since", "kept"), [(45 * DAY, True), (45 * DAY + 1, False)])
def test_without_a_note_the_last_success_must_be_at_most_45_days_ago(box, since, kept):
    box.plays(FILM, ok=-40.0 * DAY)
    success = box.now - 40 * DAY
    box.ready().forget(FILM)
    box.now = success + since
    box.run()
    assert box.tagged == ({11} if kept else set(), {21})


def test_each_look_renews_only_the_time_of_the_look(box):
    box.ready().forget(FILM)
    success = box.state["proofs"][FILM][2]
    for _ in range(3):
        box.now += 6 * DAY
        now = box.now
        box.run()
        assert box.radarr.tagged() == {11} and box.state["proofs"][FILM][2:] == [success, now]


@pytest.mark.parametrize("fault", ["stopped", "mount-away", "mount-dead", "list-unreadable", "playability-missing"])
def test_a_look_that_fails_renews_nothing(box, fault, monkeypatch):
    box.ready().forget(FILM)
    before = box.state["proofs"]
    with monkeypatch.context() as m:
        MYCELIUM_FAULTS[fault][0](box, m)
        for _ in range(3):
            box.run()
    assert before and box.state["proofs"] == before


@pytest.mark.parametrize(("days", "back"), [(6, True), (8, False)])
def test_after_mycelium_was_stopped_the_memory_counts_only_when_it_is_young_enough(box, days, back):
    box.ready().forget(FILM)
    records.set_desired_state(box.rt.db, "mycelium", "stopped")
    for _ in range(days):
        box.run(DAY)
    records.set_desired_state(box.rt.db, "mycelium", "running")
    box.run()
    assert box.tagged == (set(), set())
    box.run()
    assert box.tagged == ({11} if back else set(), {21})


@pytest.mark.parametrize("status", ["degraded", "unknown", "", "Playable"])
def test_a_note_that_is_there_replaces_the_memory(box, status):
    box.ready().plays(FILM, status)
    box.run()
    assert box.tagged == (set(), {21})
    box.forget(FILM)
    for _ in range(3):
        box.run()
    assert box.tagged == (set(), {21}) and box.state["proofs"][FILM][1] == status


@pytest.mark.parametrize("note", [True, False])
def test_the_memory_is_about_one_release_only(box, note):
    """The new release has its own length, so only the memory of the old one could speak for it."""
    box.ready()
    if not note:
        box.forget(FILM)
    box.change(1, info_hash="f" * 40, spore_tracks=_tracks(6010))
    for _ in range(3):
        box.run()
        assert box.tagged == (set(), {21})
    box.forget(FILM)  # with the note still there it was the one of the old release
    for _ in range(3):
        box.run()
        assert box.tagged == (set(), {21})


@pytest.mark.parametrize("note", [True, False])
def test_a_success_in_the_future_proves_nothing(box, note):
    box.ready().plays(FILM, ok=2.0 * DAY)
    for _ in range(3):
        box.run()
        assert box.tagged == (set(), {21})
        if not note:
            box.forget(FILM)


@pytest.mark.parametrize(("since", "kept"), [(45 * DAY, True), (45 * DAY + 1, False)])
def test_a_success_of_more_than_45_days_ago_proves_nothing_even_while_its_note_is_there(box, since, kept):
    """Mycelium deletes notes long before that, but its database can come from a backup."""
    box.plays(FILM, ok=float(2 * 3600 - since))
    box.ready().run()
    assert box.tagged == ({11} if kept else set(), {21})


def test_a_title_that_is_opened_while_the_job_runs_keeps_the_tag(box, monkeypatch):
    box.ready()
    real = vl.mycelium_list

    def slow(*a):
        box.now += 20
        box.plays(FILM)
        box.now += 1
        return real(*a)

    monkeypatch.setattr(vl, "mycelium_list", slow)
    box.run()
    assert box.tagged == ({11}, {21})


@pytest.mark.parametrize("between", ["nothing", "note-deleted", "note-deleted-for-weeks", "title-away"])
@pytest.mark.parametrize("status", ["degraded", "unknown"])
def test_after_a_failure_a_success_from_a_restored_database_does_not_count(box, status, between):
    """The failure has no time of a success when its note was made anew, so the time of the look is what counts."""
    success = datetime.fromtimestamp(box.now, UTC).strftime("%Y-%m-%d %H:%M:%S")
    box.ready().plays(FILM, status, ok=None)
    box.run()
    if between != "nothing":
        box.forget(FILM)
        box.run(20 * DAY if between == "note-deleted-for-weeks" else 3600)
    if between == "title-away":
        box.change(1, strm_path=None)
        box.run()
        box.change(1, strm_path=f"/data/media/{FILM_DIR}/The Matrix (1999).strm")
    box.plays(FILM, ok=success)
    for _ in range(3):
        box.run()
        assert box.radarr.tagged() == set()
    box.plays(FILM)
    box.run()
    box.run()
    assert box.radarr.tagged() == {11}


def test_a_failure_seen_while_the_clock_was_ahead_does_not_hold_a_title_back_for_ever(box):
    box.ready().plays(FILM, "degraded")
    box.now += 400 * DAY
    box.run(-400 * DAY)
    for tagged in (set(), {11}):  # when the failure was is known only from the first look after that
        box.plays(FILM)
        box.run()
        box.run()
        assert box.radarr.tagged() == tagged


def test_a_failure_is_forgotten_when_every_older_success_is_too_old(box):
    box.ready().plays(FILM, "degraded")
    box.run(45 * DAY)
    box.forget(FILM)
    box.run(1)
    assert box.state["proofs"][FILM][1] == "degraded"
    box.run()
    assert FILM not in box.state["proofs"]


# ---------------------------------------------------------------- a list that is empty or shorter for a while


@pytest.mark.parametrize("gone", [(1,), (1, 2, 3)])
@pytest.mark.parametrize(("days", "remembered"), [(0, True), (59, True), (61, False)])
def test_the_length_of_a_title_that_left_the_list_is_remembered_for_60_days(box, gone, days, remembered):
    """It comes back with another release and the old length, which must not pass for the length of that release."""
    box.ready()
    with closing(sqlite3.connect(box.db / "requests.db")) as con:
        rows = {row[0]: row for row in con.execute("SELECT * FROM virtual_items")}
    for n in gone:
        box.sql("DELETE FROM virtual_items WHERE id = ?", n)
    box.run()
    box.now += days * DAY
    box.run()
    assert ("1" in box.state["seen"]) is remembered
    for n in gone:
        box.sql(f"INSERT INTO virtual_items VALUES ({', '.join('?' * len(COLUMNS))})", *rows[n])
    box.change(1, info_hash="f" * 40)
    box.plays(FILM)
    for _ in range(3):
        box.run()
    assert box.radarr.tagged() == (set() if remembered else {11})


def test_a_long_break_does_not_forget_the_length_of_a_title_that_is_still_listed(box):
    box.ready().change(1, info_hash="f" * 40)
    box.now += 100 * DAY
    box.plays(FILM)
    for _ in range(3):
        box.run()
    assert box.radarr.tagged() == set()


@pytest.mark.parametrize("missing", ["spore_tracks", "strm_path"])
@pytest.mark.parametrize("days", [0, 59, 200])
def test_a_length_that_is_missing_while_its_title_stays_listed_is_remembered(box, missing, days):
    before = {"spore_tracks": _tracks(6000.4), "strm_path": FILM_PATH}
    box.ready().change(1, **{missing: None})
    for _ in range(3):
        box.run(days / 2 * DAY + 60)
    box.change(1, **{missing: before[missing]}, info_hash="f" * 40)
    box.plays(FILM)
    for _ in range(3):
        box.run()
    assert box.radarr.tagged() == set()


def test_the_60_days_of_a_length_begin_when_its_title_leaves_the_list(box):
    box.ready().change(1, spore_tracks=None)
    box.run(100 * DAY)
    box.run()
    with closing(sqlite3.connect(box.db / "requests.db")) as con:
        row = con.execute("SELECT * FROM virtual_items WHERE id = 1").fetchone()
    box.sql("DELETE FROM virtual_items WHERE id = 1")
    box.run()
    box.sql(f"INSERT INTO virtual_items VALUES ({', '.join('?' * len(COLUMNS))})", *row)
    box.change(1, spore_tracks=_tracks(6000.4), info_hash="f" * 40)
    box.plays(FILM)
    for _ in range(3):
        box.run()
        assert box.radarr.tagged() == set()


def test_a_record_whose_lengths_have_no_time_still_counts(box):
    state = box.ready().state
    state["seen"] = {key: old[:2] for key, old in state["seen"].items()}
    copy_tag._save(box.rt, state)
    box.change(1, info_hash="f" * 40)
    box.plays(FILM)
    for _ in range(3):
        box.run()
        assert box.tagged == (set(), {21})
    assert all(len(old) == 3 for old in box.state["seen"].values())


def test_a_clock_that_was_set_back_ends_the_memory(box):
    box.ready().forget(FILM)
    later, box.now = box.now, box.state["proofs"][FILM][3] - 1
    box.run()
    assert box.tagged[0] == set() and box.state["proofs"][FILM][1] == "unknown"
    box.now = later
    for _ in range(3):
        box.run()
    assert box.tagged == (set(), {21})


FILM_PATH = f"/data/media/{FILM_DIR}/The Matrix (1999).strm"
NOT_CLEAR = {  # a film that is not in Mycelium's list, or there twice: how that begins, and how it ends
    "away": (lambda b: b.change(1, strm_path=None), lambda b: b.change(1, strm_path=FILM_PATH)),
    "twice": (lambda b: b.no_path(9, FILM), lambda b: b.sql("DELETE FROM virtual_items WHERE id = 9")),
}


@pytest.mark.parametrize("note", [True, False])
@pytest.mark.parametrize("swapped", [True, False])
@pytest.mark.parametrize("fault", NOT_CLEAR)
def test_a_title_that_is_not_clear_for_a_run_keeps_the_release_of_its_success(box, fault, swapped, note):
    """The success goes on for the release that played; the one that came in the meantime has its own length."""
    box.ready()
    if not note:
        box.forget(FILM)
    NOT_CLEAR[fault][0](box)
    box.run()
    assert box.tagged == (set(), {21})
    if swapped:
        box.change(1, info_hash="f" * 40, spore_tracks=_tracks(6010))
    NOT_CLEAR[fault][1](box)
    for _ in range(3):
        box.run()
    assert box.tagged == (set() if swapped else {11}, {21})
    box.plays(FILM)
    box.run()
    box.run()
    assert box.tagged == ({11}, {21})


@pytest.mark.parametrize("fault", NOT_CLEAR)
def test_a_success_while_a_title_is_not_clear_belongs_to_no_release(box, fault):
    box.ready()
    NOT_CLEAR[fault][0](box)
    box.plays(FILM)
    box.run()
    NOT_CLEAR[fault][1](box)
    for _ in range(3):
        box.run()
        assert box.tagged == (set(), {21})
    box.plays(FILM)
    box.run()
    box.run()
    assert box.tagged == ({11}, {21})


@pytest.mark.parametrize("fault", NOT_CLEAR)
def test_a_failure_seen_while_a_title_is_not_clear_is_remembered(box, fault):
    success = datetime.fromtimestamp(box.now, UTC).strftime("%Y-%m-%d %H:%M:%S")
    box.ready()
    NOT_CLEAR[fault][0](box)
    box.plays(FILM, "degraded", ok=None)
    box.run()
    NOT_CLEAR[fault][1](box)
    box.plays(FILM, ok=success)  # with a backup of Mycelium's database
    for _ in range(3):
        box.run()
        assert box.tagged == (set(), {21})


def test_a_title_that_stays_away_is_forgotten_45_days_after_its_last_success(box):
    start = box.now
    box.ready().forget(FILM)
    box.change(1, strm_path=None)
    for day in range(6, 49, 6):
        box.now = start + day * DAY
        box.run()
        assert (FILM in box.state["proofs"]) is (day <= 45), day


def test_a_memory_that_is_too_old_does_not_pass_a_restored_success_to_another_release(box):
    success = datetime.fromtimestamp(box.now, UTC).strftime("%Y-%m-%d %H:%M:%S")
    box.ready().forget(FILM)
    box.now += 8 * DAY
    box.run()
    box.change(1, info_hash="f" * 40, spore_tracks=_tracks(6010))
    box.plays(FILM, ok=success)
    for _ in range(3):
        box.run()
        assert box.tagged == (set(), {21})
    box.plays(FILM)
    box.run()
    box.run()
    assert box.tagged == ({11}, {21})


def test_after_a_failure_a_success_must_be_later_than_the_last_one_too(box):
    """A title that is opened, and then fails, while the job runs: its success is later than the time of that look."""
    box.ready().plays(FILM, "degraded", ok=20.0)
    success = datetime.fromtimestamp(box.now + 20, UTC).strftime("%Y-%m-%d %H:%M:%S")
    box.run()
    box.plays(FILM, ok=success)
    for _ in range(3):
        box.run()
        assert box.tagged == (set(), {21})
    box.plays(FILM)
    box.run()
    box.run()
    assert box.tagged == ({11}, {21})


def test_after_a_failure_a_success_that_no_look_saw_does_not_count(box):
    """It was between two looks, and the failure was noted anew without its time, so only the time of the look tells."""
    box.ready().plays(FILM, "degraded", ok=None)
    success = datetime.fromtimestamp(box.now - 1800, UTC).strftime("%Y-%m-%d %H:%M:%S")
    box.run()
    box.plays(FILM, ok=success)
    for _ in range(3):
        box.run()
        assert box.tagged == (set(), {21})


@pytest.mark.parametrize("told", [True, False])
def test_after_a_failure_a_success_in_the_future_never_counts(box, told):
    """Both are from a time when the clock was ahead; when that time really comes, they still prove nothing."""
    future = datetime.fromtimestamp(box.now + 3 * DAY, UTC).strftime("%Y-%m-%d %H:%M:%S")
    box.plays(FILM, ok=future)
    box.run()
    box.plays(FILM, "degraded", ok=future if told else None)
    box.run()
    box.plays(FILM, ok=future)
    for _ in range(6):
        box.run(DAY)
        assert box.tagged == (set(), {21})
    box.plays(FILM)
    box.run()
    box.run()
    assert box.tagged == ({11}, {21})


def test_a_success_in_the_future_does_not_hold_back_a_real_one_of_another_release(box):
    box.ready().plays(FILM, ok=300.0 * DAY)
    box.run()
    box.change(1, info_hash="f" * 40, spore_tracks=_tracks(6010))
    box.plays(FILM)
    box.run()
    box.run()
    assert box.tagged == ({11}, {21})


def test_a_restored_older_success_stays_with_the_release_of_the_last_one(box):
    box.ready().change(1, info_hash="f" * 40, spore_tracks=_tracks(6010))
    box.plays(FILM, ok=-3.0 * DAY)
    for _ in range(3):
        box.run()
        assert box.tagged == (set(), {21})


def test_an_older_backup_and_then_the_newer_one_do_not_pass_a_success_to_another_release(box):
    success = datetime.fromtimestamp(box.now, UTC).strftime("%Y-%m-%d %H:%M:%S")
    box.ready().plays(FILM, ok=success)
    box.run()
    box.plays(FILM, ok=-3.0 * DAY)
    box.run()
    box.change(1, info_hash="f" * 40, spore_tracks=_tracks(6010))
    box.plays(FILM, ok=success)
    for _ in range(3):
        box.run()
        assert box.tagged == (set(), {21})
    box.plays(FILM)
    box.run()
    box.run()
    assert box.tagged == ({11}, {21})


@pytest.mark.parametrize("note", [True, False])
def test_a_record_from_before_the_memory_loads_and_proves_nothing(box, note):
    state = box.ready().state
    del state["proofs"]
    copy_tag._save(box.rt, state)
    if not note:
        box.forget(FILM)
    assert box.run() is None
    assert box.tagged == ({11} if note else set(), {21}) and box.doctor.status == "ok"


@pytest.mark.parametrize("entry", [None, "playable", [], ["a", "playable", 1], {"0": 1}, (0, "x"), (1, None), (2, None), (2, "1"),
                                   (2, True), (3, None), (3, "1")])  # fmt: skip
def test_a_damaged_memory_of_a_title_proves_nothing(box, entry):
    state = box.ready().state
    if isinstance(entry, tuple):
        state["proofs"][FILM][entry[0]] = entry[1]
    else:
        state["proofs"][FILM] = entry
    copy_tag._save(box.rt, state)
    box.forget(FILM)
    assert box.run() is None
    assert box.tagged == (set(), {21})


# ---------------------------------------------------------------- nothing is known about the streamed side


def _unreadable(b):
    (b.db / "requests.db").write_bytes(b"not a database, but long enough to be looked at " * 40)


def _bad_probe(b):
    raise RuntimeError(f"something with {TOKEN} in it")


MYCELIUM_FAULTS = {
    "stopped": (lambda b, m: records.set_desired_state(b.rt.db, "mycelium", "stopped"), "is stopped"),
    "removed": (lambda b, m: records.mark_removed(b.rt.db, "mycelium"), "not installed"),
    "mount-away": (lambda b, m: b.mounted.clear(), "the streaming mount is away"),
    "mount-dead": (lambda b, m: m.setattr(virtual_probe, "problem", lambda path, lock: "it did not answer"), "did not answer"),
    "mount-empty": (lambda b, m: m.setattr(virtual_probe, "folders", lambda *a: (0, set())), "is empty"),
    "list-unreadable": (lambda b, m: _unreadable(b), "list can't be read"),
    "list-missing": (lambda b, m: (b.db / "requests.db").unlink(), "list can't be read"),
    "column-missing": (lambda b, m: b.sql("ALTER TABLE virtual_items DROP COLUMN quality"), "has no column quality"),
    "playability-missing": (lambda b, m: b.sql("DROP TABLE playability_state"), "is not known to StackHull"),
    "playability-changed": (lambda b, m: b.sql("ALTER TABLE playability_state RENAME COLUMN status TO state"),
                            "has no column status"),
    "playability-without-time": (lambda b, m: b.sql("ALTER TABLE playability_state DROP COLUMN last_ok_at"),
                                 "has no column last_ok_at"),
    "a-surprise": (lambda b, m: m.setattr(copy_tag, "_measured", _bad_probe), "is not known (RuntimeError)"),
}


@pytest.mark.parametrize("fault", MYCELIUM_FAULTS)
def test_without_a_sure_answer_of_mycelium_every_tag_goes_at_once(box, fault, monkeypatch):
    box.ready()
    action, text = MYCELIUM_FAULTS[fault]
    action(box, monkeypatch)
    box.run()
    assert box.tagged == (set(), set())
    assert [w[2]["applyTags"] for w in box.writes] == ["remove", "remove"]
    assert box.doctor.status == "warn" and text in box.doctor.summary and "no title keeps the tag" in box.doctor.summary
    box.run()
    assert box.writes == [] and len(box.rows) == 2  # the same reason is told once


def test_after_a_short_absence_the_tag_needs_two_good_runs_again(box):
    box.ready()
    records.set_desired_state(box.rt.db, "mycelium", "stopped")
    box.run()
    records.set_desired_state(box.rt.db, "mycelium", "running")
    box.run()
    assert box.tagged == (set(), set())
    box.run()
    assert box.tagged == ({11}, {21}) and box.doctor.status == "ok"


# ---------------------------------------------------------------- Radarr or Sonarr gives no complete answer

ARR_FAULTS = {
    "unreachable": ("radarr", {("GET", "tag"): ConnectionRefusedError("connection refused")}),
    "error": ("radarr", {("GET", "movie"): (503, {"message": "starting"})}),
    "cut-off": ("radarr", {("GET", "movie"): (200, b'[{"id": 11, "imdbId": "tt01')}),
    "not-a-list": ("radarr", {("GET", "movie"): (200, {"records": []})}),
    "title-without-tags": ("radarr", {("GET", "movie"): (200, [{"id": 11, "title": "The Matrix", "imdbId": FILM}])}),
    "tags-damaged": ("radarr", {("GET", "tag"): (200, [{"label": "virtual-ready"}])}),
    "series-list": ("sonarr", {("GET", "series"): TimeoutError("timed out")}),
    "docker-away": ("radarr", {("GET", "tag"): DockerUnavailable("no daemon")}),
    "docker-error": ("radarr", {("GET", "movie"): DockerError(500, "a private detail")}),
}


@pytest.mark.parametrize("fault", ARR_FAULTS)
def test_without_a_complete_answer_nothing_is_written_there_and_the_doctor_warns(box, fault):
    app, answers = ARR_FAULTS[fault]
    box.ready()
    bad, other = getattr(box, app), box.sonarr if app == "radarr" else box.radarr
    box.change(1, quality=None)
    box.change(2, quality=None)  # both titles must lose the tag
    bad.answers = answers
    box.run()
    assert bad.writes == [] and len(bad.tagged()) == 1  # left as it is
    assert other.tagged() == set()  # the other app is not held up
    assert box.doctor.status == "warn"
    assert f"the tags in {app.capitalize()} may be out of date" in box.doctor.summary
    assert "a private detail" not in json.dumps([box.state, *box.logs, *box.rows])
    bad.answers = {}
    box.run()
    assert box.tagged == (set(), set()) and box.doctor.status == "ok"


SERIES_FAULTS = {
    "episode-files": {("GET", "episodefile"): (500, [])},
    "episodes": {("GET", "episode"): TimeoutError("timed out")},
    "docker": {("GET", "episodefile"): DockerUnavailable("no daemon")},
}


@pytest.mark.parametrize("fault", SERIES_FAULTS)
def test_a_series_that_sonarr_says_nothing_about_loses_the_tag_and_the_doctor_warns(box, fault):
    box.ready()
    box.sonarr.items[22]["tags"].append(OURS)  # not streamed, so no question about it is needed
    box.sonarr.answers = SERIES_FAULTS[fault]
    box.run()
    assert [w[2] for w in box.sonarr.writes] == [{"seriesIds": [n], "tags": [OURS], "applyTags": "remove"} for n in (22, 21)]
    first = box.sonarr.calls.index(("PUT", "series/editor"))
    assert first < box.sonarr.calls.index(("GET", "episodefile"))  # what is sure goes before the first question
    assert box.tagged == ({11}, set()) and box.doctor.status == "warn"
    assert "1 series in Sonarr could not be checked, so they get no tag" in box.doctor.summary
    box.sonarr.answers = {}
    box.run()
    assert box.tagged == ({11}, set()) and box.doctor.status == "ok"
    box.run()
    assert box.tagged == ({11}, {21})


def test_when_the_time_runs_out_the_series_not_reached_lose_the_tag(box, monkeypatch):
    box.ready()
    asked, real = [], copy_tag._whole_series

    def slow(http, show, copies, wanted):
        asked.append(show["id"])
        http._c.arm(-1)
        return real(http, show, copies, wanted)

    monkeypatch.setattr(copy_tag, "_whole_series", slow)
    box.run()
    assert asked == [21] and box.tagged == ({11}, set())  # the change itself still had its time
    assert "it took too long" in box.doctor.summary and box.doctor.status == "warn"


def test_a_stopped_app_is_not_asked_and_the_doctor_warns(box):
    box.ready()
    records.set_desired_state(box.rt.db, "radarr", "stopped")
    box.run()
    assert box.radarr.calls == [] and "Radarr may be out of date: it is stopped" in box.doctor.summary
    records.set_desired_state(box.rt.db, "radarr", "running")
    box.run()
    assert box.writes == [] and box.tagged == ({11}, {21})  # nothing had changed


def test_a_run_without_an_answer_does_not_count_as_a_good_one(box):
    box.run()
    box.radarr.answers = {("GET", "movie"): (503, [])}
    box.run()
    box.radarr.answers = {}
    box.run()
    assert box.tagged == (set(), {21})
    box.run()
    assert box.tagged == ({11}, {21})


def test_a_removal_that_was_refused_is_tried_again(box):
    box.ready().change(1, quality=None)
    box.radarr.answers = {("PUT", "movie/editor"): (500, {})}
    box.run()
    assert box.radarr.tagged() == {11} and "HTTP 500" in box.doctor.summary
    box.radarr.answers = {}
    box.run()
    assert box.radarr.tagged() == set() and box.doctor.status == "ok"


def _crowd(box):
    """Add five films that somebody gave the tag, and make a change hold two titles at most."""
    for n in range(31, 36):
        box.film(n, f"tt00000{n}", "1:30:00", f"Film {n}")
        box.radarr.items[n]["tags"].append(OURS)


def test_many_titles_go_in_parts_and_removals_come_first(box, monkeypatch):
    monkeypatch.setattr(copy_tag, "CHUNK", 2)
    box.run()
    _crowd(box)
    box.run()
    assert [(w[2]["applyTags"], w[2]["movieIds"]) for w in box.radarr.writes] == [
        ("remove", [31, 32]), ("remove", [33, 34]), ("remove", [35]), ("add", [11])]  # fmt: skip
    assert box.rows[0]["removed"] == 5 and box.radarr.tagged() == {11}


def test_a_part_that_fails_stops_no_other_removal_but_every_new_tag(box, monkeypatch):
    monkeypatch.setattr(copy_tag, "CHUNK", 2)
    box.run()
    _crowd(box)
    real = box.radarr.answer

    def answer(method, path, query, data):
        if method == "PUT" and 31 in data["movieIds"]:
            raise TimeoutError("timed out")
        return real(method, path, query, data)

    box.radarr.answer = answer
    box.run()
    assert box.radarr.tagged() == {31, 32} and box.rows[0]["removed"] == 3
    assert box.doctor.status == "warn" and "Radarr may be out of date" in box.doctor.summary
    box.radarr.answer = real
    box.run()
    assert box.radarr.tagged() == {11} and box.doctor.status == "ok"


def test_an_app_that_is_not_installed_is_left_out(box):
    records.mark_removed(box.rt.db, "sonarr")
    box.run()
    box.run()
    assert box.tagged == ({11}, set()) and box.sonarr.calls == [] and box.doctor.status == "ok"


# ---------------------------------------------------------------- the label is StackHull's, and its own record


def test_a_tag_that_somebody_set_by_hand_goes(box):
    box.radarr.items[12]["tags"].append(OURS)
    box.run()
    assert box.radarr.writes == [("PUT", "movie/editor", {"movieIds": [12], "tags": [OURS], "applyTags": "remove"})]
    assert box.radarr.items[12]["tags"] == [OTHER]


@pytest.mark.parametrize("text", ["{", "[]", '{"seen": []}', '{"proofs": []}', '{"runs": {"radarr": 2}}', '{"runs": {"radarr": {"tt1": "0"}}}'])
def test_a_damaged_record_is_started_again_and_no_title_keeps_the_tag(box, text):
    box.ready()
    (box.rt.paths.root / copy_tag.STATE).write_text(text, encoding="utf-8")
    assert box.doctor.status == "warn" and "damaged" in box.doctor.summary
    assert "was damaged" in box.run()
    assert box.tagged == (set(), set())
    assert box.run() is None
    assert box.tagged == ({11}, {21}) and box.doctor.status == "ok"


def test_a_record_that_cannot_be_read_costs_every_tag_and_is_not_overwritten(box, monkeypatch):
    box.ready()
    before = box.state

    def refuse(paths):
        raise PermissionError(13, "Permission denied")

    with monkeypatch.context() as m:
        m.setattr(copy_tag, "_load", refuse)
        assert "cannot be read" in box.run()
        assert box.tagged == (set(), set()) and box.doctor.status == "warn"
    assert box.state == before


def test_switched_off_a_record_that_cannot_be_read_keeps_the_duty_to_remove_the_tags(box, monkeypatch):
    box.ready().setting(virtual_ready_tag=False)
    box.rt.runner = Runner()
    before = box.state

    def refuse(paths):
        raise PermissionError(13, "Permission denied")

    box.radarr.answers = {("PUT", "movie/editor"): (500, {})}
    with monkeypatch.context() as m:
        m.setattr(copy_tag, "_load", refuse)
        assert "cannot be read" in box.run()
        assert copy_tag._tick(box.rt) == 7
    assert box.state == before and box.tagged == ({11}, set())
    box.radarr.answers = {}
    assert copy_tag._tick(box.rt) == 7 and box.run() is None
    assert box.tagged == (set(), set()) and box.state["clean"] is True


def test_no_tag_is_set_when_the_record_cannot_be_written(box, monkeypatch):
    """Without the record nobody would know later that there are tags to remove."""
    box.run()

    def refuse(rt, state):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(copy_tag, "_save", refuse)
    with pytest.raises(OSError, match="No space left"):
        box.run()
    assert box.tagged == (set(), set())


def test_a_run_that_is_cut_off_leaves_the_duty_to_remove_the_tags(box):
    box.ready().setting(virtual_ready_tag=False)
    box.run()
    assert box.state["clean"] is True
    box.setting(virtual_ready_tag=True)
    box.radarr.answers = {("GET", "movie"): JobCancelled()}
    with pytest.raises(JobCancelled):
        box.run()
    assert box.state["clean"] is False
    assert box.doctor.status == "warn" and "did not finish" in box.doctor.summary


def test_a_first_run_that_is_cut_off_is_not_ok_either(box):
    box.radarr.answers = {("GET", "movie"): JobCancelled()}
    with pytest.raises(JobCancelled):
        box.run()
    assert box.doctor.status == "warn" and "did not finish" in box.doctor.summary


@pytest.mark.parametrize("at", [("GET", "movie"), ("GET", "episode")])
def test_a_cancel_ends_the_run_wherever_it_comes(box, at):
    box.ready()
    app = box.radarr if at[1] == "movie" else box.sonarr
    app.answers = {at: JobCancelled()}
    with pytest.raises(JobCancelled):
        box.run()
    assert app.writes == [] and box.doctor.status == "warn"


@pytest.mark.parametrize("tagged", [False, True])
def test_after_a_crash_between_the_two_saves_one_good_run_is_not_enough(box, monkeypatch, tagged):
    """The run that crashed had seen that the film can't be streamed, so the good run before it no longer counts."""
    box.ready() if tagged else box.run()
    box.change(1, quality=None)

    def crash(*a, **kw):
        raise MemoryError

    with monkeypatch.context() as m:
        m.setattr(copy_tag.records, "installed_apps", crash)
        with pytest.raises(MemoryError):
            box.run()
    assert box.doctor.status == "warn" and "did not finish" in box.doctor.summary
    box.change(1, quality="1080p")
    box.run()
    assert box.radarr.tagged() == set()
    box.run()
    assert box.radarr.tagged() == {11} and box.doctor.status == "ok"


# ---------------------------------------------------------------- off


class Runner:
    def __init__(self, live=False):
        self.sent, self.live = [], live

    def submit(self, kind, params, **kw):
        if self.live:
            raise JobConflict("still running")
        self.sent.append(kind)
        return 7


@pytest.mark.parametrize("off", [{"virtual_ready_tag": False}, {"virtual_root": None}])
def test_switching_off_removes_the_tag_once_and_is_silent_after_that(box, off):
    box.ready()
    box.setting(**off)
    box.rt.runner = Runner()
    assert copy_tag._tick(box.rt) == 7 and "titles may still have it" in box.doctor.summary
    box.radarr.answers = {("PUT", "movie/editor"): ConnectionResetError("reset")}
    box.run()
    assert box.tagged == ({11}, set()) and box.doctor.status == "warn" and "Radarr" in box.doctor.summary
    assert copy_tag._tick(box.rt) == 7  # again, until it worked
    box.radarr.answers = {}
    box.run()
    assert box.tagged == (set(), set())
    assert [w[2]["applyTags"] for w in box.writes] == ["remove"]
    rows = len(box.rows)
    assert copy_tag._tick(box.rt) is None and box.doctor is None
    box.run()
    assert box.radarr.calls == box.sonarr.calls == [] and len(box.rows) == rows and not box.acted


def test_switching_off_needs_no_mycelium(box):
    box.ready().setting(virtual_ready_tag=False)
    records.mark_removed(box.rt.db, "mycelium")
    box.run()
    assert box.tagged == (set(), set()) and box.doctor is None


def test_a_host_that_never_had_it_on_is_left_alone(box):
    box.setting(virtual_ready_tag=False)
    box.radarr.items[12]["tags"].append(OURS)
    box.rt.runner = Runner()
    assert copy_tag._tick(box.rt) is None and box.doctor is None
    box.run()
    assert box.radarr.calls == [] and box.rows == [] and not (box.rt.paths.root / copy_tag.STATE).exists()


def test_switched_on_again_it_starts_with_two_runs(box):
    box.ready().setting(virtual_ready_tag=False)
    box.run()
    box.setting(virtual_ready_tag=True)
    box.run()
    assert box.tagged == (set(), set())
    box.run()
    assert box.tagged == ({11}, {21})


# ---------------------------------------------------------------- the schedule and the doctor


def test_it_runs_every_hour_and_never_twice_at_once(box):
    entries = []
    copy_tag.register_schedule(type("S", (), {"register": lambda self, *a, **kw: entries.append(a)})())
    (kind, when, tick), = entries
    assert kind == "storage.copy_tag" and isinstance(when, Interval) and when.seconds == 3600
    box.rt.runner = Runner()
    assert tick(box.rt) == 7 and box.rt.runner.sent == ["storage.copy_tag"]
    box.rt.runner = Runner(live=True)
    assert tick(box.rt) is None


def test_the_doctor_warns_when_no_run_came_for_hours(box):
    assert "first run comes within the hour" in box.doctor.summary
    box.ready()
    copy_tag._save(box.rt, {**box.state, "at": "2020-01-01T00:00:00+00:00"})
    assert box.doctor.status == "warn" and "may be wrong by now" in box.doctor.summary


# ---------------------------------------------------------------- the share is not touched, the token stays where it is


def test_no_file_and_no_title_folder_on_the_share_is_opened_or_looked_at(box, monkeypatch):
    """Every look at a file there adds the title at the provider again; the folders are empty, so none was needed."""
    touched = []

    def watch(module, name):
        real = getattr(module, name)

        def spy(path, *a, **kw):
            if isinstance(path, str | os.PathLike) and os.fspath(path).replace("\\", "/").startswith(box.share.as_posix() + "/"):
                touched.append((name, str(path)))
            return real(path, *a, **kw)

        monkeypatch.setattr(module, name, spy)

    if not POSIX:  # the stand-in looks at folders in this process; on Linux a child process lists their parents
        monkeypatch.setattr(virtual_probe, "folders", lambda path, tops, names, lock: (3, set(names)))
    for name in ("open", "stat", "lstat", "scandir", "listdir"):
        watch(os, name)
    watch(builtins, "open")
    box.run()
    box.run()
    assert box.tagged == ({11}, {21}) and touched == []
    assert [p for p in box.share.rglob("*") if p.is_file()] == []


def test_the_token_is_never_read(box, monkeypatch):
    asked, read = [], vl._read_items

    def spy(con, more=()):
        con.set_trace_callback(asked.append)
        return read(con, more)

    monkeypatch.setattr(vl, "_read_items", spy)
    box.ready()
    selects = [q for q in asked if re.search(r"select\b.*\bfrom virtual_items", q, re.IGNORECASE)]
    assert selects and not any("token" in q or "*" in q for q in selects)


@pytest.mark.parametrize("fault", MYCELIUM_FAULTS)
def test_the_token_shows_up_nowhere_whatever_goes_wrong(box, fault, monkeypatch):
    action, text = MYCELIUM_FAULTS[fault]
    box.ready()
    written = [json.dumps(box.state)]
    action(box, monkeypatch)
    written += [str(box.run()), json.dumps(box.state), str(box.doctor), *box.logs]
    written += [f"{r.target} {r.detail}" for r in activity.list_recent(box.rt.db, 200)]
    assert text in "\n".join(written)  # the fault did come up
    assert TOKEN not in "\n".join(written) and box.radarr.key not in "\n".join(written)


# ---------------------------------------------------------------- good enough to replace the file


@pytest.mark.parametrize("quality", ["1080p", "2160p", "4K"])
def test_a_copy_of_at_least_1080p_is_good_enough(box, quality):
    box.change(1, quality=quality)
    box.ready()


def _choose(box, choice):
    options = dict(records.get_app(box.rt.db, "mycelium").options)
    options["settings"] = {**(options.get("settings") or {}), "audio_language": choice}
    with box.rt.db.transaction() as con:
        con.execute("UPDATE apps SET options_json = ? WHERE id = 'mycelium'", (json.dumps(options),))


@pytest.mark.parametrize(("choice", "marks", "good"), [
    ("English", ["rus", "eng"], True), ("English", ["en-US"], True), ("English", ["dut"], False),
    ("Dutch", ["dut"], True), ("Dutch", ["nld"], True), ("Dutch", ["eng"], False),
    ("Dutch, then English", ["eng"], True), ("Dutch, then English", ["rus"], False),
    ("Russian", ["rus"], True), ("Russian", ["eng"], False),
    ("No preference", ["rus"], True), ("No preference", [None], True),
    ("Klingon", ["eng"], True), ("Klingon", ["rus"], False), (None, ["rus"], False)])  # fmt: skip
def test_the_copy_must_have_the_language_chosen_for_mycelium(box, choice, marks, good):
    _choose(box, choice)
    _audio(*marks)(box)
    box.run()
    box.run()
    assert (11 in box.tagged[0]) is good, box.logs


def _marked(length, *marks):
    return _tracks(length, *({"tags": {"language": m}} if m else {"index": 1} for m in marks))


def _speaks(item, file, original, local, count=None):
    """Let Radarr or Sonarr say the original language of a title and the soundtracks of one of its files."""
    item["originalLanguage"] = {"id": 1, "name": original}
    file["mediaInfo"].update(audioLanguages=local, audioStreamCount=len(local.split("/")) if count is None else count)


@pytest.mark.parametrize(("original", "local", "marks", "good"), [
    ("Bengali", "ben", ["ben"], True),  # no English release: the original language will do
    ("Bengali", "ben", ["bn-IN"], True), ("Bengali", "ben/ben", ["hin", "ben"], True),
    ("Bengali", "ben/hin", ["hin", "ben"], False),  # the file has a dub, and no copy but one in the chosen language makes up for it
    ("Bengali", "ben", ["eng"], True),  # the chosen language always does
    ("Bengali", "ben", ["hin"], False), ("Bengali", "ben", [None], False), ("Bengali", "ben", ["und"], False),
    ("Bengali", "ben/eng", ["ben"], False), ("English", "eng", ["ben"], False),
    ("Japanese", "jpn/eng", ["jpn"], False),  # the file has an English dub, and the copy does not
    ("Japanese", "fre", ["jpn"], False), ("Japanese", "jpn/fre", ["jpn"], False),  # the only French one would be lost
    ("Japanese", "fre", ["eng"], True), ("Japanese", "jpn/en-US", ["jpn"], False), ("Japanese", "jpn", ["jpn"], True), ("French", "fre", ["fra"], True),
    ("Spanish (Latino)", "spa", ["es-MX"], True), ("Japanese", "eng", ["jpn", "eng"], True),
])  # fmt: skip
def test_the_original_language_will_do_only_for_a_file_that_has_no_other(box, original, local, marks, good):
    film = box.radarr.items[11]
    _speaks(film, film["movieFile"], original, local)
    box.change(1, spore_tracks=_marked(6000.4, *marks))
    box.run()
    box.run()
    assert (11 in box.tagged[0]) is good, box.logs


UNKNOWN_AUDIO = {
    "no-local-languages": lambda item, info: info.pop("audioLanguages"),
    "local-languages-empty": lambda item, info: info.update(audioLanguages=""),
    "local-languages-not-a-text": lambda item, info: info.update(audioLanguages=["ben"]),
    "one-local-soundtrack-without-a-mark": lambda item, info: info.update(audioLanguages="ben/und", audioStreamCount=2),
    "one-local-soundtrack-not-listed": lambda item, info: info.update(audioStreamCount=2),
    "no-count": lambda item, info: info.pop("audioStreamCount"),
    "a-code-that-is-not-known": lambda item, info: info.update(audioLanguages="ben/mul", audioStreamCount=2),
    "no-original-language": lambda item, info: item.pop("originalLanguage"),
    "original-language-null": lambda item, info: item.update(originalLanguage=None),
    "original-language-unknown": lambda item, info: item.update(originalLanguage={"id": 0, "name": "Unknown"}),
    "original-language-new-to-us": lambda item, info: item.update(originalLanguage={"id": 999, "name": "Klingon"}),
}


@pytest.mark.parametrize("fault", UNKNOWN_AUDIO)
def test_without_sure_facts_about_the_local_file_only_the_chosen_language_will_do(box, fault):
    film = box.radarr.items[11]
    _speaks(film, film["movieFile"], "Bengali", "ben")
    box.change(1, spore_tracks=_marked(6000.4, "ben"))
    box.ready()
    UNKNOWN_AUDIO[fault](film, film["movieFile"]["mediaInfo"])
    box.run()
    assert box.tagged == (set(), {21})
    assert f"1 in Radarr have a streamed copy that does not count: {copy_tag.FOREIGN}" in box.logs
    box.change(1, spore_tracks=_marked(6000.4, "eng"))
    box.run()
    box.run()
    assert box.tagged == ({11}, {21})


@pytest.mark.parametrize(("local", "good"), [("jpn", True), ("jpn/eng", False), ("jpn/dut", False)])
def test_with_another_chosen_language_the_file_still_may_have_the_original_one_only(box, local, good):
    _choose(box, "Dutch")
    film = box.radarr.items[11]
    _speaks(film, film["movieFile"], "Japanese", local)
    box.change(1, spore_tracks=_marked(6000.4, "jpn"))
    box.run()
    box.run()
    assert (11 in box.tagged[0]) is good


@pytest.mark.parametrize(("local", "good"), [(("jpn", "jpn"), True), (("jpn", "jpn/eng"), False), (("jpn", ""), False)])
def test_every_episode_of_a_series_is_judged_by_its_own_file(box, local, good):
    for file, languages in zip(box.sonarr.files[21], local, strict=True):
        _speaks(box.sonarr.items[21], file, "Japanese", languages)
    box.change(2, spore_tracks=_marked(2400, "jpn"))
    box.change(3, spore_tracks=_marked(2450, "jpn"))
    box.run()
    box.run()
    assert (21 in box.tagged[1]) is good, box.logs


def test_an_episode_with_an_english_file_needs_an_english_copy_and_the_other_does_not(box):
    for file, languages in zip(box.sonarr.files[21], ("jpn", "jpn/eng"), strict=True):
        _speaks(box.sonarr.items[21], file, "Japanese", languages)
    box.change(2, spore_tracks=_marked(2400, "jpn"))
    box.ready()  # the copy of the second one has English


def test_every_language_of_radarr_and_sonarr_has_its_codes():
    names = """Afrikaans;Albanian;Arabic;Azerbaijani;Bengali;Bosnian;Bulgarian;Catalan;Chinese;Croatian;Czech;Danish;Dutch;English;
        Estonian;Finnish;Flemish;French;Georgian;German;Greek;Hebrew;Hindi;Hungarian;Icelandic;Indonesian;Irish;Italian;Japanese;
        Kannada;Korean;Latvian;Lithuanian;Macedonian;Malay;Malayalam;Marathi;Mongolian;Norwegian;Persian;Polish;Portuguese;
        Portuguese (Brazil);Romanian;Romansh;Russian;Serbian;Slovak;Slovenian;Spanish;Spanish (Latino);Swedish;Tagalog;Tamil;
        Telugu;Thai;Turkish;Ukrainian;Urdu;Uzbek;Vietnamese"""
    assert copy_tag.ORIGINAL.keys() == {n.strip() for n in names.split(";")}
    known = frozenset().union(*copy_tag.ORIGINAL.values())
    assert all(re.fullmatch("[a-z]{2,3}", c) for c in known) and "und" not in known
    assert all({len(c) for c in codes} == {2, 3} for codes in copy_tag.ORIGINAL.values())


@pytest.mark.parametrize("values", [{"quality": "720p"}, {"spore_tracks": _tracks(2450, {"tags": {"language": "rus"}})}])
def test_one_episode_that_is_not_good_enough_keeps_the_tag_off_the_series(box, values):
    box.ready().change(3, **values)
    box.run()
    assert box.tagged == ({11}, set())
