"""The virtual library with Mycelium: its own list and folders, a local file first, and one app at a time with Clyde.

Windows gets the same stand-ins as in ``test_virtual_library``; on Linux the folder and the child processes are real.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from test_virtual_library import FILM, POSIX, SHOW, MemoryTree, World, _existing, _listing, check

from stackhull.core.mountinfo import MountRecord, MountTable
from stackhull.lifecycle import hookctx, records, virtual_library as vl
from stackhull.storage import layout, virtual_probe, virtual_view as view

MATRIX, LOST = "movie:imdb-tt0133093", "tv:imdb-tt0411008:1:2"
COLUMNS = ("id INTEGER PRIMARY KEY", "token TEXT", "title TEXT", "media_type TEXT", "strm_path TEXT", "imdb_id TEXT",
           "season INTEGER", "episode INTEGER", "year INTEGER")  # fmt: skip


def _folders(path, tops, names, lock):
    root = Path(path)
    return sum(len(list((root / t).iterdir())) for t in tops if (root / t).is_dir()), {n for n in names if (root / n).is_dir()}


class Share(World):
    """The host of ``World`` with Mycelium's share and list beside those of Clyde."""

    def __init__(self, env, root):
        super().__init__(env, root)
        self.share = Path(self.root, "mycelium")
        self.mounted.append(self.share.as_posix())
        self.requests = root / "data-mycelium"
        self.requests.mkdir()
        self.table()
        self.title("movies/The Matrix (1999)/The Matrix (1999)", "tt0133093")
        self.title("series/Lost/Season 01/Lost S01E02", "tt0411008", season=1, episode=2)

    def items(self, text, *values):
        with closing(sqlite3.connect(self.requests / "requests.db")) as con:
            con.execute(text, values)
            con.commit()

    def table(self, columns=COLUMNS):
        self.items("DROP TABLE IF EXISTS virtual_items")
        self.items(f"CREATE TABLE virtual_items ({', '.join(columns)})")

    def title(self, path, imdb, *, season=None, episode=None, on_mount=True, prefix="/data/media/"):
        self.items("INSERT INTO virtual_items (title, media_type, strm_path, imdb_id, season, episode) VALUES (?, ?, ?, ?, ?, ?)",
                   path.rpartition("/")[2], "movie" if path.startswith("movies") else "series", f"{prefix}{path}.strm",
                   imdb, season, episode)  # fmt: skip
        if on_mount:
            file = self.share / f"{path}.mkv"
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"stream")

    @property
    def targets(self):
        with view.Tree(self.root, "mycelium") as tree:
            return set(tree.read().values())


@pytest.fixture
def hosts(pilot, tmp_path, monkeypatch):
    """``hosts(*apps)`` -> the host with these apps and Plex."""
    def build(*apps):
        env = pilot(*apps, "plex")
        w = Share(env, tmp_path)

        def transport(method, url, headers, body, timeout):
            assert (method, urlsplit(url).hostname) == ("GET", "plex")
            return w.plex.handle(url, headers)

        monkeypatch.setattr(hookctx, "_transport", transport)
        monkeypatch.setattr(vl, "_clock", lambda: w.now)
        monkeypatch.setattr(vl, "_db_folder", lambda rt, source="clyde": str(w.requests if source == "mycelium" else w.db))
        monkeypatch.setattr(layout, "_only_root_writes", lambda st: True)
        monkeypatch.setattr(layout, "read_host_mount_table",
                            lambda: MountTable(tuple(MountRecord(p, "cifs", "x") for p in w.mounted)))  # fmt: skip
        if not POSIX:
            monkeypatch.setattr(MemoryTree, "roots", {})
            monkeypatch.setattr(view, "Tree", MemoryTree)
            monkeypatch.setattr(layout, "virtual_root_path_problem", lambda path, owned: None)
            monkeypatch.setattr(virtual_probe, "problem", lambda path, lock: None)
            monkeypatch.setattr(virtual_probe, "listing", _listing)
            monkeypatch.setattr(virtual_probe, "folders", _folders)
            monkeypatch.setattr(virtual_probe, "existing", _existing)
        return w

    return build


@pytest.fixture
def world(hosts):
    return hosts("mycelium")


