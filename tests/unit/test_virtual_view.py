"""The virtual library view: names, matching and planning; and, on Linux, the folder of links itself."""

from __future__ import annotations

import os
import sys

import pytest

from stackhull.storage import virtual_view as view
from stackhull.storage.virtual_view import Local, Row

posix = pytest.mark.skipif(sys.platform == "win32", reason="needs directory descriptors and symbolic links")
FILM = "Movies/The Matrix (1999) {tmdb-603}/The Matrix (1999) {tmdb-603}.mkv"
FILM_TEXT = "../../../clyde/__all__/The.Matrix.1999.1080p/matrix.mkv"
SHOW = "TV Shows/Lost (2004) {tmdb-4607}/Season 01/Lost - S01E02.mkv"
SHOW_TEXT = "../../../../clyde/__all__/Lost.S01/lost.s01e02.mkv"


def film(title="The Matrix", year=1999, tmdb="603", imdb="tt0133093", folder="The.Matrix.1999.1080p", file="matrix.mkv", **kw):
    ids = {k: v for k, v in (("tmdb", tmdb), ("imdb", imdb)) if v}
    return Row("movie", title, year, ids, None, None, file, (folder,), **kw)


def episode(number=2, season=1, folder="Lost.S01", file=None, **kw):
    return Row("episode", "Lost", 2004, {"tmdb": "4607", "imdb": "tt0411008"}, season, number,
               file or f"lost.s01e{number:02}.mkv", (folder,), **kw)  # fmt: skip


def number(n, *files, **kw):
    """Return episode ``n`` of Lost's first season as Plex lists it."""
    return Local("episode", "Lost", {"tmdb": frozenset({"4607"})}, 1, n, tuple(f"/homeserver/data/{f}" for f in files), **kw)


def on_mount(*rows, size=1):
    out = {}
    for r in rows:
        out.setdefault(r.folders[0], {})[r.file] = size
    return out


def local(*files, kind="movie", season=None, number=None, **ids):
    return Local(kind, "x", {k: frozenset({v}) for k, v in ids.items()}, season, number, files or ("/homeserver/data/a.mkv",))


def make_plan(offer, current=None, mount=None, **kw):
    return view.plan(offer, current or {}, app="clyde", on_mount=mount or {}, **kw)


# ---------------------------------------------------------------- names


@pytest.mark.parametrize(("raw", "want"), [
    ("Face/Off", "Face Off"), ("a\\b", "a b"), ("..", "Untitled"), ("../../etc", "etc"), (".hidden", "hidden"),
    ("line\nbreak\x00\x07", "line break"), ("x\u202egnp", "x gnp"), ("", "Untitled"), ("  M.A.S.H.  ", "M.A.S.H"),
    ("[REC] {tmdb-1}", "(REC) (tmdb-1)"),
])  # fmt: skip
def test_a_title_becomes_one_safe_name(raw, want):
    assert view.clean(raw) == want


def test_a_long_title_fits_a_file_name_and_keeps_whole_characters():
    row = film(title="\u00e9" * 400)
    (path,) = [t.path for t in view.streams([row], on_mount(row)).titles.values()]
    assert all(len(part.encode()) <= 255 for part in path.split("/")) and "\ufffd" not in path


def test_names_carry_the_exact_id_and_links_are_relative():
    rows = [film(), episode()]
    offer = view.streams(rows, on_mount(*rows))
    got = make_plan(offer).add
    assert got == {FILM: FILM_TEXT, SHOW: SHOW_TEXT}
    assert view.key_of(FILM) == "movie:tmdb-603" and view.key_of(SHOW) == "tv:tmdb-4607:1:2"


def test_without_a_tmdb_id_the_imdb_id_is_used():
    row = film(tmdb=None)
    assert "{imdb-tt0133093}" in next(iter(view.streams([row], on_mount(row)).titles.values())).path


