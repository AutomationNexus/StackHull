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
from stackhull.lifecycle import copy_tag, hookctx, records, virtual_library as vl
from stackhull.storage import layout, virtual_probe

FILM, SHOW = "tt0133093", "tt0411008"
FILM_DIR, SHOW_DIR = "movies/The Matrix (1999)", "series/Lost"
TOKEN = "fake-stream-token-1"  # noqa: S105
COLUMNS = ("id INTEGER PRIMARY KEY", "token TEXT", "title TEXT", "media_type TEXT", "strm_path TEXT", "imdb_id TEXT",
           "season INTEGER", "episode INTEGER", "year INTEGER", "spore_tracks TEXT", "quality TEXT", "info_hash TEXT")  # fmt: skip
OURS, OTHER = 7, 3  # tag ids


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

    def __init__(self, env, tmp_path):
        self.rt, self.root = env.rt, (tmp_path / "v").as_posix()
        self.share, self.db = Path(self.root, "mycelium"), tmp_path / "requests"
        self.share.mkdir(parents=True)
        self.db.mkdir()
        self.mounted, self.logs, self.acted = [self.share.as_posix()], [], False
        self.radarr, self.sonarr = Arr(env.key("radarr", "api_key"), "movie"), Arr(env.key("sonarr", "api_key"), "series")
        self.setting(virtual_root=self.root, virtual_ready_tag=True)
        self.sql(f"CREATE TABLE virtual_items ({', '.join(COLUMNS)})")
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
        tracks = json.dumps({"duration_s": length, "audio": []}) if length is not None else None
        self.sql(f"INSERT INTO virtual_items VALUES ({', '.join('?' * len(COLUMNS))})", n, TOKEN, path.rpartition("/")[2],
                 "movie" if path.startswith("movies") else "series", f"/data/media/{path}.strm", imdb, season, episode, None,
                 tracks, "1080p", f"{n:040x}")  # fmt: skip
        (self.share / path).parent.mkdir(parents=True, exist_ok=True)

    def change(self, n, **values):
        for column, value in values.items():
            self.sql(f"UPDATE virtual_items SET {column} = ? WHERE id = ?", value, n)  # noqa: S608

    def run(self):
        """Run the job once; return the error it ended with, or None."""
        ctx = LinkCtx(self.rt)
        self.radarr.writes, self.sonarr.writes, self.radarr.calls, self.sonarr.calls = [], [], [], []
        try:
            copy_tag._job(ctx, {})
        except RuntimeError as exc:
            return str(exc)
        finally:
            self.logs += ctx.lines
            self.acted = ctx.acted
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


@pytest.mark.parametrize(("local", "length", "good"), [
    ("1:40:00", 6120, True), ("1:40:00", 5880, True), ("1:40:00", 6121, False),  # 2 % of 100 minutes are 2 minutes
    ("4:00:00", 14580, True), ("4:00:00", 14581, False),  # 2 % would be 288 seconds, but 3 minutes is the most
    ("1:40:00.5000000", 6000, True), ("", 6000, False), (None, 6000, False), ("0:00:00", 1, False), ("a:b:c", 6000, False),
])  # fmt: skip
def test_how_far_the_lengths_of_a_film_may_differ(box, local, length, good):
    box.film(11, FILM, local)
    box.change(1, spore_tracks=json.dumps({"duration_s": length}))
    box.run()
    box.run()
    assert box.radarr.tagged() == ({11} if good else set())


@pytest.mark.parametrize(("local", "length", "good"), [
    ("20:00", 1260, True), ("20:00", 1261, False),  # 60 seconds, as 3 % are only 36
    ("1:00:00", 3708, True), ("1:00:00", 3709, False),  # 3 % are 108 seconds
])  # fmt: skip
def test_how_far_the_lengths_of_an_episode_may_differ(box, local, length, good):
    box.sonarr.files[21][0]["mediaInfo"]["runTime"] = local
    box.change(2, spore_tracks=json.dumps({"duration_s": length}))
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
    "length-zero": _length('{"duration_s": 0}'),
    "length-true": _length('{"duration_s": true}'),
    "length-text": _length('{"duration_s": "6000"}'),
    "length-not-a-number": _length('{"duration_s": NaN}'),
    "length-damaged": _length('{"duration_s": 60'),
    "wrong-length": _length('{"duration_s": 5000}'),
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
    "no-local-file": lambda b: b.radarr.items[11].update(hasFile=False, movieFile=None),
    "local-length-unknown": lambda b: b.radarr.items[11]["movieFile"].pop("mediaInfo"),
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


def test_a_replaced_release_counts_again_only_with_a_new_length(box):
    """Mycelium keeps the length of the release it replaced, so that length proves nothing for the new one."""
    box.ready().change(1, info_hash="f" * 40)
    for _ in range(3):
        box.run()
    assert box.radarr.tagged() == set()
    box.change(1, spore_tracks='{"duration_s": 6010}')
    box.run()
    box.run()
    assert box.radarr.tagged() == {11}


def test_a_length_first_seen_after_a_swap_never_counts(box):
    box.change(1, quality=None)
    box.run()
    box.change(1, quality="1080p")  # the same old length, with whatever release came in its place
    for _ in range(3):
        box.run()
    assert box.tagged == (set(), {21})


SHOW_FAULTS = {
    "bad-episode-in-another-season": lambda b: b.change(3, spore_tracks='{"duration_s": 1200}'),
    "episode-never-opened": lambda b: b.change(3, spore_tracks=None),
    "episode-not-in-mycelium": lambda b: b.sql("DELETE FROM virtual_items WHERE id = 3"),
    "season-folder-gone": lambda b: (b.share / SHOW_DIR / "Season 02").rmdir(),
    "other-number-in-mycelium": lambda b: b.change(3, episode=2),
    "two-numbers-in-mycelium": lambda b: b.change(3, strm_path=f"/data/media/{SHOW_DIR}/Season 02/Lost S02E05.strm"),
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
    "column-missing": (lambda b, m: b.sql("ALTER TABLE virtual_items DROP COLUMN quality"), ""),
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
    "episode-files": ("sonarr", {("GET", "episodefile"): (500, [])}),
    "episodes": ("sonarr", {("GET", "episode"): TimeoutError("timed out")}),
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
    bad.answers = {}
    box.run()
    assert box.tagged == (set(), set()) and box.doctor.status == "ok"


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


@pytest.mark.parametrize("text", ["{", "[]", '{"seen": []}', '{"runs": {"radarr": 2}}'])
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


def test_the_token_is_never_read_and_shows_up_nowhere(box, monkeypatch):
    asked, read = [], vl._read_items

    def spy(con, more=()):
        con.set_trace_callback(asked.append)
        return read(con, more)

    monkeypatch.setattr(vl, "_read_items", spy)
    box.ready()
    written = [json.dumps(box.state)]
    selects = [q for q in asked if re.search(r"select\b.*\bfrom virtual_items", q, re.IGNORECASE)]
    assert selects and not any("token" in q or "*" in q for q in selects)
    for action, _ in MYCELIUM_FAULTS.values():
        with monkeypatch.context() as m:
            try:
                action(box, m)
            except (OSError, sqlite3.Error):  # an earlier fault already took the list away
                continue
            written += [str(box.run()), json.dumps(box.state), str(box.doctor)]
    written += [*box.logs, *(f"{r.target} {r.detail}" for r in activity.list_recent(box.rt.db, 200))]
    assert TOKEN not in "\n".join(written)
    assert box.radarr.key not in "\n".join(written)