def test_titles_of_mycelium_are_linked_into_its_share(world):
    ctx = world.run()
    assert world.links == {MATRIX, LOST}, ctx.text
    assert world.targets == {"../../../mycelium/movies/The Matrix (1999)/The Matrix (1999).mkv",
                             "../../../../mycelium/series/Lost/Season 01/Lost S01E02.mkv"}  # fmt: skip
    assert ("1", "/mnt/virtual/library/Movies/The Matrix (1999) {imdb-tt0133093}") in world.plex.scans
    assert ("2", "/mnt/virtual/library/TV Shows/Lost {imdb-tt0411008}") in world.plex.scans
    assert world.state["source"] == "mycelium" and check(world).status == "ok"
    assert not world.run().acted  # nothing new


def test_a_local_file_always_wins_over_mycelium(world):
    world.plex.film(603, world.file("media/movies/The Matrix/matrix.mkv"), guids=["tmdb://603", "imdb://tt0133093"])
    world.plex.show(4607, (1, 2, world.file("media/tv/Lost/Lost - S01E02.mkv")), guid="imdb://tt0411008")
    world.run()
    assert world.links == set() and world.state["counts"]["hidden"] == 2
    Path(world.data, "media/tv/Lost/Lost - S01E02.mkv").unlink()
    world.run()
    assert world.links == {LOST}


def test_a_local_file_that_arrives_takes_the_link_away(world):
    world.run()
    world.plex.film(603, world.file("media/movies/The Matrix/matrix.mkv"), guids=["imdb://tt0133093"])
    world.run()
    assert world.links == {LOST}


@pytest.mark.parametrize("streamed", [(10,), tuple(range(1, 11))], ids=["only-the-missing-one", "the-whole-season"])
@pytest.mark.parametrize("app", ["clyde", "mycelium"])
def test_a_season_that_is_partly_local_streams_only_the_missing_episode(hosts, app, streamed):
    """It is decided for each episode, not for the show or the season."""
    world, ids = hosts(app), {"clyde": "tmdb-1399", "mycelium": "imdb-tt0944947"}[app]
    for n in streamed:
        if app == "clyde":
            world.add(1399, "Thrones", 2011, season=1, episode=n)
        else:
            world.title(f"series/Thrones/Season 01/Thrones S01E{n:02}", "tt0944947", season=1, episode=n)
    episodes = [(1, n, world.file(f"media/tv/Thrones/Season 01/Thrones - S01E{n:02}.mkv")) for n in range(1, 10)]
    world.plex.show(1399, *episodes, guid=ids.replace("-", "://"))
    others = {"clyde": {FILM, SHOW}, "mycelium": {MATRIX, LOST}}[app]
    world.run()
    assert world.links == others | {f"tv:{ids}:1:10"}
    assert world.state["counts"]["hidden"] == len(streamed) - 1
    files = {p: p.read_bytes() for p in Path(world.data, "media/tv/Thrones").rglob("*.mkv")}

    late = world.file("media/tv/Thrones/Season 01/Thrones - S01E10.mkv")
    world.plex.items["2"].append({**world.plex.items["2"][-1], "ratingKey": "e1399-1-10", "index": 10,
                                  "Media": [{"Part": [{"file": late}]}]})  # fmt: skip
    world.plex.scans.clear()
    ctx = world.run()
    assert world.links == others and world.state["counts"]["removed"] == 1, ctx.text
    assert len(world.plex.scans) == 1 and "Thrones" in world.plex.scans[0][1]
    assert {p: p.read_bytes() for p in files} == files and len(files) == 9

    Path(world.data, "media/tv/Thrones/Season 01/Thrones - S01E10.mkv").unlink()
    world.run()
    assert world.links == others | {f"tv:{ids}:1:10"}  # and back, for that episode alone


def test_a_local_title_without_an_imdb_id_is_named(world):
    world.plex.film(603, world.file("media/movies/m.mkv"))
    world.run()
    assert "no IMDb id" in world.state["review"]["Film 603 (local)"]


def test_the_files_of_the_share_are_never_listed(world, monkeypatch):
    """Mycelium asks TorBox for the size of each file that is listed."""
    monkeypatch.setattr(virtual_probe, "listing", lambda *a: pytest.fail("the files were listed"))
    asked = []
    monkeypatch.setattr(virtual_probe, "folders", lambda path, tops, names, lock: (
        asked.append((path, sorted(tops), sorted(names))) or _folders(path, tops, names, lock)))  # fmt: skip
    world.run()
    assert asked == [(f"{world.root}/mycelium", ["movies", "series"], ["movies/The Matrix (1999)", "series/Lost/Season 01"])]


