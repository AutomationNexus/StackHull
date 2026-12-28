"""The library report routes: the counts, one page of a group, and the start of a new report."""

from __future__ import annotations

import json

import pytest
from _api_helpers import make_api
from _auth_helpers import Browser, setup_admin

from stackhull.lifecycle import library_report as lr

ROUTE, ITEMS = "/api/system/library-report", "/api/system/library-report/items"
AT = "2026-01-02T03:04:05Z"


def group(n, **more):
    rows = [{"title": f"Film {i:03}", "year": 2001, "season": None, "episodes": None, "of": None} for i in range(n)]
    return {"titles": n, "episodes": 0, "total": n, "rows": rows, **more}


def side(state="ok", **more):
    return {"state": state, "why": None, "titles": 3, "unmatched": 0, "unchecked": 0, **more}


@pytest.fixture
def api(cli):
    return make_api(cli, apps={"a": {}})


@pytest.fixture
def report(api):
    """A report with 120 films in one group, and Sonarr stopped."""
    doc = {"version": lr.VERSION, "at": AT, "upcoming": {"films": 2, "series": None}, "not_on_share": 1,
           "sides": {"mycelium": side(unmatched=4), "radarr": side(), "sonarr": side("stopped", why="it is stopped", titles=None)},
           "groups": {"films": {g: group(0) for g in lr.GROUPS} | {"local_only": group(120)},
                      "series": {"failed": group(0), "unopened": group(0)}}}  # fmt: skip
    (api.rt.paths.root / lr.STATE).write_text(json.dumps(doc), "utf-8")
    return doc


def test_no_session_is_401_and_a_start_without_csrf_is_403(api, report):
    client = api.client(token=False)
    for got in (client.get(ROUTE), client.get(ITEMS, params={"kind": "films", "group": "failed"}), client.post(ROUTE)):
        assert got.status_code == 401
    setup_admin(api)
    browser = Browser(api)
    assert browser.login().status_code == 200
    assert browser.post(ROUTE, {}, csrf=False).status_code == 403


def test_without_a_report_there_is_nothing_to_say(api):
    got = api.client().get(ROUTE)
    assert got.status_code == 200
    assert got.json() == {"at": None, "problem": None, "sides": [], "groups": [], "not_on_share": 0, "upcoming": None}
    assert api.client().get(ITEMS, params={"kind": "films", "group": "failed"}).status_code == 404


def test_the_counts_say_what_is_not_known(api, report):
    got = api.client().get(ROUTE).json()
    assert got["at"] == AT and got["upcoming"] == {"films": 2, "series": None} and got["not_on_share"] == 1
    assert [(s["app"], s["name"], s["state"], s["titles"], s["unmatched"]) for s in got["sides"]] == [
        ("mycelium", "Mycelium", "ok", 3, 4), ("radarr", "Radarr", "ok", 3, 0), ("sonarr", "Sonarr", "stopped", None, 0)]  # fmt: skip
    counts = {(g["kind"], g["group"]): (g["titles"], g["rows"], g["episodes"]) for g in got["groups"]}
    assert len(counts) == 10
    assert counts["films", "local_only"] == (120, 120, 0) and counts["series", "failed"] == (0, 0, 0)
    assert counts["series", "local_only"] == (None, None, None)  # not 0: Sonarr is stopped
    assert "Film 001" not in json.dumps(got)


def test_a_group_comes_page_by_page(api, report):
    client = api.client()
    ask = {"kind": "films", "group": "local_only"}
    first = client.get(ITEMS, params=ask).json()
    assert (first["at"], first["total"], len(first["items"])) == (AT, 120, 50)
    last = client.get(ITEMS, params={**ask, "offset": 100, "limit": 50}).json()
    assert [i["title"] for i in last["items"]] == [f"Film {n}" for n in range(100, 120)]
    assert client.get(ITEMS, params={**ask, "offset": 500}).json()["items"] == []


@pytest.mark.parametrize("bad", [{"limit": 201}, {"limit": 0}, {"offset": -1}, {"offset": 10**9}, {"kind": "books"}, {"group": "../x"}])
def test_a_page_is_bounded(api, report, bad):
    assert api.client().get(ITEMS, params={"kind": "films", "group": "local_only", **bad}).status_code == 422


def test_a_group_that_was_not_compared_is_no_empty_list(api, report):
    got = api.client().get(ITEMS, params={"kind": "series", "group": "local_only"})
    assert got.status_code == 409 and "not compared" in got.json()["message"]


@pytest.mark.parametrize("text", ["{", "[]", '{"version": 99}', '{"version": 1}', "{}"])
def test_a_damaged_report_says_so(api, text):
    (api.rt.paths.root / lr.STATE).write_text(text, "utf-8")
    got = api.client().get(ROUTE)
    assert got.status_code == 200 and got.json()["at"] is None and "make a new one" in got.json()["problem"]
    assert api.client().get(ITEMS, params={"kind": "films", "group": "failed"}).status_code == 409


@pytest.mark.parametrize("wrong", [
    {"sides": {}}, {"sides": None}, {"groups": {}}, {"groups": {"films": [], "series": {}}}, {"upcoming": 3}, {"at": None},
    {"groups": {"films": {"failed": {"titles": 1}}, "series": {}}},
    {"groups": {"films": {"failed": group(1) | {"rows": [{"title": 5}]}}, "series": {}}},
], ids=str)  # fmt: skip
def test_a_report_with_a_wrong_or_missing_part_is_damaged(api, report, wrong):
    (api.rt.paths.root / lr.STATE).write_text(json.dumps(report | wrong), "utf-8")
    got = api.client().get(ROUTE)
    assert got.status_code == 200 and "make a new one" in got.json()["problem"]
    assert api.client().get(ITEMS, params={"kind": "films", "group": "failed"}).status_code == 409


def test_a_start_is_one_job_and_a_second_one_waits_its_turn(api):
    client = api.client()
    got = client.post(ROUTE)
    assert got.status_code == 202 and got.headers["location"] == f"/api/jobs/{got.json()['job_id']}"
    again = client.post(ROUTE)
    assert again.status_code == 409 and again.json()["code"] == "job_conflict"
