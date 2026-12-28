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
SHOW, FILM, OTHER = "tt0000101", "tt0000201", "tt0000102"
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
    assert "answered 429" in daily(box)
    assert len(box.app.added) == 1 and add_budget.paused(box.rt.paths)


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
    box.app.quick = quick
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
    box.now += 1801
    assert list_newest.due(box.rt, box.day) and watch(box) is None
    assert box.app.series(SHOW)[1] == "future"


def test_the_series_are_looked_after_while_the_daily_sync_is_off(box):
    box.app.quick = True
    daily(box)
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
    box.app.quick = True
    daily(box)
    box.app.quick = False
    box.app.discover_add({"tmdb_id": 101, "media_type": "tv", "title": "Long Show"})
    box.app.execute("UPDATE requests SET seasons='3'")  # a search of the title still runs, so only the request shows it
    assert watch(box) is None
    assert box.app.series(SHOW) == ("1,2,3", "all") and sent(box) == [("selected", [3])] and SHOW not in ours(box)


def test_an_add_without_an_answer_is_still_ours(box):
    box.app.add_answers = [None, TimeoutError("timed out")]
    assert "gave no answer" in daily(box)
    box.app.search(SHOW)
    box.now += 3601
    assert watch(box) is None and box.app.series(SHOW)[1] == "future"


def test_older_seasons_that_got_in_are_reported(box):
    box.app.quick = True
    daily(box)
    box.app.want(SHOW, 1, 2)
    watch(box)
    assert "already looks for older seasons (1, 2)" in doctor(box).summary


def test_one_series_mycelium_refuses_does_not_stop_the_others(box):
    box.app.quick = True
    box.app.add_title(102, OTHER, "Second Show", LONG)
    box.lists["11"]["shows"].append(item(102, OTHER, "Second Show"))
    daily(box)
    box.app.add_answers = [(400, b"{}")]
    assert watch(box) is None
    assert sorted(box.app.series(s)[1] for s in (SHOW, OTHER)) == ["all", "future"]
    assert not list_newest.due(box.rt, box.day)  # the sign-in allows few tries
    box.now += 3601
    assert list_newest.due(box.rt, box.day) and watch(box) is None
    assert {box.app.series(s)[1] for s in (SHOW, OTHER)} == {"future"}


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