@pytest.mark.parametrize("raw", ["0", "-1", "603/..", "None", "", None, "6 3", "tt", "\u0663"])
def test_a_malformed_id_is_no_id(raw):
    assert view.ids_of(tmdb=raw, imdb=raw) == {}


@pytest.mark.parametrize(("guids", "want"), [
    (["tmdb://603", "imdb://tt0133093", "tvdb://9"], {"tmdb": {"603"}, "imdb": {"tt0133093"}, "tvdb": {"9"}}),
    (["com.plexapp.agents.imdb://tt0133093?lang=en"], {"imdb": {"tt0133093"}}),
    (["com.plexapp.agents.thetvdb://73739/1/2?lang=en"], {"tvdb": {"73739"}}),
    (["plex://movie/5d7768"], {}), (["local://12"], {}), ([""], {}),
])  # fmt: skip
def test_ids_from_plex(guids, want):
    assert {k: set(v) for k, v in view.guid_ids(guids).items()} == want


@pytest.mark.parametrize("path", [
    "Movies/x {tmdb-1}", "Movies/../x {tmdb-1}.mkv", "Movies/no id/no id.mkv", "Other/x {tmdb-1}/x.mkv",
    "TV Shows/x {tmdb-1}/Season 02/x - S01E01.mkv", "TV Shows/x {tmdb-1}/x - S01E01.mkv", "Movies/x {tmdb-0}/x.mkv", "",
])  # fmt: skip
def test_a_path_the_view_never_makes_is_not_its_own(path):
    assert view.key_of(path) is None


@pytest.mark.parametrize("text", [
    "/etc/passwd", "../../../clyde/__all__/a/../b", "../../../clyde/__all__/a", "../../../clyde/__all__/a/b/c",
    "../../../other/__all__/a/b.mkv", "../../../../clyde/__all__/a/b.mkv", "../../../clyde/__all__/../b.mkv", "",
])  # fmt: skip
def test_a_link_that_points_elsewhere_is_not_its_own(text):
    assert view.target_of(FILM, text, "clyde") is None


# ---------------------------------------------------------------- what streams


def test_two_versions_give_one_link_whatever_their_order():
    a, b = film(), film(folder="The.Matrix.1999.2160p", file="uhd.mkv")
    c = film(folder="The.Matrix.1999.2160p.big", file="uhd.mkv")
    mount = on_mount(a, b) | on_mount(c, size=9)
    got = [view.streams(rows, mount).titles["movie:tmdb-603"].target for rows in ([a, b, c], [c, b, a], [b, c, a])]
    assert got == [("The.Matrix.1999.2160p.big", "uhd.mkv")] * 3


def test_a_numbered_copy_of_the_folder_is_found_and_two_are_for_review():
    row = film()
    one = {"The.Matrix.1999.1080p (2)": {"matrix.mkv": 1}, "The.Matrix.1999.1080p": {"other.mkv": 1}}
    assert view.streams([row], one).titles["movie:tmdb-603"].target[0].endswith(" (2)")
    two = view.streams([row], one | {"The.Matrix.1999.1080p (3)": {"matrix.mkv": 1}})
    assert not two.titles and "more than one folder" in two.review["The Matrix (1999)"]
    exact = film(exact="The.Matrix.1999.1080p (3)")
    assert view.streams([exact], one | {"The.Matrix.1999.1080p (3)": {"matrix.mkv": 1}}).titles


@pytest.mark.parametrize(("rows", "why"), [
    ([film(tmdb=None, imdb=None)], "no id"), ([film(), film(tmdb="604")], "contradict"),
    ([film(), film(imdb="tt9999999")], "contradict"), ([film(file="matrix.exe")], "video type"),
    ([Row("episode", "Lost", 2004, {"tmdb": "4607"}, None, 2, "a.mkv", ("f",))], "season or episode"),
])  # fmt: skip
def test_unclear_titles_are_listed_and_never_linked(rows, why):
    offer = view.streams(rows, on_mount(*rows))
    assert not offer.titles and len(offer.review) == 1 and why in next(iter(offer.review.values()))


