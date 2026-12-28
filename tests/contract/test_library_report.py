"""The library report: every gap is a real one, what is not known is said, and nothing is changed anywhere.

Mycelium, Radarr and Sonarr are the ones of ``test_copy_tag``.
"""

from __future__ import annotations

import json

import pytest
from _links_helpers import LinkCtx
from test_copy_tag import FILM, SHOW, TOKEN, box  # noqa: F401  (``box`` is a fixture)

from stackhull.core import activity
from stackhull.core.jobs import JobCancelled
from stackhull.lifecycle import copy_tag, hookctx, library_report as lr, records, virtual_library as vl

PAST, FUTURE = "2005-01-01T00:00:00Z", "2999-01-01T00:00:00Z"
ALL = set(lr.GROUPS)
OF_BOTH = {"local_only", "stream_only", "neither"}


class Ctx(LinkCtx):
    """A job context that keeps its progress."""

    def __init__(self, rt):
        super().__init__(rt)
        self.percents = []

    def progress(self, percent):
        self.percents.append(percent)


@pytest.fixture
def world(box):  # noqa: F811
    """Mycelium, Radarr and Sonarr of ``test_copy_tag``; Sonarr's second series has one local file."""
    box.sonarr.episodes[22] = [box.episode(1, 1, 201)]
    return box


def make(world):
    """Run the job; return its report, after the checks that hold for every run."""
    ctx = Ctx(world.rt)
    for arr in (world.radarr, world.sonarr):
        arr.calls, arr.writes = [], []
    lr._job(ctx, {})
    world.log = "\n".join(map(str, ctx.lines))
    assert world.writes == [] and {m for m, _ in world.radarr.calls + world.sonarr.calls} <= {"GET"}
    return lr.load(world.rt.paths)


def rows(report, kind, group):
    """Return a group as (title, season, episodes, of)."""
    return [(r["title"], r["season"], r["episodes"], r["of"]) for r in report["groups"][kind][group]["rows"]]


def counts(report, kind):
    return {group: got["titles"] for group, got in report["groups"][kind].items() if got["titles"]}


def test_a_local_file_without_a_streamed_copy(world):
    report = make(world)
    assert rows(report, "films", "local_only") == [("Only here", None, None, None)]
    assert rows(report, "series", "local_only") == [("Not streamed", 1, 1, 1)]
    assert counts(report, "films") == {"local_only": 1} == counts(report, "series")
    assert {app: side["state"] for app, side in report["sides"].items()} == dict.fromkeys(lr.NAMES, "ok")
    assert [report["sides"][app]["titles"] for app in ("mycelium", "radarr", "sonarr")] == [2, 2, 2]


def test_a_streamed_copy_that_radarr_and_sonarr_do_not_have(world):
    world.stream(4, "movies/Elsewhere (2001)/Elsewhere (2001)", "tt0000044", 5000)
    world.stream(5, "series/Other/Season 03/Other S03E01", "tt0000055", 2400, 3, 1)
    world.stream(6, "series/Lost/Season 02/Lost S02E09", SHOW, 2400, 2, 9)
    report = make(world)
    assert [r[1:] for r in rows(report, "films", "stream_only")] == [(None, None, None)]
    assert sorted(r[1:] for r in rows(report, "series", "stream_only")) == [(2, 1, 2), (3, 1, 1)]


def test_a_partly_streamed_season_is_one_row_with_its_numbers(world):
    world.sonarr.episodes[21] += [world.episode(1, n, 300 + n) for n in (3, 4, 5)]
    got = make(world)["groups"]["series"]["local_only"]
    assert {"title": "Lost", "year": None, "season": 1, "episodes": 3, "of": 4} in got["rows"]
    assert (got["titles"], got["episodes"], got["total"]) == (2, 4, 2)


def test_neither_a_file_nor_a_copy_and_what_is_not_out_yet_is_only_counted(world):
    world.radarr.items[13] = {"id": 13, "title": "Wanted", "year": 1998, "imdbId": "tt0000013", "hasFile": False, "isAvailable": True}
    world.radarr.items[14] = {"id": 14, "title": "Next year", "imdbId": "tt0000014", "hasFile": False, "isAvailable": False}
    world.sonarr.episodes[21] = [world.episode(1, 2, 101), {**world.episode(2, 1, 0), "airDateUtc": PAST},
                                 {**world.episode(2, 2, 0), "airDateUtc": PAST}, {**world.episode(2, 3, 0), "airDateUtc": FUTURE},
                                 world.episode(2, 4, 0)]  # fmt: skip
    report = make(world)
    assert report["groups"]["films"]["neither"]["rows"] == [
        {"title": "Wanted", "year": 1998, "season": None, "episodes": None, "of": None}]  # fmt: skip
    assert rows(report, "series", "neither") == [("Lost", 2, 1, 2)]  # S2E1 can be streamed
    assert report["upcoming"] == {"films": 1, "series": 2}