def test_a_title_that_leaves_mycelium_loses_its_link_after_a_while(world):
    world.run()
    world.items("DELETE FROM virtual_items WHERE imdb_id = 'tt0133093'")
    (world.share / "movies/The Matrix (1999)/The Matrix (1999).mkv").unlink()
    (world.share / "movies/The Matrix (1999)").rmdir()
    world.run()
    assert world.links == {MATRIX, LOST}  # it may come back
    world.now += vl.AWAY_S + 1
    world.run()
    assert world.links == {LOST}


def test_an_episode_that_leaves_a_season_that_stays_is_away_too(world):
    """Only folders are read, so the list itself has to say that the file is gone."""
    world.title("series/Lost/Season 01/Lost S01E03", "tt0411008", season=1, episode=3)
    world.run()
    world.items("DELETE FROM virtual_items WHERE episode = 3")
    world.run()
    world.now += vl.AWAY_S + 1
    world.run()
    assert world.links == {MATRIX, LOST}


def test_an_empty_list_of_mycelium_holds(world):
    world.run()
    world.items("DELETE FROM virtual_items")
    assert "look in Mycelium" in world.holds("Mycelium's list is empty, but the view has 2 titles").text


def test_an_empty_share_holds(world, monkeypatch):
    world.run()
    monkeypatch.setattr(virtual_probe, "folders", lambda *a: (0, set()))
    world.holds("the streaming mount is empty")


def test_an_unknown_list_holds(world):
    world.table([c for c in COLUMNS if not c.startswith("strm_path")])
    world.holds("Mycelium's list has no column strm_path")
    (world.requests / "requests.db").unlink()
    world.holds("Mycelium's list can't be read")


@pytest.mark.parametrize(("path", "values", "want"), [
    ("/data/media/movies/Up (2009)/Up (2009).strm", {}, ("movie", "Up", 2009, None, None, "movies/Up (2009)", "Up (2009).mkv")),
    ("movies/Up/Up.strm", {"year": 2009}, ("movie", "Up", 2009, None, None, "movies/Up", "Up.mkv")),
    ("/old/series/media/series/Lost/Season 01/Lost S01E02.strm", {},  # the one that fits counts, and the name has the numbers
     ("episode", "Lost", None, 1, 2, "series/Lost/Season 01", "Lost S01E02.mkv")),
    ("/data/media/movies/Mr. Up (2009)/Mr. Up (2009).strm", {},
     ("movie", "Mr. Up", 2009, None, None, "movies/Mr. Up (2009)", "Mr. Up (2009).mkv")),
    # a title with the name of one of the two folders: only the whole shape tells where the path begins
    ("/data/media/series/movies/Season 01/movies S01E02.strm", {},
     ("episode", "movies", None, 1, 2, "series/movies/Season 01", "movies S01E02.mkv")),
    ("/data/media/movies/series/series.strm", {"year": 2009}, ("movie", "series", 2009, None, None, "movies/series", "series.mkv")),
    ("/data/series/movies/Up (2009)/Up (2009).strm", {}, ("movie", "Up", 2009, None, None, "movies/Up (2009)", "Up (2009).mkv")),
    ("/data/media/series/Lost/Lost S01E02.strm", {}, None),  # no season folder: not a path Mycelium makes
    ("/data/media/movies/../x/x.strm", {}, None), ("/data/media/other/x.strm", {}, None), ("movies", {}, None), ("", {}, None),
])  # fmt: skip
def test_a_row_of_mycelium(path, values, want):
    row = vl._item({"title": "x", "strm_path": path, "imdb_id": "tt0133093", "season": None, "episode": None, "year": None,
                    **values})  # fmt: skip
    assert (row and (row.kind, row.title, row.year, row.season, row.episode, row.exact, row.file)) == want


def test_with_both_apps_the_view_stays_with_clyde(hosts):
    w = hosts("clyde", "mycelium")
    ctx = w.run()
    assert w.links == {FILM, SHOW} and "the titles of Mycelium are not in it" in ctx.text
    w.plex.sections[0]["Location"].append({"path": "/mnt/virtual/mycelium/movies"})
    w.run()
    assert check(w).status == "ok"  # the view does not replace that folder, so it is no double
    records.set_desired_state(w.rt.db, "clyde", "stopped")
    assert "it follows Mycelium once Clyde is removed" in w.holds("Clyde is not installed or is stopped").text