def test_a_title_that_is_not_on_the_mount_or_still_being_fetched_gets_no_link():
    offer = view.streams([film(), episode(ready=False)], {})
    assert not offer.titles and offer.missing == 1 and offer.others.keys() == {"movie:tmdb-603", "tv:tmdb-4607:1:2"}


# ---------------------------------------------------------------- what is local


def titles(*rows):
    return view.streams(rows, on_mount(*rows)).titles.values()


@pytest.mark.parametrize("ids", [{"tmdb": "603"}, {"imdb": "tt0133093"}, {"tmdb": "603", "imdb": "tt0133093", "tvdb": "7"}])
def test_a_film_matches_by_any_id(ids):
    assert view.match(titles(film()), [local(**ids)]) == view.Matches({"movie:tmdb-603": ["/homeserver/data/a.mkv"]})


def test_never_by_name_and_never_across_kinds():
    assert view.match(titles(film()), [local(tvdb="1"), local(kind="episode", season=1, number=1, tmdb="603")]) == view.Matches()


def test_ids_that_contradict_are_a_conflict():
    assert view.match(titles(film()), [local(tmdb="603", imdb="tt7777777")]) == view.Matches(conflict={"movie:tmdb-603"})


def test_an_episode_matches_only_its_own_number():
    offer = titles(episode(1), episode(2), episode(2, season=2, file="lost.s02e02.mkv"))
    got = view.match(offer, [local("/homeserver/data/x.mkv", kind="episode", season=1, number=2, tmdb="4607")])
    assert got.files.keys() == {"tv:tmdb-4607:1:2"} and not got.maybe


@pytest.mark.parametrize(("name", "want"), [
    ("Lost - S01E01-E03.mkv", {1, 2, 3}), ("lost.s01e01e02.mkv", {1, 2}), ("lost.S01E01-03.mkv", {1}),
    ("lost.s02e01e02.mkv", set()), ("S01E05-E02.mkv", {5, 2}), ("s01e01.s01e04.mkv", {1, 4}), ("nothing.mkv", set()),
    ("Lost - S01E01 - E10 thing.mkv", {1}), ("S01E05 E2160.mkv", {5}), ("S01E05.E2160.mkv", {5}), ("S01E01-E99.mkv", {1}),
    ("S01E01-E02-E03.mkv", {1, 2, 3}), ("S01E01-E02-E05.mkv", {1, 2, 5}),
])  # fmt: skip
def test_episodes_in_a_file_name(name, want):
    assert {e for s, e in view.episodes(f"/homeserver/data/s01e09/{name}")[0] if s == 1} == want


STYLES = [
    ("Extend", "Lost - S01E01-02-03 - Pilot.mkv"), ("Duplicate", "Lost - S01E01 - S01E02 - S01E03 - Pilot.mkv"),
    ("Duplicate with dots", "Lost.S01E01.S01E02.S01E03.mkv"), ("Repeat", "Lost - S01E01E02E03 - Pilot.mkv"),
    ("Repeat with spaces", "Lost - S01 E01 E02 E03 - Pilot.mkv"), ("Scene", "Lost - S01E01-E02-E03 - Pilot.mkv"),
    ("Range", "Lost - S01E01-03 - Pilot.mkv"), ("Prefixed Range", "Lost - S01E01-E03 - Pilot.mkv"),
    ("Prefixed Range with spaces", "Lost - S01 E01- E03 - Pilot.mkv"), ("a range in full", "Lost.S01E01-S01E03.mkv"),
    ("Range with an x", "Lost - 1x01-03 - Pilot.mkv"), ("Prefixed Range with an x", "Lost - 1x01-x03 - Pilot.mkv"),
]  # fmt: skip


