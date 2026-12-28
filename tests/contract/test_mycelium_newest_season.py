"""New series from the MDBList lists with their newest season: what is sent, what the gate stops, and who owns a series."""

from __future__ import annotations

import json
from urllib.parse import urlsplit

import pytest
from _links_helpers import LinkCtx
from fakes.mycelium import FakeMycelium

from stackhull.core import activity
from stackhull.core.checks import CheckContext
from stackhull.lifecycle import add_budget, hookctx, list_newest, list_sync, records
from stackhull.updates.release_notes import NotesError

SYNC, ADD = "/ui/api/mdblist/sync", "/ui/api/discover/add"
MDB_KEY = "fake-mdblist-key-1"
SHOW, FILM, OTHER, THIRD = "tt0000101", "tt0000201", "tt0000102", "tt0000103"
LONG = [(0, "2019-01-01", 3), (1, "2020-01-01", 8), (2, "2023-01-01", 8), (3, "2026-10-01", 10)]


@pytest.fixture
def box(pilot, monkeypatch):
    """Mycelium with a list of one series of three seasons and one film; both settings are on and time stands still."""
    env = pilot("mycelium")
    env.app = FakeMycelium(env.dir("mycelium"))
    env.app.set_user("admin", env.key("mycelium", "admin_password"))
    env.app.set_lists(MDB_KEY, "11")
    env.app.add_title(101, SHOW, "Long Show", LONG)
    env.app.add_title(201, FILM, "Some Film")
    env.day, env.now, env.logs, env.asked = "2027-01-01", 1_800_000_000.0, [], []
    env.lists = {"11": {"movies": [item(201, FILM, "Some Film")], "shows": [item(101, SHOW, "Long Show")]}}

    env.down = False

    def transport(method, url, headers, body, timeout):
        if env.down:
            raise ConnectionRefusedError("connection refused")
        parts = urlsplit(url)
        return env.app.handle(method, f"{parts.path}?{parts.query}", headers, body)

    def read(request, **_kw):
        env.asked.append(request.full_url)
        answer = env.lists[request.full_url.split("/lists/")[1].split("/")[0]]
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, bytes) else json.dumps(answer).encode()

    monkeypatch.setattr(hookctx, "_transport", transport)
    monkeypatch.setattr(list_newest, "_read", read)
    monkeypatch.setattr(list_sync, "_today", lambda: env.day)
    monkeypatch.setattr(list_newest, "_now", lambda: env.now)
    monkeypatch.setattr(add_budget, "_now", lambda: env.now)
    records.set_desired_state(env.rt.db, "mycelium", "running")
    switch(env, list_sync=True, list_newest_season=True)
    return env


def item(tmdb, imdb, title):
    return {"id": tmdb, "imdb_id": imdb, "title": title}


def switch(env, **settings):
    rec = records.get_app(env.rt.db, "mycelium")
    records.upsert_app(env.rt.db, "mycelium", options={"settings": settings}, exposure=rec.exposure, auth_mode=rec.auth_mode)


def work(env, job):
    """Run a job; return the error it ended with, or None."""
    ctx = LinkCtx(env.rt)
    try:
        job(ctx, {})
    except RuntimeError as exc:
        return str(exc)
    finally:
        env.logs += ctx.lines
    return None


def daily(env):
    return work(env, list_sync._job)


def watch(env):
    return work(env, list_sync._watch)


def doctor(env, check=list_sync.check_list_watch):
    rt = env.rt
    return check(CheckContext(rt.settings, rt.docker, rt.paths, 8080, None, db=rt.db))


def sent(env, tmdb=101):
    """What discover/add got for one title: ``(mode, seasons)``."""
    return [(b.get("monitor_mode"), b.get("seasons")) for b in env.app.added if b["tmdb_id"] == tmdb]


def found(env):
    """The run of the day, and a search that succeeds soon after it: Mycelium now wants every season."""
    daily(env)
    env.app.search(SHOW)
    assert env.app.series(SHOW) == ("3", "all")


def two_more(env):
    """Two more series in the list, after the first one."""
    for tmdb, imdb, title in ((102, OTHER, "Second Show"), (103, THIRD, "Third Show")):
        env.app.add_title(tmdb, imdb, title, LONG)
        env.lists["11"]["shows"].append(item(tmdb, imdb, title))


def ours(env):
    return json.loads((env.rt.paths.root / list_newest.STATE).read_bytes())["series"]


