"""The virtual library job from Clyde's list and Plex's library to the links, with every reason to hold still.

On Linux the folder of links and the child processes are the real ones. Windows has neither directory descriptors nor
links for everybody, so there a stand-in keeps the links in a dict and looks at the disk directly.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from _links_helpers import LinkCtx

from stackhull.core import activity
from stackhull.core.jobs import JobRunner
from stackhull.core.mountinfo import MountRecord, MountTable
from stackhull.core.scheduler import Scheduler
from stackhull.lifecycle import hookctx, records, virtual_library as vl
from stackhull.storage import layout, virtual_probe, virtual_view as view

POSIX = sys.platform != "win32"
FILM, SHOW = "movie:tmdb-603", "tv:tmdb-4607:1:2"
COLUMNS = ("id INTEGER PRIMARY KEY", "imdb_id TEXT", "tmdb_id TEXT", "title TEXT", "year INTEGER", "type TEXT",
           "season_number INTEGER", "episode_number INTEGER", "state TEXT", "filled_by_file TEXT", "filled_by_title TEXT",
           "original_scraped_torrent_title TEXT", "real_debrid_original_title TEXT", "location_on_disk TEXT", "version TEXT")  # fmt: skip


class MemoryTree:
    """``view.Tree`` without a file system; one dict per virtual folder."""

    roots: dict[str, dict[str, str]] = {}

    def __init__(self, root, app):
        self.links, self.app, self.foreign = self.roots.setdefault(root, {}), app, set()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        pass

    def read(self):
        return dict(self.links)

    def add(self, path, text):
        assert view.target_of(path, text, self.app)
        self.links[path] = text
        return True

    def remove(self, path, text):
        return self.links.pop(path, None) == text

    def prune(self):
        return 0


def _listing(path, names, lock):
    have = {p.name: {f.name: f.stat().st_size for f in p.iterdir()} for p in Path(path).iterdir()}
    return len(have), have


def _existing(files, folders, virtual_root, lock):
    return ({f: "yes" if Path(f).is_file() else "no" for f in files},
            {f for f in folders if not Path(f).is_dir() or not any(Path(f).iterdir())})  # fmt: skip


class Plex:
    """The part of Plex the job asks: sections, items by type, sessions and scans."""

    def __init__(self, token):
        self.token, self.items, self.sessions, self.scans = token, {"1": [], "2": [], "3": []}, [], []
        self.fail: dict[str, tuple[int, bytes]] = {}
        self.sections = [
            {"key": "1", "type": "movie", "Location": [{"path": "/homeserver/data/media/movies"},
                                                       {"path": "/mnt/virtual/library/Movies"}]},
            {"key": "2", "type": "show", "Location": [{"path": "/homeserver/data/media/tv"},
                                                      {"path": "/mnt/virtual/library/TV Shows"}]},
            {"key": "3", "type": "artist", "Location": [{"path": "/homeserver/data/media/music"}]},
        ]  # fmt: skip

    def handle(self, url, headers):
        assert headers.get("X-Plex-Token") == self.token
        u = urlsplit(url)
        for part, (status, body) in self.fail.items():
            if part in url:
                return status, {}, body
        if u.path.endswith("/refresh"):
            self.scans.append((u.path.split("/")[3], parse_qs(u.query)["path"][0]))
            return 200, {}, b""
        if u.path == "/library/sections":
            return self.box(Directory=self.sections)
        if u.path == "/status/sessions":
            return self.box(Metadata=self.sessions)
        kind = {"1": "movie", "2": "show", "4": "episode"}[parse_qs(u.query)["type"][0]]
        found = [i for i in self.items[u.path.split("/")[3]] if i["type"] == kind]
        at, size = int(headers["X-Plex-Container-Start"]), int(headers["X-Plex-Container-Size"])
        return self.box(Metadata=found[at:at + size], totalSize=len(found), size=len(found[at:at + size]))

    @staticmethod
    def box(**values):
        return 200, {}, json.dumps({"MediaContainer": values}).encode()

    def film(self, tmdb, *files, key=None, guids=None):
        self.items["1"].append({
            "ratingKey": key or f"m{tmdb}", "type": "movie", "title": f"Film {tmdb}",
            "Guid": [{"id": f"tmdb://{tmdb}"}] if guids is None else [{"id": g} for g in guids],
            "Media": [{"Part": [{"file": f}]} for f in files]})  # fmt: skip

    def show(self, tmdb, *episodes):
        self.items["2"].append({"ratingKey": f"s{tmdb}", "type": "show", "title": "Lost", "Guid": [{"id": f"tmdb://{tmdb}"}]})
        for season, number, file in episodes:
            self.items["2"].append({"ratingKey": f"e{tmdb}-{season}-{number}", "type": "episode", "title": "x",
                                    "grandparentRatingKey": f"s{tmdb}", "grandparentTitle": "Lost", "parentIndex": season,
                                    "index": number, "Media": [{"Part": [{"file": file}]}]})  # fmt: skip


class World:
    """One host with Clyde, Plex, the streaming mount and the media folder."""

    def __init__(self, env, root):
        self.rt, self.env, self.plex = env.rt, env, Plex(env.key("plex", "token"))
        self.root, self.data = (root / "v").as_posix(), (root / "data").as_posix()
        Path(self.root, "clyde", "__all__").mkdir(parents=True)
        for folder in ("movies", "tv"):
            self.file(f"media/{folder}/keep.txt")
        self.setting(virtual_library=True)
        self.mounted = [f"{self.root}/clyde"]
        self.config = env.dir("clyde") / "config.json"
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.checks_off(True)
        self.db = root / "db_content"
        self.db.mkdir()
        self.columns()
        self.add(603, "The Matrix", 1999)
        self.add(4607, "Lost", 2004, season=1, episode=2)

    def setting(self, **values):
        for key, value in {"virtual_root": self.root, "data_root": self.data, **values}.items():
            object.__setattr__(self.rt.settings.paths, key, value)  # native paths are not POSIX on Windows

    def checks_off(self, value):
        self.config.write_text(json.dumps({"Plex": {"disable_plex_library_checks": value}}), encoding="utf-8")

    def columns(self, columns=COLUMNS):
        with closing(sqlite3.connect(self.db / "media_items.db")) as con:
            con.execute("DROP TABLE IF EXISTS media_items")
            con.execute(f"CREATE TABLE media_items ({', '.join(columns)})")
            con.commit()

    def add(self, tmdb, title, year, *, season=None, episode=None, state="Collected", on_mount=True, imdb=None):
        name = f"{title}.{tmdb}" + (f".s{season:02}e{episode:02}" if season else "")
        row = {"tmdb_id": str(tmdb), "imdb_id": imdb, "title": title, "year": year, "type": "episode" if season else "movie",
               "season_number": season, "episode_number": episode, "state": state, "filled_by_file": f"{name}.mkv",
               "filled_by_title": name}  # fmt: skip
        self.sql(f"INSERT INTO media_items ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", *row.values())
        if on_mount:
            folder = Path(self.root, "clyde", "__all__", name)
            folder.mkdir(exist_ok=True)
            (folder / f"{name}.mkv").write_bytes(b"stream")

    def sql(self, text, *values):
        with closing(sqlite3.connect(self.db / "media_items.db")) as con:
            con.execute(text, values)
            con.commit()

    def file(self, rel):
        """Make a local file; return its path as Plex sees it."""
        path = Path(self.data, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"local")
        return f"/homeserver/data/{rel}"

    @property
    def links(self):
        with vl.view.Tree(self.root, "clyde") as tree:
            return {view.key_of(p) for p in tree.read()}

    @property
    def state(self):
        return vl.load_state(self.rt.paths)

    def run(self, **params):
        ctx = LinkCtx(self.rt)
        vl._job(ctx, params)
        return ctx

    def holds(self, word, **params):
        """Run, and prove that nothing changed and that it said why."""
        before = self.links
        self.plex.scans.clear()
        ctx = self.run(**params)
        assert self.links == before and self.plex.scans == [], ctx.text
        assert "nothing was changed" in ctx.text and word in ctx.text, ctx.text
        assert word in self.state["held"]
        return ctx


@pytest.fixture
def world(pilot, tmp_path, monkeypatch):
    env = pilot("clyde", "plex")
    w = World(env, tmp_path)

    def transport(method, url, headers, body, timeout):
        assert (method, urlsplit(url).hostname) == ("GET", "plex")
        return w.plex.handle(url, headers)

    monkeypatch.setattr(hookctx, "_transport", transport)
    monkeypatch.setattr(vl, "_db_folder", lambda rt: str(w.db))
    monkeypatch.setattr(layout, "_only_root_writes", lambda st: True)
    monkeypatch.setattr(layout, "read_host_mount_table",
                        lambda: MountTable(tuple(MountRecord(p, "fuse", "x") for p in w.mounted)))  # fmt: skip
    if not POSIX:
        monkeypatch.setattr(MemoryTree, "roots", {})
        monkeypatch.setattr(view, "Tree", MemoryTree)
        monkeypatch.setattr(layout, "virtual_root_path_problem", lambda path, owned: None)
        monkeypatch.setattr(virtual_probe, "problem", lambda path, lock: None)
        monkeypatch.setattr(virtual_probe, "listing", _listing)
        monkeypatch.setattr(virtual_probe, "existing", _existing)
    return w


# ---------------------------------------------------------------- the rule: local first


def test_streamed_titles_are_linked_and_plex_scans_only_their_folders(world):
    ctx = world.run()
    assert world.links == {FILM, SHOW} and ctx.acted
    assert world.plex.scans == [("1", "/mnt/virtual/library/Movies/The Matrix (1999) {tmdb-603}"),
                                ("2", "/mnt/virtual/library/TV Shows/Lost (2004) {tmdb-4607}")]  # fmt: skip
    assert world.state["counts"]["linked"] == 2 and world.state["held"] is None
    again = world.run()  # nothing new: no change, no scan, no activity row
    assert not again.acted and len(world.plex.scans) == 2


def test_a_local_file_hides_the_stream_and_its_loss_brings_it_back(world):
    world.run()
    local = world.file("media/movies/The Matrix/matrix.mkv")
    world.plex.film(603, local, "/mnt/virtual/library/Movies/The Matrix (1999) {tmdb-603}/The Matrix (1999) {tmdb-603}.mkv")
    world.run()
    assert world.links == {SHOW} and world.state["counts"]["hidden"] == 1
    assert world.plex.scans[-1] == ("1", "/mnt/virtual/library/Movies/The Matrix (1999) {tmdb-603}")
    Path(world.data, "media/movies/The Matrix/matrix.mkv").unlink()  # Plex still lists it: its trash is not emptied
    world.run()
    assert world.links == {FILM, SHOW} and world.state["counts"]["hidden"] == 0


def test_the_whole_way_from_the_schedule_to_the_links(world):
    """Through the real schedule and the real job runner: on, a local file comes, Plex fails, the file goes again."""
    rt, scheduler = world.rt, Scheduler(world.rt)
    rt.runner = JobRunner(rt)
    vl.register_schedule(scheduler)

    def tick():
        job = scheduler.run_now(vl.KIND, "operator")
        end = time.monotonic() + 60
        while (record := rt.runner.get(job)).status not in ("succeeded", "failed", "cancelled"):
            assert time.monotonic() < end, record
            time.sleep(0.02)
        text = "\n".join(rt.runner.read_log(job)[0])
        assert record.status == "succeeded", text
        return text

    rt.runner.start()
    try:
        assert "2 linked, 0 hidden because there is a local file, 2 to add" in tick()
        assert world.links == {FILM, SHOW}
        local = world.file("media/movies/The Matrix.mkv")
        world.plex.film(603, local)
        world.plex.fail = {"/library/sections/2/all": (500, b"")}
        assert "nothing was changed" in tick() and world.links == {FILM, SHOW}
        world.plex.fail = {}
        assert "1 to remove" in tick() and world.links == {SHOW}
        Path(world.data, "media/movies/The Matrix.mkv").unlink()
        assert "1 to add" in tick() and world.links == {FILM, SHOW}
    finally:
        rt.runner.stop(timeout=5)
    rows = [r.detail["ok"] for r in activity.list_recent(rt.db, 100) if r.action == vl.KIND]
    assert rows == [True, True, False, True] and check(world).status == "ok"


def test_a_local_file_with_two_episodes_hides_both(world):
    for number in (1, 3):
        world.add(4607, "Lost", 2004, season=1, episode=number)
    world.plex.show(4607, (1, 1, world.file("media/tv/Lost/Lost - S01E01-E02.mkv")))
    world.run()
    assert world.links == {FILM, "tv:tmdb-4607:1:3"}


def test_a_stream_of_a_title_is_not_a_local_file(world):
    world.plex.film(603, "/mnt/virtual/clyde/__all__/a/b.mkv")
    world.run()
    assert FILM in world.links


def test_a_title_that_plays_now_is_left_alone_until_it_ends(world):
    world.run()
    link = "/mnt/virtual/library/Movies/The Matrix (1999) {tmdb-603}/The Matrix (1999) {tmdb-603}.mkv"
    world.plex.film(603, world.file("media/movies/m.mkv"), link)
    world.plex.sessions = [{"type": "movie", "ratingKey": "m603", "Media": [{"Part": [{"key": "/x"}]}]}]
    world.run()
    assert FILM in world.links and world.state["counts"]["playing"] == 1
    world.plex.sessions = []
    world.run()
    assert world.links == {SHOW}


def test_titles_for_review_are_listed_not_linked(world):
    world.add(1, "Twice", 2001, imdb="tt0000001")
    world.add(2, "Twice", 2001, imdb="tt0000001")
    world.plex.film(9, world.file("media/movies/home video.mkv"), guids=["local://9"])
    ctx = world.run()
    assert world.links == {FILM, SHOW} and world.state["counts"]["review"] == 2
    assert "review: Twice (2001): its ids contradict each other" in ctx.text


def test_a_library_is_read_page_by_page(world, monkeypatch):
    monkeypatch.setattr(vl, "PAGE", 2)
    for n in range(1000, 1004):
        world.plex.film(n)
    world.plex.film(603, world.file("media/movies/m.mkv"))
    world.run()
    assert world.links == {SHOW}


# ---------------------------------------------------------------- off, preview, accept


def test_off_by_default_nothing_happens(world):
    world.setting(virtual_library=False)
    ctx = world.run()
    assert "switched off" in ctx.text and world.links == set() and world.state == {} and world.plex.scans == []
    assert not Path(world.root, "library").exists()
    submitted = []
    rt = SimpleNamespace(settings=world.rt.settings, runner=SimpleNamespace(submit=lambda *a, **k: submitted.append(a)))
    vl._tick(rt)
    assert submitted == []


def test_a_preview_changes_nothing_even_while_it_is_off(world):
    world.setting(virtual_library=False)
    world.checks_off(False)
    ctx = world.run(preview=True)
    assert "2 to add" in ctx.text and "+ Movies/The Matrix (1999) {tmdb-603}" in ctx.text
    assert world.links == set() and world.state == {} and world.plex.scans == [] and not ctx.acted


def many(world, count):
    for n in range(1000, 1000 + count):
        world.add(n, f"Film {n}", 2000)
    world.run()
    assert len(world.links) == count + 2


def test_a_mass_change_waits_for_somebodys_word(world):
    many(world, 30)
    world.sql("DELETE FROM media_items WHERE CAST(tmdb_id AS INTEGER) BETWEEN 1000 AND 1026")
    ctx = world.holds("27 of 32 titles would leave the view at once")
    assert "storage library --accept" in ctx.text
    world.run(accept=True)
    assert len(world.links) == 5 and world.state["held"] is None


def test_an_empty_list_after_many_titles_holds(world):
    many(world, 12)
    world.sql("DELETE FROM media_items")
    world.holds("Clyde's list is empty")


def test_a_library_that_shrinks_at_once_holds(world):
    for n in range(2000, 2030):
        world.plex.film(n, world.file(f"media/movies/{n}.mkv"))
    world.run()
    world.plex.items["1"].clear()
    world.holds("Plex lists 0 local titles, and 30 at the last run")


def test_many_local_files_gone_at_once_hold(world):
    for n in range(1000, 1030):
        world.add(n, f"Film {n}", 2000)
        world.plex.film(n, world.file(f"media/movies/{n}.mkv"))
    world.run()
    assert world.links == {FILM, SHOW}
    for n in range(1000, 1030):
        Path(world.data, f"media/movies/{n}.mkv").unlink()
    world.holds("30 of 30 local titles are gone at once")


# ---------------------------------------------------------------- unknown changes nothing


@pytest.fixture
def linked(world):
    """A view with two links, and a local file that would take one of them away."""
    world.run()
    world.plex.film(603, world.file("media/movies/m.mkv"))
    return world


@pytest.mark.parametrize(("part", "answer", "word"), [
    ("/library/sections", (500, b""), "/library/sections with status 500"),
    ("/library/sections", (200, b"<html>"), "did not answer /library/sections"),
    ("/library/sections/2/all", (401, b""), "status 401"),
    ("/status/sessions", (503, b""), "/status/sessions with status 503"),
    ("type=1", (200, b'{"MediaContainer": {"size": 5, "totalSize": 5}}'), "incomplete list"),
    ("type=1", (200, b'{"MediaContainer": {"Metadata": []}}'), "incomplete list"),
    ("type=4", (200, b'{"MediaContainer": {"totalSize": 1, "Metadata": ["x"]}}'), "does not understand"),
])  # fmt: skip
def test_a_plex_that_does_not_answer_completely(linked, part, answer, word):
    linked.plex.fail = {part: answer}
    ctx = linked.holds(word)
    assert linked.links == {FILM, SHOW} and "nothing was changed" in ctx.text


def test_a_plex_that_is_away(linked, monkeypatch):
    def refuse(*a, **k):
        raise ConnectionRefusedError(111, "refused")

    monkeypatch.setattr(hookctx, "_transport", refuse)
    linked.holds("Plex did not answer /library/sections")


def test_a_clyde_that_still_asks_plex(linked):
    linked.checks_off(False)
    assert "links sync clyde" in linked.holds("still looks for each title in Plex").text


def test_clydes_settings_that_cannot_be_read(linked):
    linked.config.write_text("{", encoding="utf-8")
    linked.holds("Clyde's settings can't be read")


def test_a_list_without_a_column_it_needs(linked):
    linked.columns([c for c in COLUMNS if not c.startswith("filled_by_file")])
    linked.holds("no column filled_by_file")


def test_a_list_that_is_away(linked):
    (linked.db / "media_items.db").unlink()
    linked.holds("Clyde's list can't be read")


def test_a_streaming_mount_that_is_away(linked):
    linked.mounted = []
    linked.holds("the streaming mount is away")


def test_a_streaming_mount_that_does_not_answer(linked, monkeypatch):
    monkeypatch.setattr(virtual_probe, "problem", lambda path, lock: "it did not answer within 5 seconds")
    linked.holds("the streaming mount: it did not answer")


def test_a_listing_that_does_not_come_back(linked, monkeypatch):
    def late(*a):
        raise virtual_probe.ProbeError("it did not answer within 90 seconds")

    with monkeypatch.context() as m:
        m.setattr(virtual_probe, "listing", late)
        linked.holds("the streaming mount: it did not answer")
    monkeypatch.setattr(virtual_probe, "existing", late)
    linked.holds("the media folder: it did not answer")


def test_a_streaming_mount_that_is_empty(linked, monkeypatch):
    monkeypatch.setattr(virtual_probe, "listing", lambda *a: (0, {}))
    linked.holds("the streaming mount is empty")


def test_something_mounted_in_the_view(linked):
    linked.mounted.append(f"{linked.root}/library/Movies")
    linked.holds("something is mounted at or below")


def test_an_unreadable_mount_table(linked, monkeypatch):
    monkeypatch.setattr(layout, "read_host_mount_table", lambda: MountTable(available=False))
    linked.holds("mount table is unavailable")


def test_a_media_folder_that_is_away(linked, monkeypatch):
    def refuse(*a, **k):
        raise layout.MountUnavailableError("data_root is not mounted")

    with monkeypatch.context() as m:
        m.setattr(layout, "require_mounts", refuse)
        linked.holds("the media folder is away")
    Path(linked.data).rename(Path(linked.data).with_name("moved"))
    linked.holds("the media folder is missing or empty")


def test_a_library_folder_that_is_empty_says_nothing_about_its_files(linked):
    linked.run()
    assert linked.links == {SHOW}
    movies = Path(linked.data, "media", "movies")
    movies.rename(movies.with_name("away"))
    movies.mkdir()  # the disk is not mounted
    linked.run()
    assert linked.links == {SHOW} and linked.state["counts"]["unknown"] == 1


def test_a_stopped_app(linked):
    records.set_desired_state(linked.rt.db, "plex", "stopped")
    linked.holds("Plex is not installed or is stopped")


def test_an_error_on_the_folder_itself(linked, monkeypatch):
    def refuse(self, path, text):
        raise view.ViewError("Movies must be an ordinary folder")

    monkeypatch.setattr(view.Tree, "remove", refuse)
    linked.holds("Movies must be an ordinary folder")


# ---------------------------------------------------------------- scans, records, status


def test_many_changes_ask_for_one_scan_per_folder_and_a_refused_scan_is_asked_again(world):
    world.plex.fail = {"/refresh": (500, b"")}
    world.run()
    assert len(world.state["scan"]) == 2
    world.plex.fail = {}
    world.run()
    assert len(world.plex.scans) == 2 and world.state["scan"] == []
    world.plex.scans.clear()
    many(world, vl.SCANS + 5)
    assert world.plex.scans == [("1", "/mnt/virtual/library/Movies")]


def test_no_secret_is_recorded_and_a_hold_is_reported_once(linked):
    token = linked.env.key("plex", "token")
    linked.plex.fail = {"/library/sections": (500, token.encode())}
    logs = linked.run().text + linked.run().text
    rows = [r for r in activity.list_recent(linked.rt.db, 100) if r.action == vl.KIND]
    assert [r.detail["ok"] for r in rows] == [False, True]  # two failed runs, one row
    assert token not in logs + json.dumps(linked.state) + "".join(str(r.detail) for r in rows)


def check(world):
    return vl.check_virtual_library(SimpleNamespace(settings=world.rt.settings, paths=world.rt.paths, db=world.rt.db))


def test_the_doctor_says_how_it_goes(world):
    assert (check(world).status, "has not run yet" in check(world).summary) == ("warn", True)
    world.run()
    got = check(world)
    assert got.status == "ok" and "2 streamed titles linked, 0 hidden" in got.summary and got.data["linked"] == 2
    world.mounted = []
    world.run()
    got = check(world)
    assert got.status == "warn" and "holds still: the streaming mount is away" in got.summary and got.data["linked"] == 2
    world.setting(virtual_library=False)
    got = check(world)
    assert got.status == "ok" and "is off; the 2 links" in got.summary
    world.setting(virtual_root=None)
    assert check(world) is None


def test_the_doctor_wants_the_view_in_plex_and_the_mount_out_of_it(world):
    world.plex.sections[0]["Location"].append({"path": "/mnt/virtual/clyde/Movies"})
    world.run()
    assert check(world).status == "warn" and "titles twice" in check(world).summary
    for s in world.plex.sections:
        s["Location"] = s["Location"][:1]
    world.run()
    assert check(world).status == "warn" and "/mnt/virtual/library/Movies" in check(world).hint


@pytest.mark.skipif(not POSIX, reason="needs the real folder and child processes")
def test_the_links_resolve_and_the_streams_are_never_deleted(world):
    world.run()
    (film,) = Path(world.root, "library", "Movies").rglob("*.mkv")
    assert film.is_symlink() and film.read_bytes() == b"stream" and not os.readlink(film).startswith("/")
    world.plex.film(603, world.file("media/movies/m.mkv"))
    world.run()
    assert not film.is_symlink()
    assert len(list(Path(world.root, "clyde", "__all__").rglob("*.mkv"))) == 2
    assert Path(world.data, "media/movies/m.mkv").read_bytes() == b"local"