@pytest.mark.parametrize("name", [name for _, name in STYLES], ids=[style for style, _ in STYLES])
def test_every_way_sonarr_names_a_file_with_three_episodes_counts_for_the_three(name):
    """Plex lists the one file under each of its numbers."""
    got = view.match(titles(*(episode(n) for n in range(1, 5))), [number(n, name) for n in (1, 2, 3)])
    assert got.files.keys() == {f"tv:tmdb-4607:1:{n}" for n in (1, 2, 3)} and not got.maybe


@pytest.mark.parametrize(("name", "listed", "want"), [
    ("Lost.S01E01-03.mkv", (1, 3), {1, 3}),  # Extend with the episodes 1 and 3, not a range
    ("Lost.S01E01E03.mkv", (1, 3), {1, 3}), ("Lost.S01E01 - S01E03.mkv", (1, 3), {1, 3}),
    ("Lost.S01E01-03.mkv", (1,), {1}), ("Lost.S01E01-S01E03.mkv", (1,), {1, 2, 3}),
    ("Lost.S01E03-10 Things.mkv", (3,), {3}), ("Lost - S01E01 - E04 thing.mkv", (1,), {1}),  # a title
    ("Lost.S01E01-004.mkv", (1,), {1}), ("Lost - S01E01 - 004 - Pilot.mkv", (1,), {1}),  # an absolute number
    ("Lost.S01E01-2004.mkv", (1,), {1}), ("Lost.S01E01-1080p.mkv", (1,), {1}), ("Lost.S01E01-4k.mkv", (1,), {1}),
    ("Lost.2004.S01E01.720p.mkv", (1,), {1}),
])  # fmt: skip
def test_plexs_numbers_settle_what_a_name_leaves_open(name, listed, want):
    got = view.match(titles(*(episode(n) for n in range(1, 11))), [number(n, name) for n in listed])
    assert got.files.keys() == {f"tv:tmdb-4607:1:{n}" for n in want} and not got.maybe


@pytest.mark.parametrize("name", ["Lost.S01E01-2004.mkv", "Lost.S01E01-1080p.mkv", "Lost.S01E01-4k.mkv", "Lost.S01E05-005.mkv",
                                  "Lost.2004.S01E01.2160p.mkv", "Lost - S01E01 - 108 - 2004.mkv"])  # fmt: skip
def test_a_year_a_resolution_or_an_absolute_number_is_not_even_possible(name):
    named, possible = view.episodes(name)
    assert len(named) == 1 and not possible


def test_a_file_with_two_episodes_hides_both():
    item = local("/homeserver/data/Lost.S01E01-E02.mkv", kind="episode", season=1, number=1, tmdb="4607")
    got = view.match(titles(episode(1), episode(2), episode(3)), [item])
    assert got.files.keys() == {"tv:tmdb-4607:1:1", "tv:tmdb-4607:1:2"}


def test_each_file_of_an_episode_counts_only_for_the_episodes_it_names():
    got = view.match(titles(episode(1), episode(2)), [number(1, "Lost.S01E01-E02.mkv", "Lost.S01E01.mkv", "pilot.mkv")])
    assert got.files == {"tv:tmdb-4607:1:1": ["/homeserver/data/Lost.S01E01-E02.mkv", "/homeserver/data/Lost.S01E01.mkv",
                                              "/homeserver/data/pilot.mkv"],
                         "tv:tmdb-4607:1:2": ["/homeserver/data/Lost.S01E01-E02.mkv"]}  # fmt: skip


@pytest.mark.parametrize("item", [number(1, "Lost.S01E02.mkv"),
                                  number(1, "a.mkv", trashed=frozenset({"/homeserver/data/a.mkv"}))])  # fmt: skip
def test_a_file_that_contradicts_plex_or_is_in_its_trash_is_not_certain(item):
    got = view.match(titles(episode(1)), [item])
    assert not got.files and got.maybe.keys() == {"tv:tmdb-4607:1:1"}


# ---------------------------------------------------------------- the plan