# --- what is added ------------------------------------------------------------------------------------------------


def test_a_series_gets_its_newest_season_and_never_the_sync_of_mycelium(box):
    assert daily(box) is None
    assert box.app.added == [
        {"tmdb_id": 201, "media_type": "movie", "title": "Some Film"},
        {"tmdb_id": 101, "media_type": "tv", "title": "Long Show", "monitor_mode": "selected", "seasons": [3]},
    ]
    assert SYNC not in box.app.posts() and box.app.posts().count("/login") == 1
    assert box.app.series(SHOW) == ("3", "selected")
    assert "added 2 new titles" in doctor(box, list_sync.check_list_sync).summary


@pytest.mark.parametrize(("seasons", "wanted"), [
    ([(1, "2020-01-01", 8), (2, "2027-01-01", 8)], 2),  # it starts today
    ([(1, "2020-01-01", 8), (2, "2027-01-02", 8)], 1),
    ([(1, "2020-01-01", 8), (2, None, 8), (3, "", 8), (4, "soon", 8)], 1),
    ([(0, "2026-12-01", 5), (1, "2020-01-01", 8)], 1),
])  # fmt: skip
def test_specials_future_and_undated_seasons_do_not_count(box, seasons, wanted):
    box.app.add_title(101, SHOW, "Long Show", seasons)
    daily(box)
    assert sent(box) == [("selected", [wanted])]


@pytest.mark.parametrize(("seasons", "total", "why"), [
    ([(0, "2020-01-01", 3), (1, None, 8), (2, "2028-01-01", 8)], None, "no season is known to have started"),
    ([], None, "no season is known to have started"),
    ([(1, "2020-01-01", 8), (2, "2026-01-01", 8)], 1, "cannot choose its season 2"),
    ([(1, "2020-01-01", 8), (2, "2026-01-01", None)], None, "number of episodes of season 2 is not known"),
    ([(1, "2020-01-01", 8), (2, "2026-01-01", 41)], None, "has 41 episodes"),
])  # fmt: skip
def test_a_series_without_a_usable_season_is_left_out_and_reported(box, seasons, total, why):
    box.app.add_title(101, SHOW, "Long Show", seasons, total)
    assert daily(box) is None
    assert sent(box) == [] and len(sent(box, 201)) == 1
    assert doctor(box).status == "warn" and "Long Show: left out, " in doctor(box).summary and why in doctor(box).summary


@pytest.mark.parametrize("table", ["monitored_series", "requests", "user_requests"])
def test_a_title_mycelium_knows_is_not_added(box, table):
    for imdb in (SHOW, FILM):
        box.app.execute(f"INSERT INTO {table} (imdb_id, title) VALUES (?, 'x')", imdb)  # noqa: S608 - fixed names
    daily(box)
    assert box.app.added == [] and ours(box) == {}


def test_the_daily_maximum_of_mycelium_counts(box):
    box.app.set(MDBLIST_AUTO_REQUEST_CAP="1")
    daily(box)
    watch(box)
    assert len(box.app.added) == 1


def test_a_season_mycelium_dropped_is_tried_once_more_and_never_left_as_season_1(box):
    box.app.tmdb_down = 1
    daily(box)
    assert sent(box) == [("selected", [3]), ("selected", [3])] and box.app.series(SHOW) == ("3", "selected")


def test_a_season_mycelium_keeps_dropping_ends_as_future_and_is_reported(box):
    box.app.tmdb_down = 2
    daily(box)
    assert sent(box)[-1] == ("future", None) and box.app.series(SHOW)[1] == "future"
    assert "choose it there by hand" in doctor(box).summary


# --- the gate -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("answer", [(200, b'{"count": 40}'), (500, b"boom"), (200, b"<h1>x</h1>"), (200, b"{}"),
                                    (200, b'{"count": "0"}'), (200, b"[]"), (429, b"")])  # fmt: skip
def test_nothing_starts_when_the_hour_is_full_or_the_count_is_not_known(box, answer):
    box.app.quota_answer = answer
    assert daily(box) is None
    assert box.app.added == []


def test_a_season_that_does_not_fit_waits_an_hour_and_goes_on_the_same_day(box):
    box.app.quota_answer = (200, b'{"count": 35}')
    daily(box)
    assert sent(box) == [] and len(sent(box, 201)) == 1  # the film did fit
    box.app.quota_answer = (200, b'{"count": 0}')
    assert not list_newest.due(box.rt, box.day)
    watch(box)
    assert sent(box) == []
    box.now += 3601
    assert list_newest.due(box.rt, box.day)
    assert watch(box) is None and sent(box) == [("selected", [3])]
    assert "added 2 new titles" in doctor(box, list_sync.check_list_sync).summary