def test_with_both_apps_a_first_run_takes_the_one_that_runs(hosts):
    w = hosts("clyde", "mycelium")
    records.set_desired_state(w.rt.db, "clyde", "stopped")
    w.run()
    assert w.links == {MATRIX, LOST}
    records.set_desired_state(w.rt.db, "clyde", "running")
    w.run()
    assert w.links == {MATRIX, LOST} and w.state["source"] == "mycelium"  # it does not turn over by itself


def test_a_view_made_before_mycelium_existed_stays_with_clyde(hosts):
    w = hosts("clyde", "mycelium")
    vl._save(w.rt, {"at": "2026-01-01T00:00:00Z"})
    records.set_desired_state(w.rt.db, "clyde", "stopped")
    w.holds("Clyde is not installed or is stopped")


def test_the_view_moves_to_mycelium_once_clyde_is_removed(hosts):
    w = hosts("clyde", "mycelium")
    w.run()
    records.mark_removed(w.rt.db, "clyde")
    w.mounted.remove(f"{w.root}/clyde")
    w.run()
    assert w.links == {FILM, SHOW, MATRIX, LOST}  # the old links are the view's own, not somebody else's
    w.now += vl.AWAY_S + 1
    w.run()
    assert w.links == {MATRIX, LOST} and not any("clyde" in t for t in w.targets)


def test_a_link_to_a_place_the_share_does_not_have_is_not_the_views():
    path = "Movies/Up (2009) {imdb-tt1049413}/Up (2009) {imdb-tt1049413}.mkv"
    good = "../../../mycelium/movies/Up (2009)/Up (2009).mkv"
    assert view.target_of(path, good, "mycelium") == ("movies/Up (2009)", "Up (2009).mkv") and view.is_link(path, good)
    assert view.link_text(path, ("movies/Up (2009)", "Up (2009).mkv"), "mycelium") == good
    for bad in ("../../../mycelium/movies/../x.mkv", "../../../mycelium/movies/x.mkv", "../../../mycelium/other/Up/x.mkv",
                "../../../mycelium/movies/a/b/x.mkv", "../../../mycelium/movies/Up/..", "../../mycelium/movies/Up/x.mkv",
                "../../../other/movies/Up/x.mkv", "/etc/passwd"):  # fmt: skip
        assert not view.is_link(path, bad), bad


def test_the_child_process_reads_folders_and_no_files(tmp_path):
    """The real script without its lock, which needs Linux; a file where a folder is expected is simply not there."""
    for folder in ("movies/A (2001)", "movies/B (2002)", "series/Lost/Season 01"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "series/file.txt").write_bytes(b"x")
    script = virtual_probe._FOLDERS.replace(virtual_probe._LOCKED, "import os, sys\nread = []\nreal = os.scandir\n"
                                            "os.scandir = lambda p: (read.append(p), real(p))[1]\n") + (
        "\nprint(json.dumps([os.path.relpath(p, sys.argv[2]).replace(os.sep, '/') for p in read]), file=sys.stderr)")  # fmt: skip
    ask = [["movies", "series"], ["movies/A (2001)", "movies/Gone", "series/Gone/Season 01", "series/Lost/Season 01",
                                  "series/Lost/Season 02", "series/file.txt/Season 01"]]  # fmt: skip
    got = subprocess.run([sys.executable, "-I", "-S", "-c", script, "lock", str(tmp_path)], input=json.dumps(ask).encode(),
                         capture_output=True, check=True, timeout=60)  # fmt: skip
    assert json.loads(got.stdout) == [4, ["movies/A (2001)", "series/Lost/Season 01"]]
    assert set(json.loads(got.stderr)) == {".", "movies", "series", "series/Lost", "series/file.txt"}


@pytest.mark.skipif(not POSIX, reason="needs the real child process")
def test_the_real_question_goes_through_the_lock(tmp_path):
    (tmp_path / "movies/A").mkdir(parents=True)
    assert virtual_probe.folders(str(tmp_path), ["movies", "series"], ["movies/A", "movies/B"], str(tmp_path / "lock")) == (
        1, {"movies/A"})  # fmt: skip
    with pytest.raises(virtual_probe.ProbeError, match="ENOENT"):
        virtual_probe.folders(str(tmp_path / "gone"), ["movies"], [], str(tmp_path / "lock"))