def test_a_local_file_takes_the_link_away_and_its_loss_brings_it_back():
    offer = view.streams([film()], on_mount(film()))
    gone = make_plan(offer, {FILM: FILM_TEXT}, hidden={"movie:tmdb-603"})
    assert gone.remove == {FILM: FILM_TEXT} and not gone.add and gone.lost == {"movie:tmdb-603": {FILM}} and gone.linked == 0
    back = make_plan(offer)
    assert back.add == {FILM: FILM_TEXT} and back.gained == {"movie:tmdb-603": FILM} and back.linked == 1
    same = make_plan(offer, {FILM: FILM_TEXT}, on_mount(film()))
    assert not same.add and not same.remove


@pytest.mark.parametrize("state", ["frozen", "playing"])
def test_a_title_that_is_playing_or_unknown_stays_as_it_is(state):
    offer = view.streams([film()], on_mount(film()))
    out = make_plan(offer, {FILM: FILM_TEXT}, hidden={"movie:tmdb-603"}, **{state: {"movie:tmdb-603"}})
    assert not out.remove and out.linked == 1 and out.playing == (state == "playing")
    assert not make_plan(offer, **{state: {"movie:tmdb-603"}}).add


def test_a_better_version_repoints_the_link_and_does_not_count_as_lost():
    new = film(folder="The.Matrix.1999.2160p")
    out = make_plan(view.streams([new], on_mount(new)), {FILM: FILM_TEXT}, on_mount(new))
    assert out.add == {FILM: FILM_TEXT.replace("1080p", "2160p")} and not out.remove and not out.lost and out.linked == 1


CONFLICT = [film(), film(tmdb="604")]


@pytest.mark.parametrize("rows", [[film(ready=False)], [], CONFLICT, [film(file="other.mkv")]])
def test_a_link_stays_while_its_file_is_on_the_mount_whatever_the_list_says(rows):
    offer = view.streams(rows, on_mount(film()))
    out = make_plan(offer, {FILM: FILM_TEXT}, on_mount(film()))
    assert not offer.titles and not out.remove and not out.away and out.linked == 1


def test_a_title_whose_ids_contradict_the_local_ones_keeps_its_link_and_gets_no_new_one():
    offer = view.streams([film()], on_mount(film()))
    assert not make_plan(offer, {FILM: FILM_TEXT}, on_mount(film()), refused={"movie:tmdb-603"}).remove
    assert not make_plan(offer, {}, on_mount(film()), refused={"movie:tmdb-603"}).add


def test_a_link_goes_when_its_file_is_away_twice_in_a_row():
    first = make_plan(view.Streams(), {FILM: FILM_TEXT}, {"other": {}})
    assert not first.remove and first.away == {FILM: FILM_TEXT} and first.waiting == 1 and first.linked == 1
    second = make_plan(view.Streams(), {FILM: FILM_TEXT}, {"other": {}}, away=first.away)
    assert second.remove == {FILM: FILM_TEXT} and second.waiting == 0 and second.linked == 0
    assert make_plan(view.Streams(), {FILM: FILM_TEXT}, {"other": {}}, accept=True).remove
    assert not make_plan(view.Streams(), {FILM: FILM_TEXT}, {}, away={FILM: "another target"}).remove


def renumbered(file):
    """Return the link of episode 5, and what the app offers now that the same file is episode 6."""
    old, new = episode(5, file=file), episode(6, file=file)
    (link,) = view.streams([old], on_mount(old)).titles.values()
    return {link.path: view.link_text(link.path, link.target, "clyde")}, new


@pytest.mark.parametrize("linked", [False, True])
def test_a_renumbered_episode_keeps_only_its_new_link(linked):
    current, new = renumbered("lost.s01e05.mkv")
    offer = view.streams([new], on_mount(new))
    add = make_plan(offer).add
    out = make_plan(offer, current | (add if linked else {}), on_mount(new))
    assert out.remove == current and out.add == ({} if linked else add) and not out.lost and not out.gained and out.linked == 1