def test_the_rest_of_the_day_is_not_added_once_the_daily_sync_is_off(box):
    box.app.quota_answer = (200, b'{"count": 40}')
    daily(box)
    box.app.quota_answer, box.now = (200, b'{"count": 0}'), box.now + 3601
    switch(box, list_newest_season=True)
    assert not list_newest.due(box.rt, box.day)
    watch(box)
    assert box.app.added == []


def test_an_app_that_does_not_answer_costs_neither_the_day_nor_its_rest(box, monkeypatch):
    real = hookctx.Http.wait_ready
    monkeypatch.setattr(hookctx.Http, "wait_ready", lambda self, path="/", wait=0: real(self, path, 0))
    monkeypatch.setattr(hookctx.time, "sleep", lambda s: None)
    box.app.quick = True
    daily(box)
    box.day, box.down = "2027-01-02", True  # with a series that still waits for its mode
    assert daily(box) is None and "does not answer" in doctor(box, list_sync.check_list_sync).summary
    box.down, box.now, box.app.quota_answer = False, box.now + 7200, (200, b'{"count": 40}')
    box.app.add_title(202, "tt0000202", "New Film")
    box.lists["11"]["movies"].append(item(202, "tt0000202", "New Film"))
    assert daily(box) is None and box.app.series(SHOW)[1] == "future" and sent(box, 202) == []
    box.down, box.now = True, box.now + 3601
    assert watch(box) is None
    box.down, box.now, box.app.quota_answer = False, box.now + 3601, (200, b'{"count": 0}')
    assert list_newest.due(box.rt, box.day) and watch(box) is None and len(sent(box, 202)) == 1


@pytest.mark.parametrize("sign", [
    "INSERT INTO requests (imdb_id, title, status) VALUES ('tt0000999', 'x', 'rate_limited')",
    "INSERT INTO playability_state (content_key, last_fail_reason) VALUES ('x', 'TB_429')",
])  # fmt: skip
def test_a_rate_limit_mycelium_noted_pauses_for_an_hour(box, sign):
    box.app.execute(sign)
    daily(box)
    assert box.app.added == [] and "adds nothing for an hour" in doctor(box).summary


def test_an_old_rate_limit_does_not_pause(box):
    box.app.execute("INSERT INTO playability_state VALUES ('x', 'TB_429', '2020-01-01 00:00:00')")
    daily(box)
    assert len(box.app.added) == 2


def test_a_429_ends_the_run_and_pauses(box):
    box.app.add_answers = [(429, b"")]
    assert daily(box) is None
    assert len(box.app.added) == 1 and "adds nothing for an hour" in doctor(box).summary


@pytest.mark.parametrize("sign", [
    "INSERT OR REPLACE INTO requests (imdb_id, title, status) VALUES ('tt0000999', 'x', 'rate_limited')",
    "INSERT OR REPLACE INTO playability_state (content_key, last_fail_reason) VALUES ('x', 'TB_429')",
])  # fmt: skip
def test_a_rate_limit_noted_during_a_run_stops_it_before_the_next_title(box, monkeypatch, sign):
    real = box.app.discover_add
    monkeypatch.setattr(box.app, "discover_add", lambda body: (real(body), box.app.execute(sign))[0])
    assert daily(box) is None
    assert len(box.app.added) == 1 and "adds nothing for an hour" in doctor(box).summary
    box.now += 1800
    watch(box)  # the sign is still in the database, but it is not a new one
    assert "adds nothing for an hour" in doctor(box).summary
    box.now += 1801
    assert add_budget.paused(box.rt.paths) == ""


@pytest.mark.parametrize("error", [(500, b"boom"), (400, b"{}"), TimeoutError("timed out"), ConnectionRefusedError("refused")])
def test_an_error_with_one_title_does_not_end_the_day(box, error):
    two_more(box)
    box.app.add_answers = [error, None, error]  # the film and the second series
    assert daily(box) is None
    assert [b["tmdb_id"] for b in box.app.added] == [201, 101, 102, 103]
    assert "Some Film: " in doctor(box).summary and "Second Show: " in doctor(box).summary


