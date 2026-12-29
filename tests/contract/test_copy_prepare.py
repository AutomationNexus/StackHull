"""Titles for the tag ``virtual-ready``: which ones get a streamed copy, that it is opened once, and what stops the work.

Radarr, Sonarr and the database of Mycelium are those of ``test_copy_tag``; Mycelium's own routes come from its stand-in.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from _links_helpers import LinkCtx
from fakes.mycelium import FakeMycelium
from test_copy_tag import OTHER, OURS, Box, _marked, _speaks
from test_virtual_library import POSIX
from test_virtual_library_mycelium import _folders

from stackhull.core import activity
from stackhull.core.checks import CheckContext
from stackhull.core.mountinfo import MountRecord, MountTable
from stackhull.lifecycle import add_budget, copy_prepare, copy_tag, hookctx, records, virtual_library as vl
from stackhull.storage import layout, virtual_probe

OLD, OLDER = "tt0000012", "tt0000013"  # films without a copy
NAME, SHOWS = "Old films", "Old shows"
SERIES = "tt0000022"
DAY, HOUR = 86400, 3600
GAP = copy_prepare.GAP_S  # the fixture sets it to 0
TOKENS = [f"fake-stream-token-{n}" for n in range(30)]


class Maintainerr:
    """Its collections and their members, as ``/api/collections`` and ``/api/collections/media`` of 3.33 give them."""

    def __init__(self):
        self.one = {"id": 4, "title": NAME, "type": "movie", "isActive": True}
        self.members, self.others, self.answer = [], [], None
        self.second = []  # the members of number 5, which is one of the others

    def handle(self, url):
        if self.answer is not None:
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer[0], [], self.answer[1]
        u = urlsplit(url)
        if u.path == "/api/collections":
            rows = [{"mediaCount": len(self.members), **self.one}, *self.others]
        else:
            assert u.path == "/api/collections/media"
            rows = {"4": self.members, "5": self.second}[parse_qs(u.query)["collectionId"][0]]
        return 200, [], json.dumps(rows).encode()


class Desk(Box):
    """A ``Box`` with two old films that have no copy, a collection that holds them, and the routes that open a copy."""

    def __init__(self, env, tmp_path):
        self.app = FakeMycelium(env.dir("mycelium"))
        self.app.set_user("admin", env.key("mycelium", "admin_password"))
        self.app.execute("DROP TABLE playability_state")
        super().__init__(env, tmp_path, env.dir("mycelium"))
        self.chooser, self.down = Maintainerr(), set()
        self.sizes, self.lengths, self.streams = {}, {}, {}  # token -> cached size, measured length, answer to an opening
        self.opened, self.sized = [], []
        self.meanwhile = lambda: None  # what happens during an opening
        self.film(12, OLD, "1:40:00", "Old One")
        self.film(13, OLDER, "1:30:00", "Older One")
        for n, tmdb, size in ((11, 110, 1), (12, 120, 9_000), (13, 130, 5_000)):
            self.radarr.items[n].update(tmdbId=tmdb, sizeOnDisk=size)
        self.app.add_title(120, OLD, "Old One")
        self.app.add_title(130, OLDER, "Older One")
        self.collect(120, 130)
        self.setting(virtual_library=True, virtual_ready_collection=NAME)

    def collect(self, *tmdb):
        self.chooser.members = [{"tmdbId": n, "tvdbId": None, "isManual": False, "ruleEvaluationFailed": False} for n in tmdb]

    def found(self, n, imdb, length=6000, season=None, episode=None):
        """Mycelium found a cached release: the title is in its list and on the share, and nobody opened it yet."""
        title = f"movies/{imdb}/{imdb}" if season is None else f"series/{imdb}/Season {season:02d}/x S{season:02d}E{episode:02d}"
        self.stream(n, title, imdb, None, season, episode)
        key = imdb if season is None else f"{imdb}:S{season:02d}E{episode:02d}"
        self.forget(key)
        token = f"fake-stream-token-{n}"
        self.change(n, token=token)
        self.sizes[token], self.lengths[token] = 5_000_000, (n, key, length)

    def mycelium(self, method, url, headers, body):
        u = urlsplit(url)
        for route, seen in (("/spore-nfs/size/", self.sized), ("/spore-stream/", self.opened)):
            if u.path.startswith(route):
                token = u.path.removeprefix(route)
                seen.append(token)
                if route == "/spore-nfs/size/":
                    return 200, [], json.dumps({"size": self.sizes[token]}).encode()
                assert method == "HEAD" and {k.lower(): v for k, v in headers.items()}["range"] == "bytes=0-0"
                self.meanwhile()
                if token in self.streams:
                    return self.streams[token]
                n, key, length = self.lengths[token]
                self.change(n, spore_tracks=_marked(length, "eng"))
                self.plays(key)
                return 200, [], b""
        return self.app.handle(method, f"{u.path}?{u.query}", headers, body)

    def transport(self, method, url, headers, body, timeout, *, limit=None):
        app = urlsplit(url).hostname
        if app in self.down:
            raise ConnectionRefusedError("connection refused")
        if app == "mycelium":
            return self.mycelium(method, url, headers, body)
        return self.chooser.handle(url) if app == "maintainerr" else getattr(self, app).handle(method, url, headers, body)

    @property
    def added(self):
        return [b["tmdb_id"] for b in self.app.added]

    @property
    def record(self):
        return json.loads((self.rt.paths.root / copy_prepare.STATE).read_text("utf-8"))

    @property
    def said(self):
        return [r.detail for r in activity.list_recent(self.rt.db, 50, action=copy_prepare.KIND)]

    @property
    def advice(self):
        rt = self.rt
        return copy_prepare.check_copy_prepare(CheckContext(rt.settings, rt.docker, rt.paths, 8080, None, db=rt.db))

    @property
    def quiet(self):
        """Nothing was added, asked about or opened at TorBox."""
        return not self.added and not self.opened and not self.sized

    def everything(self):
        """All that StackHull wrote where somebody can read it."""
        failed = [r.detail for r in activity.list_recent(self.rt.db, 200)]
        state = (self.rt.paths.root / copy_prepare.STATE)
        return "\n".join([*self.logs, json.dumps(failed), state.read_text("utf-8") if state.exists() else "", str(self.advice)])


@pytest.fixture
def desk(pilot, tmp_path, monkeypatch):
    apps = ("mycelium", "radarr", "sonarr", "maintainerr")
    b = Desk(pilot(*apps), tmp_path)
    for app in apps:
        records.set_desired_state(b.rt.db, app, "running")
    monkeypatch.setattr(hookctx, "_transport", b.transport)
    monkeypatch.setattr(copy_tag, "_clock", lambda: b.now)
    monkeypatch.setattr(add_budget, "_now", lambda: b.now)
    monkeypatch.setattr(copy_prepare, "GAP_S", 0)
    monkeypatch.setattr(vl, "_db_folder", lambda rt, source="clyde": str(b.db))
    monkeypatch.setattr(layout, "_only_root_writes", lambda st: True)
    monkeypatch.setattr(layout, "read_host_mount_table",
                        lambda: MountTable(tuple(MountRecord(p, "cifs", "x") for p in b.mounted)))  # fmt: skip
    if not POSIX:
        monkeypatch.setattr(layout, "virtual_root_path_problem", lambda path, owned: None)
        monkeypatch.setattr(virtual_probe, "problem", lambda path, lock: None)
        monkeypatch.setattr(virtual_probe, "folders", _folders)
    return b


# ---------------------------------------------------------------- the way of one title


def test_a_title_is_added_then_opened_once_then_the_tag_comes(desk):
    desk.collect(120)
    assert desk.run() is None
    assert desk.app.added == [{"tmdb_id": 120, "media_type": "movie", "title": "Old One"}] and desk.opened == []
    desk.found(5, OLD)
    desk.run()
    assert desk.opened == desk.sized == ["fake-stream-token-5"] and 12 not in desk.radarr.tagged()
    for _ in range(3):
        desk.run()
    assert 12 in desk.radarr.tagged() and len(desk.opened) == 1 and desk.added == [120]
    assert {"ok": True, "ready": ["Old One"], "left_out": []} in desk.said
    assert desk.advice.status == "ok" and "1 have a streamed copy that is ready (last: Old One)" in desk.advice.summary
    assert all(w[0] == "PUT" and w[1] == "movie/editor" for w in desk.radarr.writes)  # only the tag


def test_it_is_never_opened_again_also_when_the_tag_has_gone(desk):
    desk.collect(120)
    desk.found(5, OLD)
    for _ in range(4):
        desk.run()
    assert 12 in desk.radarr.tagged() and len(desk.opened) == 1
    desk.run(later=60 * DAY)  # the success is too old now
    for _ in range(3):
        desk.run()
    assert 12 not in desk.radarr.tagged() and len(desk.opened) == 1


def test_a_copy_that_is_there_already_is_opened_without_adding_the_title(desk):
    desk.found(5, OLD)
    desk.collect(120)
    desk.run()
    assert desk.added == [] and desk.opened == ["fake-stream-token-5"]


@pytest.mark.parametrize("off", [{"virtual_ready_collection": ""}, {"virtual_ready_tag": False}, {"virtual_library": False}])
def test_nothing_happens_unless_everything_is_on(desk, off):
    desk.setting(**off)
    desk.found(5, OLD)
    desk.run()
    assert desk.quiet and not (desk.rt.paths.root / copy_prepare.STATE).exists() and desk.said == []
    if off == {"virtual_ready_collection": ""}:
        assert desk.advice is None
    else:
        assert desk.advice.status == "warn" and "are prepared: " in desk.advice.summary


# ---------------------------------------------------------------- which titles


def test_the_largest_title_goes_first_and_the_day_has_a_limit(desk):
    desk.setting(virtual_ready_daily=1)
    for _ in range(3):
        desk.run()
    assert desk.added == [120]
    desk.found(5, OLD)
    for _ in range(3):
        desk.run()
    assert desk.added == [120]  # it is ready, and still counts for this day
    desk.run(later=DAY)
    desk.run()
    assert desk.added == [120, 130]


def test_a_title_with_the_tag_or_without_a_place_in_the_collection_is_left_alone(desk):
    desk.stream(5, f"movies/{OLD}/{OLD}", OLD, 6000)  # has all it needs, so it keeps the tag
    desk.radarr.items[12]["tags"] = [OTHER, OURS]
    desk.collect(120)
    ctx, new = LinkCtx(desk.rt), copy_prepare.Desk(desk.rt.paths, copy_prepare._load(desk.rt.paths, desk.now))
    assert copy_prepare._titles(ctx, [NAME], new, copy_tag.Copies()) == []
    desk.collect(130)
    assert [t.name for t in copy_prepare._titles(ctx, [NAME], new, copy_tag.Copies())] == ["Older One"]


FAULTY = {
    "no-such-collection": (lambda m: m.one.update(title="Other"), "no collection with the name"),
    "two-with-the-name": (lambda m: m.others.append({**m.one, "id": 5, "mediaCount": 0}), "more than one collection"),
    "switched-off": (lambda m: m.one.update(isActive=False), "is switched off"),
    "seasons": (lambda m: m.one.update(type="season"), "holds seasons or episodes"),
    "count-differs": (lambda m: m.one.update(mediaCount=3), "did not give all of it"),
    "no-count": (lambda m: m.one.update(mediaCount=None), "did not give all of it"),
    "an-empty-answer": (lambda m: setattr(m, "answer", (200, b"")), "no complete answer about its collections"),
    "an-error": (lambda m: setattr(m, "answer", (500, b"{}")), "no complete answer about its collections (HTTP 500)"),
    "not-a-list": (lambda m: setattr(m, "answer", (200, b'{"a": 1}')), "no complete answer about its collections"),
}


@pytest.mark.parametrize("fault", FAULTY)
def test_a_collection_that_cannot_be_read_for_sure_prepares_nothing(desk, fault):
    change, text = FAULTY[fault]
    change(desk.chooser)
    desk.found(5, OLD)
    assert desk.run() is None
    assert desk.quiet and desk.advice.status == "warn" and text in desk.advice.summary
    desk.run()
    assert len(desk.said) == 1 and text in desk.said[0]["error"]  # one row, not one an hour


def test_a_member_whose_rules_failed_is_left_out_unless_a_person_put_it_there(desk):
    for row in desk.chooser.members:
        row["ruleEvaluationFailed"] = True
    desk.chooser.members[1]["isManual"] = True
    desk.run()
    assert desk.added == [130]


def test_a_started_title_goes_on_when_its_rules_failed_later(desk):
    desk.collect(120)
    desk.run()
    assert desk.added == [120]
    desk.chooser.members[0]["ruleEvaluationFailed"] = True
    desk.run()
    assert desk.record["titles"][f"radarr:{OLD}"]["step"] == "busy"
    desk.found(5, OLD)
    desk.run()
    assert desk.opened == [TOKENS[5]]


@pytest.mark.parametrize("left", ["", NAME])
def test_names_taken_out_while_a_run_begins_drop_no_started_title(both, monkeypatch, left):
    both.run()
    assert both.added == [120, 220, 130]
    load = copy_prepare._load

    def meanwhile(*args):
        both.setting(virtual_ready_collection=left)
        return load(*args)

    monkeypatch.setattr(copy_prepare, "_load", meanwhile)
    both.run()
    assert [e["step"] for e in both.record["titles"].values()] == ["busy"] * 3


@pytest.mark.parametrize("app", ["mycelium", "maintainerr", "radarr"])
@pytest.mark.parametrize("how", ["no-answer", "stopped"])
def test_when_a_service_is_away_nothing_is_added_or_opened(desk, app, how):
    desk.found(5, OLD)
    if how == "stopped":
        records.set_desired_state(desk.rt.db, app, "stopped")
    desk.down.add(app)
    assert desk.run() is None
    assert desk.quiet
    desk.down.clear()
    records.set_desired_state(desk.rt.db, app, "running")
    desk.run()
    assert desk.opened == ["fake-stream-token-5"]  # an app that was away costs an hour, not a day


def test_when_the_share_is_away_nothing_is_added_or_opened(desk):
    desk.found(5, OLD)
    desk.mounted = []
    desk.run()
    assert desk.quiet


# ---------------------------------------------------------------- series


def _series(desk):
    """Sonarr has a series of two episodes that Mycelium does not have; return it as a member of a collection."""
    desk.sonarr.items[22].update(title="Old Show", tvdbId=2200, tmdbId=220, statistics={"sizeOnDisk": 5})
    desk.sonarr.files[22] = [{"id": 201, "mediaInfo": {"runTime": "40:00"}}, {"id": 202, "mediaInfo": {"runTime": "41:00"}}]
    desk.sonarr.episodes[22] = [desk.episode(1, 1, 201), desk.episode(1, 2, 202)]
    desk.app.add_title(220, SERIES, "Old Show", [(1, "2020-01-01", 2)])
    return {"tmdbId": 220, "tvdbId": 2200, "isManual": False, "ruleEvaluationFailed": False}


@pytest.fixture
def show(desk):
    """The collection holds that series."""
    desk.chooser.one.update(type="show")
    desk.chooser.members = [_series(desk)]
    return desk


def test_a_series_is_opened_only_when_all_of_it_is_there(show):
    show.run()
    assert show.app.added == [{"tmdb_id": 220, "media_type": "tv", "title": "Old Show", "monitor_mode": "all"}]
    show.found(6, "tt0000022", 2400, 1, 1)
    show.run()
    assert show.opened == []  # one episode is still missing
    show.found(7, "tt0000022", 2460, 1, 2)
    for _ in range(4):
        show.run()
    assert show.opened == ["fake-stream-token-6", "fake-stream-token-7"] and 22 in show.sonarr.tagged(), "\n".join(show.logs[-30:])


@pytest.mark.parametrize(("date", "good"), [("2020-01-01T00:00:00Z", False), ("2099-01-01T00:00:00Z", True), (None, True)])
def test_a_series_with_a_broadcast_episode_that_is_missing_is_left_out(show, date, good):
    show.sonarr.episodes[22].append({**show.episode(1, 3, 0), "airDateUtc": date})
    show.run()
    assert (show.added == [220]) is good
    if not good:
        assert "an episode that was broadcast has no local file (1)" in show.advice.summary


def test_a_series_with_a_special_or_a_double_episode_is_left_out(show):
    show.sonarr.episodes[22].append(show.episode(0, 1, 202))
    show.run()
    assert show.quiet and "more than one episode" in show.advice.summary


# ---------------------------------------------------------------- films and series


@pytest.fixture
def both(desk):
    """Two collections are named: the one with the two films, and one with a series that is larger than both."""
    desk.chooser.second = [_series(desk)]
    desk.sonarr.items[22]["statistics"] = {"sizeOnDisk": 90_000}
    desk.chooser.others = [{"id": 5, "title": SHOWS, "type": "show", "isActive": True, "mediaCount": 1}]
    desk.setting(virtual_ready_collection=f"{NAME}\n{SHOWS}")
    return desk


def _copies(desk):
    """Every title has a copy that was never opened; the numbers are those of the tokens."""
    desk.found(5, OLD)
    desk.found(6, OLDER)
    desk.found(7, SERIES, 2400, 1, 1)
    desk.found(8, SERIES, 2460, 1, 2)


def test_films_and_series_take_turns_and_share_the_number_of_a_day(both):
    both.setting(virtual_ready_daily=2)
    both.run()
    assert both.added == [120, 220]
    for _ in range(3):
        both.run()
    assert both.added == [120, 220]
    assert "titles of the collections Old films and Old shows: 0 have" in both.advice.summary


def test_with_one_title_a_day_the_kind_that_waited_goes_first(both):
    both.setting(virtual_ready_daily=1)
    _copies(both)
    days = []
    for _ in range(3):
        both.run()
        days.append(list(both.opened))
        both.run(later=DAY)
    assert days == [[TOKENS[5]], [TOKENS[5], TOKENS[7], TOKENS[8]], [TOKENS[5], TOKENS[7], TOKENS[8], TOKENS[6]]]


def test_one_kind_gets_all_places_when_the_other_has_nothing_to_do(both):
    both.setting(virtual_ready_daily=2)
    both.chooser.second = []
    both.chooser.others[0].update(mediaCount=0)
    both.run()
    assert both.added == [120, 130]


def test_started_films_do_not_wait_for_a_long_series(both):
    both.run()
    assert both.added == [120, 220, 130]
    _copies(both)
    both.run()
    assert both.opened == [TOKENS[n] for n in (5, 6, 7, 8)]


def test_the_hour_is_shared_by_films_and_series(both):
    _copies(both)
    both.app.quota_answer = (200, b'{"count": 26}')
    both.run()
    assert both.opened == [TOKENS[5], TOKENS[7]]  # two places each, and not 30 for each kind


def test_a_rate_limit_with_a_film_stops_the_series_too(both):
    _copies(both)
    both.streams[TOKENS[5]] = (429, [], b"")
    both.run()
    for _ in range(22):
        both.run()
    assert both.opened == [TOKENS[5]]


UNREADABLE = {
    "no-second-collection": (lambda d: d.chooser.others.clear(), "no collection with the name Old shows"),
    "two-with-that-name": (lambda d: d.chooser.others.append({**d.chooser.others[0], "id": 6}), "more than one collection"),
    "switched-off": (lambda d: d.chooser.others[0].update(isActive=False), "Old shows is switched off"),
    "episodes": (lambda d: d.chooser.others[0].update(type="episode"), "Old shows holds seasons or episodes"),
    "both-films": (lambda d: d.chooser.others[0].update(type="movie"), "Old films and Old shows both hold films"),
    "not-all-of-it": (lambda d: d.chooser.others[0].update(mediaCount=2), "did not give all of it"),
    "the-first-one-is-gone": (lambda d: d.chooser.one.update(title="Other"), "no collection with the name Old films"),
    "sonarr-away": (lambda d: d.down.add("sonarr"), "nothing was asked of Mycelium"),
    "sonarr-stopped": (lambda d: records.set_desired_state(d.rt.db, "sonarr", "stopped"), "it is stopped"),
    "radarr-away": (lambda d: d.down.add("radarr"), "nothing was asked of Mycelium"),
}


@pytest.mark.parametrize("fault", UNREADABLE)
def test_when_one_kind_cannot_be_read_nothing_starts_and_no_title_is_dropped(both, fault):
    both.collect(120)
    both.run()
    assert both.added == [120, 220]
    before = both.record["titles"]
    both.collect(120, 130)
    _copies(both)
    change, text = UNREADABLE[fault]
    one, others = dict(both.chooser.one), [dict(c) for c in both.chooser.others]
    change(both)
    for _ in range(3):
        both.run()
    assert both.opened == [] and both.added == [120, 220] and both.record["until"] == 0
    assert {k: e["step"] for k, e in both.record["titles"].items()} == {k: "busy" for k in before} and len(before) == 2
    assert text in both.advice.summary
    both.chooser.one, both.chooser.others = one, others
    both.down.clear()
    records.set_desired_state(both.rt.db, "sonarr", "running")
    both.run()
    assert {TOKENS[5], TOKENS[7], TOKENS[8]} <= {*both.opened}


def test_a_title_that_left_one_collection_changes_nothing_for_the_other(both):
    both.run()
    both.collect(130)
    both.run()
    steps = {k: e["step"] for k, e in both.record["titles"].items()}
    assert steps == {f"radarr:{OLD}": "left", f"radarr:{OLDER}": "busy", f"sonarr:{SERIES}": "busy"}


@pytest.mark.parametrize("name", ["Old, but good; films | 4K / HD & more", "Old\u2028films", "Old\u0085films"])
def test_one_name_is_never_split_at_a_character_it_may_have(desk, name):
    desk.chooser.one.update(title=name)
    desk.setting(virtual_ready_collection=name)
    desk.run()
    assert desk.added == [120, 130]


# ---------------------------------------------------------------- the language


def test_the_original_language_passes_as_it_does_for_the_tag(desk):
    film = desk.radarr.items[12]
    _speaks(film, film["movieFile"], "Bengali", "ben")
    desk.collect(120)
    desk.found(5, OLD)
    desk.streams["fake-stream-token-5"] = (200, [], b"")
    desk.run()
    desk.change(5, spore_tracks=_marked(6000, "ben"))
    desk.plays(OLD)
    for _ in range(3):
        desk.run()
    assert desk.said[0]["ready"] == ["Old One"] and 12 in desk.radarr.tagged()


def test_a_copy_without_the_dub_of_the_file_is_left_out_as_it_is_for_the_tag(desk):
    film = desk.radarr.items[12]
    _speaks(film, film["movieFile"], "Japanese", "jpn/eng")
    desk.collect(120)
    desk.found(5, OLD)
    desk.change(5, spore_tracks=_marked(6000, "jpn"))  # measured before, but the note that it plays is gone
    for _ in range(3):
        desk.run()
    assert desk.quiet and desk.radarr.tagged() == {11}  # not opened for nothing
    assert f"{copy_tag.FOREIGN} (1)" in desk.advice.summary


# ---------------------------------------------------------------- TorBox


@pytest.mark.parametrize(("count", "adds"), [(29, 1), (30, 0), (45, 0)])
def test_nothing_is_added_once_torbox_took_thirty_in_the_last_hour(desk, count, adds):
    desk.app.quota_answer = (200, json.dumps({"count": count}).encode())
    desk.run(later=60)
    desk.run(later=60)
    assert len(desk.added) == adds and any("it stops at 30 an hour" in line for line in desk.logs)
    assert desk.advice.status == "ok"  # that is no fault


def test_a_copy_that_torbox_no_longer_has_cached_is_not_opened(desk):
    desk.collect(120)
    desk.found(5, OLD)
    desk.sizes["fake-stream-token-5"] = 0
    for _ in range(copy_prepare.LOOKS + 3):
        desk.run()
    assert desk.opened == [] and desk.record["titles"][f"radarr:{OLD}"]["step"] == "left"


STOPS = {
    "a-429-on-the-count": lambda d: setattr(d.app, "quota_answer", (429, b"")),
    "a-count-that-is-no-number": lambda d: setattr(d.app, "quota_answer", (200, b'{"count": "7"}')),
    "a-count-that-is-no-json": lambda d: setattr(d.app, "quota_answer", (200, b"<html>")),
    "a-refused-sign-in": lambda d: d.app.set_user("admin", "another-password"),
    "an-add-that-fails": lambda d: d.app.add_answers.append((500, b"")),
    "an-add-with-a-429": lambda d: d.app.add_answers.append((429, b"")),
    "an-add-without-an-answer": lambda d: d.app.add_answers.append(ConnectionResetError("reset")),
    "a-rate-limit-of-torbox": lambda d: d.app.execute(
        "INSERT INTO playability_state (content_key, last_fail_reason, updated_at) VALUES ('x', 'TB_429', datetime('now'))"),
    "a-switch-inside-mycelium": lambda d: d.app.set(CATBOX_LAZY_ADD="false"),
}  # fmt: skip


@pytest.mark.parametrize("fault", STOPS)
def test_a_rate_limit_or_an_answer_not_understood_stops_everything_for_a_day(desk, fault):
    STOPS[fault](desk)
    assert desk.run() is None
    assert desk.record["until"] == desk.now - HOUR + DAY and desk.advice.status == "warn"
    assert "Paused until" in desk.advice.summary and len(desk.said) == 1
    desk.app.quota_answer = (200, b'{"count": 0}')
    desk.app.set_user("admin", desk.rt.secrets.get("mycelium.admin_password").reveal())
    desk.app.execute("DELETE FROM settings WHERE key LIKE 'CATBOX%'")
    desk.app.execute("DELETE FROM playability_state WHERE content_key = 'x'")
    calls = len(desk.app.calls)
    for _ in range(22):
        desk.run()
    assert len(desk.app.calls) == calls  # not one question in that time
    desk.run()
    desk.run()
    assert len(desk.app.calls) > calls


@pytest.mark.parametrize(("asked", "waits"), [("172800", 2 * DAY), ("30", DAY), ("99999999", 30 * DAY), ("soon", DAY)])
def test_a_retry_after_on_a_route_of_the_api_is_honoured_too(desk, asked, waits):
    real = desk.app.handle
    desk.app.handle = lambda method, path, *rest: (
        (429, [("Retry-After", asked)], b"") if path.startswith("/ui/api/torbox-quota") else real(method, path, *rest))
    desk.run(later=0)
    assert desk.record["until"] == desk.now + waits and add_budget.paused(desk.rt.paths)


@pytest.mark.parametrize(("asked", "waits"), [("172800", 2 * DAY), ("30", DAY), ("99999999", 30 * DAY), ("soon", DAY)])
def test_a_retry_after_is_honoured(desk, asked, waits):
    desk.found(5, OLD)
    desk.streams["fake-stream-token-5"] = (429, [("Retry-After", asked)], b"")
    desk.run()
    assert desk.record["until"] == desk.now - HOUR + waits
    gate = json.loads((desk.rt.paths.root / add_budget.STATE).read_text("utf-8"))
    assert gate["until"] > desk.now - HOUR  # the lists wait too


def test_a_title_without_a_stream_is_not_tried_again_for_ninety_days(desk):
    desk.collect(120)
    desk.found(5, OLD)
    desk.streams["fake-stream-token-5"] = (404, [], b"")
    desk.run()
    assert desk.said[0]["left_out"] == ["Old One: Mycelium found no stream for it"]
    desk.now += 88 * DAY
    desk.run()
    assert len(desk.opened) == 1
    desk.now += 3 * DAY
    desk.run()
    assert len(desk.opened) == 2


def test_a_title_that_mycelium_finds_nothing_for_is_given_up(desk):
    desk.collect(120)
    for _ in range(copy_prepare.LOOKS + 3):
        desk.run()
    assert desk.added == [120] and desk.said[0]["left_out"] == [f"Old One: {copy_prepare.NO_COPY}"]


def test_an_opening_is_written_down_before_it_starts_so_a_crash_does_not_repeat_it(desk, monkeypatch):
    desk.collect(120)
    desk.found(5, OLD)
    noted = []

    def lost(method, url, *rest, **kw):
        if "/spore-stream/" in url:
            noted.append(desk.record["titles"][f"radarr:{OLD}"]["opened"])
            raise ConnectionResetError
        return desk.transport(method, url, *rest, **kw)

    monkeypatch.setattr(hookctx, "_transport", lost)
    desk.run(later=2 * DAY)
    for _ in range(3):
        desk.run()
    assert noted == [[OLD]] and len(desk.sized) == 1


@pytest.mark.parametrize("text", ["{", "[]", '{"titles": {"a": {}}}', '{"titles": {}, "until": "x", "why": ""}'])
def test_with_a_damaged_record_nothing_is_opened_and_the_doctor_says_so(desk, text):
    desk.found(5, OLD)
    (desk.rt.paths.root / copy_prepare.STATE).write_text(text, "utf-8")
    assert desk.run() is None
    assert desk.quiet and desk.advice.status == "warn" and "damaged" in desk.advice.summary
    assert (desk.rt.paths.root / copy_prepare.STATE).read_text("utf-8") == text


# ---------------------------------------------------------------- a run that is under way


TB_429 = "INSERT INTO playability_state (content_key, last_fail_reason, updated_at) VALUES ('x', 'TB_429', datetime('now'))"


@pytest.fixture
def two(desk):
    """Both films have a copy that is there and was never opened."""
    desk.found(5, OLD)
    desk.found(6, OLDER)
    return desk


@pytest.mark.parametrize(("count", "opened"), [(28, 1), (29, 0)])
def test_an_opening_needs_two_places_below_the_limit(two, count, opened):
    two.app.quota_answer = (200, json.dumps({"count": count}).encode())
    two.run()
    assert len(two.opened) == opened and any("it stops at 30 an hour" in line for line in two.logs)


def test_a_run_opens_eight_copies_with_a_pause_between_them(show, monkeypatch):
    seen = []
    monkeypatch.setattr(copy_prepare, "GAP_S", GAP)
    monkeypatch.setattr(copy_prepare, "time", SimpleNamespace(sleep=seen.append))
    show.meanwhile = lambda: seen.append("open")
    show.sonarr.files[22] = [{"id": 200 + n, "mediaInfo": {"runTime": f"40:{n:02d}"}} for n in range(1, 11)]
    show.sonarr.episodes[22] = [show.episode(1, n, 200 + n) for n in range(1, 11)]
    for n in range(1, 11):
        show.found(10 + n, "tt0000022", 2400 + n, 1, n)
    show.run()
    assert seen == ["open", *[GAP, "open"] * 7] and 7 * GAP > 25  # Mycelium refuses eight within 25 seconds
    show.run()
    assert show.opened == TOKENS[11:21]


def test_nothing_starts_while_another_run_holds_the_gate(desk, monkeypatch):
    real = add_budget.turn
    monkeypatch.setattr(add_budget, "turn", lambda paths, owner, wait=0: real(paths, owner))  # do not wait here
    desk.found(5, OLD)
    with real(desk.rt.paths, "another run"):
        desk.run()
    assert desk.opened == desk.added == []
    desk.run()
    assert desk.opened == [TOKENS[5]] and desk.added == [130]


def test_a_rate_limit_reaches_the_run_that_holds_the_gate(desk, monkeypatch):
    real = add_budget.turn
    monkeypatch.setattr(add_budget, "turn", lambda paths, owner, wait=0: real(paths, owner))
    desk.app.add_answers.append((429, b""))
    with real(desk.rt.paths, "another run") as gate:
        monkeypatch.setattr(copy_prepare.Desk, "ask", lambda *a: "")  # the other run came after this one had its place
        desk.run(later=0)
        assert "429" in gate.ask(1, lambda: {"count": 0})


def test_a_title_that_left_the_collection_is_given_up(desk):
    desk.collect(120)
    desk.run()
    desk.found(5, OLD)
    desk.collect()
    desk.run()
    assert desk.record["titles"][f"radarr:{OLD}"]["step"] == "left" and desk.opened == []
    assert desk.said[0]["left_out"] == ["Old One: it is no longer in the collection"]


def test_nothing_is_prepared_when_the_record_of_the_tags_could_not_be_written(desk, monkeypatch):
    real, failed = copy_tag._save, []

    def full(rt, state):
        if not failed:
            failed.append(1)
            raise OSError(28, "No space left on device")
        real(rt, state)

    monkeypatch.setattr(copy_tag, "_save", full)
    desk.found(5, OLD)
    assert desk.run() is None
    assert failed and desk.quiet and not (desk.rt.paths.root / copy_prepare.STATE).exists()


def test_a_rate_limit_during_an_opening_stops_the_next_one(two):
    two.meanwhile = lambda: two.app.execute(TB_429)
    two.run(later=0)
    assert len(two.opened) == 1 and two.record["until"] == two.now + DAY and add_budget.paused(two.rt.paths)


def test_a_rate_limit_during_an_opening_stops_the_next_add(desk):
    desk.found(5, OLD)
    desk.meanwhile = lambda: desk.app.execute(TB_429)
    desk.run()
    assert len(desk.opened) == 1 and desk.added == [] and desk.record["until"] == desk.now - HOUR + DAY


@pytest.mark.parametrize("change", [{"virtual_ready_collection": ""}, {"virtual_ready_tag": False}, {"virtual_library": False}])
@pytest.mark.parametrize("other", ["opening", "add"])
def test_switching_it_off_stops_a_run_before_the_next_title(desk, change, other):
    desk.found(5, OLD)
    if other == "opening":
        desk.found(6, OLDER)
    desk.meanwhile = lambda: desk.setting(**change)
    desk.run()
    assert desk.opened == [TOKENS[5]] and desk.added == [] and not desk.record["until"]


def test_nothing_is_prepared_while_a_plex_library_reads_the_mount_itself(two):
    record = two.rt.paths.root / vl.STATE
    record.write_text('{"direct": true}', "utf-8")
    two.run()
    assert two.quiet and two.advice.status == "warn" and "still reads the streaming mount itself" in two.advice.summary
    record.write_text('{"direct": false}', "utf-8")
    two.run()
    assert len(two.opened) == 2


def test_a_refused_connection_opened_nothing_so_the_title_goes_on_an_hour_later(desk, monkeypatch):
    desk.collect(120)
    desk.found(5, OLD)

    def restarting(method, url, *rest, **kw):
        if "/spore-stream/" in url:
            raise ConnectionRefusedError("connection refused")
        return desk.transport(method, url, *rest, **kw)

    with monkeypatch.context() as m:
        m.setattr(hookctx, "_transport", restarting)
        desk.run()
    entry = desk.record["titles"][f"radarr:{OLD}"]
    assert (entry["step"], entry["opened"], desk.record["until"]) == ("busy", [], 0)
    assert "Mycelium does not answer" in desk.advice.summary
    for _ in range(4):
        desk.run()
    assert desk.opened == [TOKENS[5]] and 12 in desk.radarr.tagged()


def test_an_add_that_was_refused_costs_no_place_of_the_day(desk, monkeypatch):
    desk.setting(virtual_ready_daily=1)

    def restarting(method, url, *rest, **kw):
        if method == "POST" and urlsplit(url).path == "/ui/api/discover/add":
            raise ConnectionRefusedError("connection refused")
        return desk.transport(method, url, *rest, **kw)

    with monkeypatch.context() as m:
        m.setattr(hookctx, "_transport", restarting)
        desk.run()
    assert (desk.record["titles"], desk.record["until"], desk.added) == ({}, 0, [])
    assert "Mycelium does not answer" in desk.advice.summary
    desk.run()
    assert desk.added == [120]


def test_an_add_that_timed_out_may_have_arrived_so_it_counts(desk):
    desk.setting(virtual_ready_daily=1)
    desk.app.add_answers.append(TimeoutError("timed out"))
    desk.run(later=0)
    assert desk.record["titles"][f"radarr:{OLD}"]["step"] == "busy" and desk.record["until"] == desk.now + DAY


def test_a_refused_count_between_two_openings_is_tried_again_an_hour_later(two, monkeypatch):
    def restarting(method, url, *rest, **kw):
        if two.opened and urlsplit(url).path == "/ui/api/torbox-quota":
            raise ConnectionRefusedError("connection refused")
        return two.transport(method, url, *rest, **kw)

    with monkeypatch.context() as m:
        m.setattr(hookctx, "_transport", restarting)
        two.run()
    assert two.opened == [TOKENS[5]] and two.record["until"] == 0
    assert "Mycelium does not answer" in two.advice.summary
    two.run()
    assert two.opened == [TOKENS[5], TOKENS[6]]


@pytest.fixture
def shows(show):
    """A second, smaller series in the collection."""
    show.sonarr.items[23] = {**show.sonarr.items[22], "id": 23, "title": "Small Show", "tvdbId": 2300, "tmdbId": 230,
                             "imdbId": "tt0000023", "statistics": {"sizeOnDisk": 3}}  # fmt: skip
    show.sonarr.files[23] = [{"id": 301, "mediaInfo": {"runTime": "40:00"}}]
    show.sonarr.episodes[23] = [show.episode(1, 1, 301)]
    show.chooser.members.append({"tmdbId": 230, "tvdbId": 2300, "isManual": False, "ruleEvaluationFailed": False})
    show.app.add_title(230, "tt0000023", "Small Show", [(1, "2020-01-01", 1)])
    return show


@pytest.mark.parametrize("whole_app", [False, True])
def test_a_series_that_cannot_be_read_waits_a_week_and_the_next_one_goes_on(shows, monkeypatch, whole_app):
    broken = [False]

    def answer(method, url, *rest, **kw):
        if urlsplit(url).hostname == "sonarr" and "seriesId=22" in url:
            broken[0] = True
            return 500, [], b"{}"
        if whole_app and broken[0] and urlsplit(url).hostname == "sonarr":
            raise TimeoutError
        return shows.transport(method, url, *rest, **kw)

    with monkeypatch.context() as m:
        m.setattr(hookctx, "_transport", answer)
        shows.run()
    if whole_app:
        assert shows.quiet and shows.record["titles"] == {} and shows.record["problem"]
        return
    assert shows.added == [230] and "HTTP 500" in shows.record["titles"]["sonarr:tt0000022"]["why"]
    shows.run(later=6 * DAY)
    assert shows.added == [230]
    shows.run(later=DAY)
    shows.run()
    assert shows.added == [230, 220]


# ---------------------------------------------------------------- secrets


@pytest.mark.parametrize("answer", [(200, [], b""), (302, [("Location", "https://cdn.example.com/x?key=fake-link-key")], b""),
                                    (404, [], b""), (429, [], b""), (500, [], b"fake-link-key"), "reset"])  # fmt: skip
def test_no_token_and_no_link_is_written_anywhere(desk, answer, monkeypatch):
    desk.found(5, OLD)
    if answer == "reset":
        def lost(method, url, *rest, real=desk.transport, **kw):
            if "/spore-stream/" in url:
                raise ConnectionResetError(f"reset by {url}")
            return real(method, url, *rest, **kw)

        monkeypatch.setattr(hookctx, "_transport", lost)
    else:
        desk.streams["fake-stream-token-5"] = answer
    desk.run()
    desk.run()
    written = desk.everything()
    assert "Old One" in written and "fake-stream-token" not in written and "fake-link-key" not in written


def test_the_gate_lets_no_more_through_than_its_own_limit(tmp_path):
    with add_budget.turn(SimpleNamespace(root=tmp_path, locks=tmp_path), "x") as gate:
        assert gate.ask(41, lambda: {"count": 0}, 100) != ""
        assert gate.ask(31, lambda: {"count": 0}, 30) != "" and gate.ask(30, lambda: {"count": 0}, 30) == ""
        assert gate.ask(10, lambda: {"count": 0}) == ""  # the lists still have theirs