def test_the_old_link_of_a_renumbered_episode_stays_while_it_may_be_needed():
    current, new = renumbered("lost.s01e05.mkv")
    offer = view.streams([new], on_mount(new))
    key, old = "tv:tmdb-4607:1:6", "tv:tmdb-4607:1:5"
    assert not make_plan(offer, current, on_mount(new), frozen={key}).remove  # the new one is not made
    for playing in (key, old):
        out = make_plan(offer, current, on_mount(new), playing={playing})
        assert not out.remove and out.playing == 1
    both = view.streams([episode(5, file="lost.s01e05.mkv", ready=False), new], on_mount(new))
    assert not make_plan(both, current, on_mount(new)).remove  # the app still has the old number too
    current, new = renumbered("lost.s01e05e06.mkv")
    assert not make_plan(view.streams([new], on_mount(new)), current, on_mount(new)).remove  # the file has both
    other = Row("episode", "Else", 2004, {"tmdb": "9"}, 1, 6, new.file, new.folders)
    current, _ = renumbered(new.file)
    assert not make_plan(view.streams([other], on_mount(other)), current, on_mount(other)).remove  # another show


@pytest.mark.parametrize("name", ["Lost.1x05-06.mkv", "Lost.105.106.mkv"])
def test_a_name_without_readable_numbers_keeps_two_links_of_earlier_runs(name):
    current, new = renumbered(name)
    offer = view.streams([new], on_mount(new))
    add = make_plan(offer).add
    assert not make_plan(offer, current | add, on_mount(new)).remove  # the file may hold both episodes
    assert make_plan(offer, current, on_mount(new)).remove == current  # the number changed in this run


def test_a_dropped_title_with_a_local_file_still_loses_its_link():
    current = {FILM: FILM_TEXT}
    tracked = view.tracked(view.Streams(), current)
    assert view.match(tracked, [local(tmdb="603")]).files.keys() == {"movie:tmdb-603"}
    assert make_plan(view.Streams(), current, on_mount(film()), hidden={"movie:tmdb-603"}).remove == current


def test_a_better_id_moves_the_link_and_is_neither_a_loss_nor_a_gain():
    old = FILM.replace("tmdb-603", "imdb-tt0133093")
    offer = view.streams([film()], on_mount(film()))
    out = make_plan(offer, {old: FILM_TEXT}, on_mount(film()))
    assert out.add == {FILM: FILM_TEXT} and out.remove == {old: FILM_TEXT} and not out.lost and not out.gained
    assert make_plan(offer, {old: FILM_TEXT}, on_mount(film()), playing={"movie:imdb-tt0133093"}).playing == 1


def test_one_file_under_two_ids_is_counted_by_the_file():
    """Its link under the other id stays, so the stream is not lost."""
    other = FILM.replace("tmdb-603", "tmdb-9")
    offer = view.streams([film()], on_mount(film()))
    out = make_plan(offer, {FILM: FILM_TEXT, other: FILM_TEXT}, on_mount(film()))
    assert out.remove == {other: FILM_TEXT} and not out.lost and out.linked == 1


def test_a_file_that_keeps_a_link_under_another_listed_id_is_not_lost():
    rows = [film(), film(tmdb="9", imdb=None)]
    other = FILM.replace("tmdb-603", "tmdb-9")
    offer = view.streams(rows, on_mount(*rows))
    assert offer.titles.keys() == {"movie:tmdb-603", "movie:tmdb-9"}
    out = make_plan(offer, {FILM: FILM_TEXT, other: FILM_TEXT}, on_mount(*rows), hidden={"movie:tmdb-603"})
    assert out.remove == {FILM: FILM_TEXT} and not out.lost
    out = make_plan(offer, {other: FILM_TEXT}, on_mount(*rows))
    assert out.add == {FILM: FILM_TEXT} and not out.gained