def test_a_run_that_failed_as_a_whole_goes_on_in_an_hour(box):
    lists, box.lists["11"] = box.lists["11"], OSError("no route")
    assert "did not answer" in daily(box) and "in about an hour" in daily(box)
    assert not list_newest.due(box.rt, box.day)
    box.lists["11"], box.now = lists, box.now + 3601
    assert list_newest.due(box.rt, box.day) and watch(box) is None and len(box.app.added) == 2
    assert "added 2 new titles" in doctor(box, list_sync.check_list_sync).summary


def test_a_wrong_password_is_told_and_tried_once_a_run(box):
    two_more(box)
    box.app.set_user("admin", "another password")
    box.app.set_lists(MDB_KEY, "11")
    assert "refuses the password" in daily(box)
    assert box.app.posts() == ["/login"] and box.app.added == []


@pytest.mark.parametrize("kind", ["movies", "shows"])
def test_a_title_with_another_id_at_tmdb_is_left_out_every_day(box, kind):
    box.app.add_title(201, "tt0000999", "Other Film")
    box.app.add_title(101, "tt0000998", "Other Show", LONG)
    box.lists["11"] = {kind: box.lists["11"][kind]}
    for box.day in ("2027-01-01", "2027-01-02", "2027-01-03"):
        assert daily(box) is None
    assert box.app.added == [] and "TMDB has another title under its number" in doctor(box).summary


def test_two_runs_never_add_at_once(box, monkeypatch):
    real = add_budget.turn
    monkeypatch.setattr(add_budget, "turn", lambda paths, owner, wait=0: real(paths, owner))  # do not wait here
    with real(box.rt.paths, "another run"):
        assert daily(box) is None and watch(box) is None
    assert box.app.calls == [] and "still busy" in str(box.logs)
    assert daily(box) is None and len(box.app.added) == 2  # the day was left free


# --- keeping the old seasons out ----------------------------------------------------------------------------------


@pytest.mark.parametrize("quick", [True, False])
def test_mode_all_becomes_future_also_after_a_late_success(box, quick):
    box.app.quick = quick  # found before the run ends, which then sees to it
    daily(box)
    if not quick:
        watch(box)
        assert sent(box) == [("selected", [3])]  # still being looked for
        box.app.search(SHOW)
        assert box.app.series(SHOW) == ("3", "all") and list_newest.due(box.rt, box.day)
        assert watch(box) is None
    assert sent(box) == [("selected", [3]), ("future", None)] and box.app.series(SHOW)[1] == "future"
    watch(box)
    assert len(sent(box)) == 2 and ours(box)[SHOW]["settled"]
    box.app.search(SHOW)  # the retry queue, or the sync of the library at a start
    assert not list_newest.due(box.rt, box.day)
    box.now += 540  # the second look after it, at the shortest distance
    assert list_newest.due(box.rt, box.day) and watch(box) is None
    assert box.app.series(SHOW)[1] == "future"


def test_a_long_run_looks_after_its_own_series_between_the_titles(box):
    two_more(box)
    seen, real = [], box.app.discover_add

    def add(body):
        if body["tmdb_id"] == 102:  # the first one was found meanwhile
            box.app.search(SHOW)
        if body["tmdb_id"] == 103:
            seen.append(box.app.series(SHOW)[1])
        return real(body)

    box.app.discover_add = add
    daily(box)
    assert seen == ["future"]


def test_a_look_without_a_change_only_reads_the_database(box):
    box.app.quick = True
    daily(box)
    watch(box)
    box.app.calls.clear()
    assert watch(box) is None and box.app.calls == [("GET", "/health")]


def test_the_series_are_looked_after_while_the_daily_sync_is_off(box):
    found(box)
    switch(box, list_sync=False, list_newest_season=True)
    assert list_newest.due(box.rt, box.day) and watch(box) is None
    assert box.app.series(SHOW)[1] == "future"


def test_a_series_somebody_added_is_never_touched(box):
    box.app.add_title(102, OTHER, "Their Show", LONG)
    box.app.discover_add({"tmdb_id": 102, "media_type": "tv", "title": "Their Show"})
    box.lists["11"]["shows"].append(item(102, OTHER, "Their Show"))
    daily(box)
    watch(box)
    assert sent(box, 102) == [] and box.app.series(OTHER) == ("1,2,3", "all") and OTHER not in ours(box)