def test_did_not_play_and_never_opened_are_two_groups(world):
    world.plays(FILM, "degraded")
    world.forget(f"{SHOW}:S01E02", f"{SHOW}:S02E01")
    world.change(3, spore_tracks=None)
    report = make(world)
    assert rows(report, "films", "failed") == [("The Matrix", None, None, None)]
    assert rows(report, "films", "unopened") == [] == rows(report, "series", "failed")
    assert rows(report, "series", "unopened") == [("Lost", 2, 1, 1)]  # S1E2 was measured, so it was opened once


@pytest.mark.parametrize(("status", "ok", "group"), [
    ("degraded", 0.0, "failed"), ("Broken", None, "failed"), ("unknown", None, "unopened"), ("", None, "unopened"),
    ("unknown", 0.0, None), ("playable", None, None), ("Playable", None, None),
])  # fmt: skip
def test_what_the_last_note_says(world, status, ok, group):
    world.change(1, spore_tracks=None)
    world.plays(FILM, status, ok)
    report = make(world)
    assert [g for g in ("failed", "unopened") if counts(report, "films").get(g)] == ([group] if group else [])


def test_a_title_without_a_usable_id_is_counted_and_in_no_group(world):
    before = make(world)["groups"]
    world.radarr.items[13] = {"id": 13, "title": "No id", "hasFile": True}
    world.radarr.items[14] = {"id": 14, "title": "Bad id", "imdbId": "0", "hasFile": False}
    world.sonarr.items[23] = {"id": 23, "title": "No id", "imdbId": ""}
    world.stream(7, "movies/Nameless (2001)/Nameless (2001)", None, 5000)
    world.no_path(8, FILM, 1, None)
    report = make(world)
    assert report["groups"] == before
    assert [report["sides"][a]["unmatched"] for a in ("mycelium", "radarr", "sonarr")] == [2, 2, 1]
    assert "2 could not be matched" in world.log and "episode" not in {p for _, p in world.radarr.calls}


def test_titles_are_never_compared_by_name(world):
    world.radarr.items[11]["imdbId"] = "tt0999999"
    report = make(world)
    assert ("The Matrix", None, None, None) in rows(report, "films", "local_only")
    assert report["groups"]["films"]["stream_only"]["titles"] == 1


def test_a_title_that_mycelium_lists_but_does_not_have_on_its_share_is_no_gap(world):
    world.no_path(9, "tt0000012")
    report = make(world)
    assert report["not_on_share"] == 1 and counts(report, "films") == {}


# ---------------------------------------------------------------- a side that is away


def _unreadable(world):
    (world.db / "requests.db").write_bytes(b"not a database" * 100)


@pytest.mark.parametrize(("away", "state"), [
    (lambda w: records.set_desired_state(w.rt.db, "mycelium", "stopped"), "stopped"),
    (lambda w: w.mounted.clear(), "unknown"),
    (_unreadable, "unknown"),
], ids=["stopped", "no-share", "no-list"])  # fmt: skip
def test_without_mycelium_there_is_no_group_and_nobody_is_asked(world, away, state):
    away(world)
    report = make(world)
    assert report["groups"] == {"films": {}, "series": {}}
    assert [report["sides"][a]["state"] for a in lr.NAMES] == [state, "skipped", "skipped"]
    side = report["sides"]["mycelium"]
    assert side["why"] and side["titles"] is None and str(world.db) not in json.dumps(report) and world.root not in json.dumps(report)
    assert world.radarr.calls == world.sonarr.calls == []


def test_a_stopped_radarr_leaves_the_films_open_and_the_series_known(world):
    world.plays(FILM, "degraded")
    records.set_desired_state(world.rt.db, "radarr", "stopped")
    report = make(world)
    assert report["sides"]["radarr"] == {"state": "stopped", "why": "it is stopped", "titles": None, "unmatched": 0, "unchecked": 0}
    assert set(report["groups"]["films"]) == ALL - OF_BOTH and set(report["groups"]["series"]) == ALL
    assert counts(report, "films") == {"failed": 1}  # Mycelium alone knows this
    assert "films, a local file, but no streamed copy: not known" in world.log