def test_what_is_held_back_leaves_the_rest_of_the_plan():
    rows = [film(), episode()]
    out = make_plan(view.streams(rows, on_mount(*rows)), {FILM: FILM_TEXT}, on_mount(*rows), hidden={"movie:tmdb-603"})
    out.keep(["movie:tmdb-603"])
    assert not out.remove and not out.lost and out.add == {SHOW: SHOW_TEXT} and out.linked == 2
    out.put_off(["tv:tmdb-4607:1:2"])
    assert not out.add and out.linked == 1


@pytest.mark.parametrize("path", [FILM, FILM.rpartition("/")[0], "Movies"])
def test_a_foreign_file_with_the_name_blocks_the_link(path):
    out = make_plan(view.streams([film()], on_mount(film())), foreign={path})
    assert not out.add and out.blocked == 1


@pytest.mark.parametrize(("changed", "total", "mass"), [(25, 25, False), (26, 26, True), (26, 104, False), (26, 103, True)])
def test_what_a_mass_change_is(changed, total, mass):
    assert view.is_mass(changed, total) is mass


@pytest.mark.parametrize(("changed", "total", "most"), [(21, 22, True), (10, 10, True), (2, 2, False), (3, 5, True), (3, 6, False),
                                                        (26, 103, True)])  # fmt: skip
def test_most_of_a_small_view_is_a_mass_change_too(changed, total, most):
    assert view.is_most(changed, total) is most


# ---------------------------------------------------------------- the folder


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_the_view_refuses_a_system_without_directory_descriptors(tmp_path):
    with pytest.raises(view.ViewError, match="Linux"), view.Tree(str(tmp_path), "clyde"):
        pass


@pytest.fixture
def tree(tmp_path):
    release = tmp_path / "clyde" / "__all__" / "The.Matrix.1999.1080p"
    release.mkdir(parents=True)
    (release / "matrix.mkv").write_bytes(b"film")
    with view.Tree(str(tmp_path), "clyde") as t:
        yield t


@posix
def test_a_link_resolves_and_can_be_repointed_and_removed(tree, tmp_path):
    old = os.umask(0o077)  # as the service runs
    try:
        assert tree.read() == {} and not (tmp_path / "library").exists()  # a look makes nothing
        assert tree.add(FILM, FILM_TEXT)
    finally:
        os.umask(old)
    link = tmp_path / "library" / FILM
    assert link.read_bytes() == b"film" and os.readlink(link) == FILM_TEXT
    assert {p.stat().st_mode & 0o777 for p in (link.parent, link.parent.parent, tmp_path / "library")} == {0o755}
    assert tree.add(FILM, FILM_TEXT.replace("matrix.mkv", "b.mkv")) and os.listdir(link.parent) == [link.name]
    assert not tree.remove(FILM, FILM_TEXT) and link.is_symlink()  # it changed since it was read
    assert tree.remove(FILM, FILM_TEXT.replace("matrix.mkv", "b.mkv")) and not link.is_symlink()
    assert (tmp_path / "clyde/__all__/The.Matrix.1999.1080p/matrix.mkv").read_bytes() == b"film"


@posix
def test_an_emptied_folder_goes_in_the_next_run_and_only_when_it_is_the_views(tree, tmp_path):
    tree.add(SHOW, SHOW_TEXT)
    mine = tmp_path / "library" / "Movies" / "my own"
    mine.mkdir(parents=True)
    (tmp_path / "library" / "Movies").chmod(0o755)
    tree.read()
    tree.remove(SHOW, SHOW_TEXT)
    assert tree.prune() == [] and (tmp_path / "library" / SHOW).parent.is_dir()
    tree.read()
    assert tree.prune() == [SHOW.rpartition("/")[0], "TV Shows/Lost (2004) {tmdb-4607}"] and os.listdir(tmp_path / "library" / "TV Shows") == []
    assert mine.is_dir()


@posix
def test_the_two_folders_are_there_before_the_first_link(tree, tmp_path):
    tree.make()
    tree.make()
    assert sorted(os.listdir(tmp_path / "library")) == ["Movies", "TV Shows"] and tree.read() == {}