@pytest.mark.parametrize("body", [{"monitor_mode": "all"}, {"monitor_mode": "selected", "seasons": [1, 2]}])
def test_a_choice_somebody_made_later_is_left_alone(box, body):
    box.app.quick = True
    daily(box)
    watch(box)
    box.app.discover_add({"tmdb_id": 101, "media_type": "tv", "title": "Long Show", **body})
    before = box.app.series(SHOW)
    box.now += 1801
    assert watch(box) is None
    assert box.app.series(SHOW) == before and len(sent(box)) == 2 and SHOW not in ours(box)


def test_a_request_mycelium_has_put_off_is_a_choice_too(box):
    found(box)
    box.app.discover_add({"tmdb_id": 101, "media_type": "tv", "title": "Long Show"})
    box.app.execute("UPDATE requests SET seasons='3'")  # a search of the title still runs, so only the request shows it
    assert watch(box) is None
    assert box.app.series(SHOW) == ("1,2,3", "all") and sent(box) == [("selected", [3])] and SHOW not in ours(box)


def test_an_add_without_an_answer_is_still_ours(box):
    box.app.add_answers = [None, TimeoutError("timed out")]
    assert daily(box) is None and "gave no answer" in doctor(box).summary
    box.app.search(SHOW)
    assert list_newest.due(box.rt, box.day) and watch(box) is None and box.app.series(SHOW)[1] == "future"


def test_a_database_that_cannot_be_read_after_an_add_does_not_hold_anything(box, monkeypatch):
    two_more(box)
    real, reads = hookctx.Files.sqlite_query, []

    def query(self, root, rel, sql, params=()):
        reads.append(len(box.app.added))
        if len(box.app.added) == 2 and reads.count(2) == 1:  # the check right after the first series
            raise hookctx.SqliteQueryError("disk I/O error")
        return real(self, root, rel, sql, params)

    monkeypatch.setattr(hookctx.Files, "sqlite_query", query)
    assert daily(box) is None and len(box.app.added) == 4
    assert "added 4 new titles" in doctor(box, list_sync.check_list_sync).summary
    box.app.search(SHOW)
    assert list_newest.due(box.rt, box.day) and watch(box) is None and box.app.series(SHOW)[1] == "future"


def test_older_seasons_that_got_in_are_reported(box):
    found(box)
    box.app.want(SHOW, 1, 2)
    watch(box)
    assert "already looks for older seasons (1, 2)" in doctor(box).summary


@pytest.mark.parametrize("error", [(400, b"{}"), (500, b"boom"), ConnectionResetError("reset")])
def test_one_series_mycelium_refuses_stops_neither_the_others_nor_the_day(box, monkeypatch, error):
    two_more(box)
    found(box)
    for one in (OTHER, THIRD):
        box.app.search(one)
    real, refuse = box.app.handle, True

    def handle(method, path, headers, body):
        if refuse and path.startswith(ADD) and json.loads(body)["tmdb_id"] == 101:
            if isinstance(error, Exception):
                raise error
            return error[0], [], error[1]
        return real(method, path, headers, body)

    monkeypatch.setattr(box.app, "handle", handle)
    box.day = "2027-01-02"
    box.app.add_title(202, "tt0000202", "New Film")
    box.lists["11"]["movies"].append(item(202, "tt0000202", "New Film"))
    assert daily(box) is None and len(sent(box, 202)) == 1
    assert [box.app.series(s)[1] for s in (SHOW, OTHER, THIRD)] == ["all", "future", "future"]
    assert "Long Show: Mycelium refused" in doctor(box).summary
    box.app.search(OTHER)  # the others are still looked at while the first one waits
    box.now += 540
    assert list_newest.due(box.rt, box.day) and watch(box) is None and box.app.series(OTHER)[1] == "future"
    watch(box)
    assert not list_newest.due(box.rt, box.day)
    refuse, box.now = False, box.now + 3601
    assert list_newest.due(box.rt, box.day) and watch(box) is None and box.app.series(SHOW)[1] == "future"
    watch(box)
    assert "refused" not in doctor(box).summary


def test_an_own_error_of_mycelium_after_it_took_the_change_is_not_a_choice_of_the_user(box, monkeypatch):
    found(box)
    real = box.app.discover_add
    monkeypatch.setattr(box.app, "discover_add", lambda body: (real(body), (500, [], b"boom"))[1])
    watch(box)
    monkeypatch.setattr(box.app, "discover_add", real)
    box.app.search(SHOW)
    box.now += 3601
    assert watch(box) is None and box.app.series(SHOW)[1] == "future" and SHOW in ours(box)