@pytest.mark.parametrize("answer", [
    (500, {}), (200, {"not": "a list"}), (200, b'[{"id": 1'), (200, [{"id": 11, "title": "No word about a file", "imdbId": FILM}]),
    OSError("cut off"),
], ids=["error", "no-list", "cut", "no-file-word", "network"])  # fmt: skip
def test_an_incomplete_answer_of_radarr_is_not_a_gap(world, answer):
    world.radarr.answers["GET", "movie"] = answer
    report = make(world)
    side = report["sides"]["radarr"]
    assert side["state"] == "unknown" and side["why"] and side["titles"] is None
    assert not OF_BOTH & set(report["groups"]["films"]) and OF_BOTH < set(report["groups"]["series"])


@pytest.mark.parametrize("broken", [[], [{"seasonNumber": 1, "episodeNumber": 1}], [{"episodeFileId": 5}]],
                         ids=["none", "no-file-word", "no-number"])  # fmt: skip
def test_a_series_without_an_answer_is_in_no_group_and_the_others_are_compared(world, broken):
    world.sonarr.episodes[21] = broken
    report = make(world)
    side = report["sides"]["sonarr"]
    assert (side["state"], side["unchecked"], side["titles"]) == ("partial", 1, 2) and "1 series" in side["why"]
    assert rows(report, "series", "local_only") == [("Not streamed", 1, 1, 1)] and rows(report, "series", "stream_only") == []


def test_no_answer_about_any_series_is_not_known(world):
    world.sonarr.answers["GET", "episode"] = (500, {})
    report = make(world)
    assert report["sides"]["sonarr"]["state"] == "unknown" and not OF_BOTH & set(report["groups"]["series"])


def test_an_app_that_is_not_installed_is_no_gap(world, monkeypatch):
    real = records.installed_apps
    monkeypatch.setattr(records, "installed_apps", lambda db: [a for a in real(db) if a != "sonarr"])
    report = make(world)
    assert report["sides"]["sonarr"]["state"] == "missing" and not OF_BOTH & set(report["groups"]["series"])


def test_a_cancelled_run_keeps_the_last_report(world, monkeypatch):
    before = make(world)

    def stop(*_):
        raise JobCancelled

    monkeypatch.setattr(Ctx, "check_cancel", stop)
    with pytest.raises(JobCancelled):
        lr._job(Ctx(world.rt), {})
    assert lr.load(world.rt.paths) == before


# ---------------------------------------------------------------- what it must never do or say


def test_the_context_it_asks_with_refuses_to_write(world, monkeypatch):
    seen, real = [], hookctx.build_context
    monkeypatch.setattr(hookctx, "build_context", lambda *a, **k: seen.append(real(*a, **k)) or seen[-1])
    make(world)
    assert len(seen) == 2
    for hook in seen:
        with pytest.raises(hookctx.ScopeError, match="check mode"):
            hook.http.request("POST", "/api/v3/tag", json={"label": "x"})
    assert world.writes == []


def test_mycelium_is_read_through_its_list_alone(world, monkeypatch):
    seen, real = [], vl.mycelium_list
    monkeypatch.setattr(vl, "mycelium_list", lambda rt, *a: seen.append(a) or real(rt, *a))
    make(world)
    assert seen == [(("spore_tracks",), lr.LOCK)]


def test_no_secret_path_hash_or_id_in_the_report_the_log_or_the_activity(world):
    world.stream(4, "movies/Elsewhere (2001)/Elsewhere (2001)", "tt0000044", 5000)
    world.plays("tt0000044", "degraded")
    text = json.dumps(make(world)) + world.log + json.dumps([r.detail for r in activity.list_recent(world.rt.db, 50)])
    for secret in (TOKEN, world.radarr.key, world.sonarr.key, FILM, SHOW, "tt00000", "/data/media", ".strm", f"{4:040x}", world.root):
        assert secret not in text, secret


def test_the_lists_are_cut_and_the_counts_are_not(world, monkeypatch):
    monkeypatch.setattr(lr, "MAX_ROWS", 3)
    for n in range(100, 110):
        world.radarr.items[n] = {"id": n, "title": f"Film {n} " + "x" * 900, "imdbId": f"tt0000{n}", "hasFile": True}
    got = make(world)["groups"]["films"]["local_only"]
    assert (got["titles"], got["total"], len(got["rows"])) == (11, 11, 3)
    assert all(len(r["title"]) <= lr.MAX_TITLE for r in got["rows"])


@pytest.mark.parametrize("text", ["", "{", "[]", '{"version": 0}'])
def test_a_damaged_report_is_an_error_and_none_is_none(world, text):
    assert lr.load(world.rt.paths) is None
    (world.rt.paths.root / lr.STATE).write_text(text, "utf-8")
    with pytest.raises(ValueError, match=r"."):
        lr.load(world.rt.paths)


def test_it_leaves_the_tag_alone(world):
    make(world)
    assert not (world.rt.paths.root / copy_tag.STATE).exists() and world.tagged == (set(), set())