@posix
def test_what_lies_beside_the_two_folders_is_foreign_too(tree, tmp_path):
    tree.add(FILM, FILM_TEXT)
    (tmp_path / "library" / "Photos").mkdir()
    (tmp_path / "library" / "note.txt").write_text("mine")
    assert tree.read() == {FILM: FILM_TEXT} and tree.foreign == {"Photos", "note.txt"}


@posix
def test_foreign_files_folders_and_links_are_never_touched(tree, tmp_path):
    tree.add(FILM, FILM_TEXT)
    home = (tmp_path / "library" / FILM).parent
    (home / "note.txt").write_text("mine")
    (home / "abs.mkv").symlink_to("/etc/hostname")
    other = "Movies/Other {tmdb-1}/Other {tmdb-1}.mkv"
    (tmp_path / "library" / other).parent.mkdir()
    (tmp_path / "library" / other).write_text("a real file")
    assert tree.read() == {FILM: FILM_TEXT}
    assert tree.foreign == {FILM.rpartition("/")[0] + "/note.txt", FILM.rpartition("/")[0] + "/abs.mkv", other}
    text = FILM_TEXT
    assert not tree.add(other, text) and not tree.remove(other, text)
    tree.remove(FILM, FILM_TEXT)
    tree.read()
    tree.prune()
    assert sorted(os.listdir(home)) == ["abs.mkv", "note.txt"]
    assert (tmp_path / "library" / other).read_text() == "a real file"


@posix
@pytest.mark.parametrize("where", ["library", "library/Movies"])
def test_a_link_in_place_of_a_folder_of_the_view_stops_the_run(tree, tmp_path, where):
    outside = tmp_path / "outside"
    (outside / "Movies").mkdir(parents=True)
    (tmp_path / "library").mkdir(mode=0o755) if "/" in where else None
    (tmp_path / where).symlink_to(outside, target_is_directory=True)
    with pytest.raises(view.ViewError):
        tree.read()
    with pytest.raises(view.ViewError):
        tree.add(FILM, FILM_TEXT)
    assert os.listdir(outside) == ["Movies"] and os.listdir(outside / "Movies") == []


@posix
def test_a_title_folder_swapped_for_a_link_is_not_followed(tree, tmp_path):
    tree.add(FILM, FILM_TEXT)
    tree.read()
    home = (tmp_path / "library" / FILM).parent
    outside = tmp_path / "outside"
    home.rename(outside)
    home.symlink_to(outside, target_is_directory=True)
    assert not tree.remove(FILM, FILM_TEXT)
    with pytest.raises(view.ViewError):
        tree.add(FILM, FILM_TEXT)
    assert os.listdir(outside) == [FILM.rpartition("/")[2]]
    assert tree.read() == {} and tree.foreign == {FILM.rpartition("/")[0]}


@posix
@pytest.mark.parametrize("path", ["Movies/../../x {tmdb-1}/x.mkv", "../clyde/x", "Movies/x/x.mkv", "/etc/x"])
def test_a_path_out_of_the_view_is_refused(tree, path):
    for step in (tree.add, tree.remove):
        with pytest.raises(ValueError, match="not a link of the view"):
            step(path, FILM_TEXT)


@posix
def test_a_folder_others_can_write_to_is_refused(tree, tmp_path):
    (tmp_path / "library").mkdir()
    (tmp_path / "library").chmod(0o777)
    with pytest.raises(view.ViewError, match="only root can change"):
        tree.read()


@posix
def test_a_temporary_link_of_a_cut_off_run_goes_away(tree, tmp_path):
    tree.add(FILM, FILM_TEXT)
    left = (tmp_path / "library" / FILM).parent / view._TEMP
    left.symlink_to(FILM_TEXT)
    assert tree.read() == {FILM: FILM_TEXT} and not tree.foreign
    tree.prune()
    assert not left.is_symlink() and (tmp_path / "library" / FILM).is_symlink()