def test_after_a_reset_of_mycelium_its_series_are_left_alone(box):
    box.app.execute("INSERT INTO user_requests (id, imdb_id, title) VALUES (40, 'tt0000999', 'x')")
    daily(box)
    assert ours(box)[SHOW]["request"] > 40
    for table in ("user_requests", "sqlite_sequence", "requests", "monitored_series", "wanted_episodes"):
        box.app.execute(f"DELETE FROM {table}")  # noqa: S608 - fixed names
    box.app.discover_add({"tmdb_id": 101, "media_type": "tv", "title": "Long Show"})
    box.app.execute("UPDATE requests SET seasons='3'")
    box.app.execute("UPDATE monitored_series SET seasons='3'")
    assert watch(box) is None
    assert box.app.series(SHOW) == ("3", "all") and ours(box) == {} and "a new or an older database" in doctor(box).summary


def test_a_record_that_is_gone_is_told(box):
    daily(box)
    assert "is gone" not in doctor(box).summary
    (box.rt.paths.root / list_newest.STATE).unlink()
    assert doctor(box).status == "warn" and "is gone" in doctor(box).summary


@pytest.mark.parametrize("damaged", [b"", b"[]", b'{"series": []}', b'{"series": {"tt0000101": {}}}'])
def test_a_damaged_record_changes_nothing(box, damaged):
    (box.rt.paths.root / list_newest.STATE).write_bytes(damaged)
    assert "damaged" in daily(box) and "damaged" in watch(box)
    assert box.app.calls == [] and doctor(box).status == "warn" and not list_newest.due(box.rt, box.day)


# --- off, and the key ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("settings", [{}, {"list_newest_season": False}, {"list_newest_season": "true"}])
def test_with_the_setting_off_the_requests_are_those_of_before(box, settings):
    switch(box, list_sync=True, **settings)
    assert daily(box) is None and watch(box) is None
    assert box.app.calls == [("GET", "/health"), ("GET", "/login"), ("POST", "/login"), ("GET", "/app"), ("POST", SYNC)]
    assert box.asked == [] and doctor(box) is None and not list_newest.due(box.rt, box.day)
    assert not (box.rt.paths.root / list_newest.STATE).exists() and not (box.rt.paths.root / add_budget.STATE).exists()


def test_the_key_goes_only_to_mdblist(box):
    daily(box)
    assert box.asked == [f"https://api.mdblist.com/lists/11/items?apikey={MDB_KEY}"]


@pytest.mark.parametrize(("answer", "why"), [
    (NotesError("the list service answered HTTP 403"), "HTTP 403): look at the key"),
    (OSError(f"cannot open https://api.mdblist.com/?apikey={MDB_KEY}"), "did not answer"),
    (f"bad key {MDB_KEY}".encode(), "did not answer, or not with a list"),
    ({"movies": [item(201, FILM, f"Film {MDB_KEY}")]}, None),
])  # fmt: skip
def test_the_key_is_never_written_anywhere(box, answer, why):
    box.lists["11"] = answer
    error = daily(box)
    assert (why is None and error is None) or why in error
    log = [(r.action, r.detail) for r in activity.list_recent(box.rt.db, 200)]
    files = "".join(f.read_text("utf-8") for f in box.rt.paths.root.glob("*.json"))
    text = f"{error} {box.logs} {log} {files} {doctor(box)} {doctor(box, list_sync.check_list_sync)}"
    assert MDB_KEY not in text and box.key("mycelium", "admin_password") not in text


def test_a_list_that_fails_does_not_stop_the_other(box):
    box.app.set_lists(MDB_KEY, "12, 11")
    box.lists["12"] = OSError("no route")
    assert daily(box) is None and len(box.app.added) == 2
    assert "MDBList did not answer" in doctor(box).summary


@pytest.mark.parametrize(("key", "lists", "why"), [("", "11", "no MDBList key is set"), (MDB_KEY, "", "no list is chosen")])
def test_without_a_key_or_a_list_the_day_stays_free(box, key, lists, why):
    box.app.set_lists(key, lists)
    assert daily(box) is None and box.app.added == [] and why in doctor(box, list_sync.check_list_sync).summary
    box.app.set_lists(MDB_KEY, "11")
    assert daily(box) is None and len(box.app.added) == 2
