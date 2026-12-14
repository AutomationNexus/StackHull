"""The federation routes: the spoke bearer, the token lifecycle and a hub's read-only fleet view.

Every fetch is faked: no test opens a socket.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from _api_helpers import make_api

from stackhull.api import deps
from stackhull.api.routers import federation as fed_router
from stackhull.core import federation_checks
from stackhull.lifecycle import records


@pytest.fixture(autouse=True)
def _clean_cache():
    fed_router._last_ok.clear()
    yield
    fed_router._last_ok.clear()


def _token(api) -> str:
    return api.rt.secrets.generate(deps.FEDERATION_SECRET, kind="api_key").reveal()


def _role(api, value: str):
    r = api.client().put("/api/settings/federation", json={"role": value})
    assert r.status_code == 200, r.text
    return r


def _hub(api, sites, *, interval=60):
    r = api.client().put("/api/settings/federation",
                         json={"role": "hub", "scrape_interval_s": interval, "sites": sites})  # fmt: skip
    assert r.status_code == 200, r.text
    return r


def _prometheus(api):
    """Mark Prometheus installed, the state a hub needs before it can sync a scrape."""
    records.upsert_app(api.rt.db, "prometheus", options={}, exposure="internal", auth_mode="sso")
    records.mark_installed(api.rt.db, "prometheus", 1)


def _expo(site_id="alpha", *, version="1.5.0", apps_total=3, updates=1, unhealthy=0,
          include_unhealthy=True):  # fmt: skip
    lines = [
        "# HELP hull_build_info x",
        "# TYPE hull_build_info gauge",
        f'hull_build_info{{version="{version}"}} 1',
        f'hull_site_info{{site="{site_id}",version="{version}"}} 1',
        f"hull_apps_total {apps_total}",
        f"hull_updates_available {updates}",
    ]
    if include_unhealthy:
        lines.append(f"hull_apps_unhealthy {unhealthy}")
    return "\n".join(lines) + "\n"


def _fake(monkeypatch, responses):
    def fetch(target, token, timeout):
        value = responses[target]
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(fed_router, "_fetch_site", fetch)


def test_the_secret_name_matches_the_doctor_check():
    assert deps.FEDERATION_SECRET == federation_checks.FEDERATION_SECRET


# -- the spoke bearer ----------------------------------------------------------


def test_metrics_without_a_bearer_is_401(cli):
    api = make_api(cli)
    r = api.client(token=False).get("/api/federation/metrics")
    assert r.status_code == 401
    assert r.json() == {"code": "unauthorized", "message": "authentication required", "detail": None}


def test_metrics_with_a_wrong_bearer_is_401(cli):
    api = make_api(cli)
    _role(api, "spoke")
    _token(api)
    for bad in ("wrong", "x" * 64):
        assert api.client(token=bad).get("/api/federation/metrics").status_code == 401


def test_metrics_is_401_while_federation_is_off_even_with_the_right_token(cli):
    api = make_api(cli)
    token = _token(api)
    assert api.client(token=token).get("/api/federation/metrics").status_code == 401


def test_metrics_with_the_site_bearer_is_200(cli):
    api = make_api(cli)
    _role(api, "spoke")
    token = _token(api)
    r = api.client(token=token).get("/api/federation/metrics")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert "# HELP hull_build_info" in r.text


def test_metrics_accepts_a_forwarded_request(cli):
    api = make_api(cli)
    _role(api, "spoke")
    token = _token(api)
    headers = {"X-Forwarded-For": "203.0.113.9", "Forwarded": "for=203.0.113.9"}
    assert api.client(token=token).get("/api/federation/metrics", headers=headers).status_code == 200


def test_a_changed_token_file_is_re_read(cli):
    api = make_api(cli)
    _role(api, "spoke")
    old = _token(api)
    assert api.client(token=old).get("/api/federation/metrics").status_code == 200
    new = api.rt.secrets.generate(deps.FEDERATION_SECRET, kind="api_key").reveal()
    assert api.client(token=old).get("/api/federation/metrics").status_code == 401
    assert api.client(token=new).get("/api/federation/metrics").status_code == 200


# -- the token lifecycle -------------------------------------------------------


def test_minting_a_token_is_a_conflict_while_federation_is_off(cli):
    api = make_api(cli)
    r = api.client().post("/api/federation/token")
    assert r.status_code == 409 and r.json()["code"] == "conflict"


def test_minting_returns_the_value_once_and_writes_the_file(cli):
    api = make_api(cli)
    _role(api, "spoke")
    r = api.client().post("/api/federation/token")
    assert r.status_code == 200
    value = r.json()["token"]
    assert value
    path = api.rt.paths.secrets / deps.FEDERATION_SECRET
    assert path.is_file() and path.read_text(encoding="utf-8") == value
    status = api.client().get("/api/federation/token").json()
    assert status["present"] is True and value not in str(status)


# -- a hub's per-site tokens ---------------------------------------------------

SITE = {"id": "alpha", "name": "Alpha", "target": "https://alpha.example.com"}


def test_a_site_token_write_is_a_conflict_off_a_hub(cli):
    api = make_api(cli)
    _role(api, "spoke")
    put = api.client().put("/api/federation/sites/alpha/token", json={"token": "abc"})
    delete = api.client().delete("/api/federation/sites/alpha/token")
    for r in (put, delete):
        assert r.status_code == 409 and r.json()["code"] == "conflict"
        assert r.json()["message"] == "only a hub stores site tokens"


def test_a_token_for_an_unlisted_site_is_a_404(cli):
    api = make_api(cli)
    _hub(api, [SITE])
    put = api.client().put("/api/federation/sites/beta/token", json={"token": "abc"})
    delete = api.client().delete("/api/federation/sites/beta/token")
    for r in (put, delete):
        assert r.status_code == 404 and r.json()["code"] == "not_found"


def test_storing_a_site_token_writes_the_secret_and_never_echoes_it(cli):
    api = make_api(cli)
    _hub(api, [SITE])
    value = "hull_spoke_token_9f2c"
    r = api.client().put("/api/federation/sites/alpha/token", json={"token": value})
    assert r.status_code == 200
    assert r.json() == {"site": "alpha", "present": True}
    assert value not in r.text
    assert api.rt.secrets.exists("federation-alpha")
    assert api.rt.secrets.get("federation-alpha").reveal() == value
    meta = api.rt.secrets.meta("federation-alpha")
    assert meta is not None and meta.kind == "api_key" and meta.source == "operator"


@pytest.mark.parametrize("bad", ["a b", "a\nb", "a\tb", "", "x" * 513, "t\u00f6ken", "tok\x7f"])
def test_a_token_with_whitespace_control_or_too_long_is_a_422(cli, bad):
    api = make_api(cli)
    _hub(api, [SITE])
    r = api.client().put("/api/federation/sites/alpha/token", json={"token": bad})
    assert r.status_code == 422 and r.json()["code"] == "validation_error"
    assert not api.rt.secrets.exists("federation-alpha")
    if bad:
        assert bad not in r.text  # the refused value is never echoed, not even in a 422


def test_deleting_a_site_token_removes_it_and_is_idempotent(cli):
    api = make_api(cli)
    _hub(api, [SITE])
    api.rt.secrets.set("federation-alpha", "hull_spoke_token_9f2c", kind="api_key")
    first = api.client().delete("/api/federation/sites/alpha/token")
    assert first.status_code == 200
    assert first.json() == {"site": "alpha", "present": False, "removed": True}
    assert not api.rt.secrets.exists("federation-alpha")
    second = api.client().delete("/api/federation/sites/alpha/token")
    assert second.status_code == 200
    assert second.json() == {"site": "alpha", "present": False, "removed": False}


def test_storing_and_removing_a_site_token_requests_a_sync(cli, monkeypatch):
    from stackhull.links import reconcile

    calls = []
    monkeypatch.setattr(reconcile, "request_sync", lambda rt, actor="operator": calls.append(actor) or 1)
    api = make_api(cli)
    _hub(api, [SITE])
    calls.clear()  # the settings save above already queued one
    assert api.client().put("/api/federation/sites/alpha/token", json={"token": "hull_t"}).status_code == 200
    assert calls == ["operator"]
    assert api.client().delete("/api/federation/sites/alpha/token").status_code == 200
    assert calls == ["operator", "operator"]
    assert api.client().delete("/api/federation/sites/alpha/token").status_code == 200  # nothing removed
    assert calls == ["operator", "operator"]


def test_a_site_removed_or_re_pointed_loses_its_stored_token(cli):
    api = make_api(cli)
    alpha = {"id": "alpha", "name": "Alpha", "target": "https://alpha.example.com"}
    beta = {"id": "beta", "name": "Beta", "target": "https://beta.example.com"}
    gamma = {"id": "gamma", "name": "Gamma", "target": "https://gamma.example.com"}
    _hub(api, [alpha, beta, gamma])
    for site_id in ("alpha", "beta", "gamma"):
        assert api.client().put(f"/api/federation/sites/{site_id}/token",
                                json={"token": f"hull_{site_id}"}).status_code == 200  # fmt: skip
    moved = {**gamma, "target": "https://elsewhere.example.com"}
    r = api.client().put("/api/settings/federation", json={"sites": [beta, moved]})  # alpha removed
    assert r.status_code == 200, r.text
    assert not api.rt.secrets.exists("federation-alpha")  # the site left the roster
    assert not api.rt.secrets.exists("federation-gamma")  # the target changed: the bearer belonged to the old host
    assert api.rt.secrets.get("federation-beta").reveal() == "hull_beta"  # unchanged: kept


def test_leaving_the_hub_role_drops_every_site_token(cli):
    api = make_api(cli)
    _hub(api, [SITE])
    assert api.client().put("/api/federation/sites/alpha/token", json={"token": "hull_a"}).status_code == 200
    r = api.client().put("/api/settings/federation", json={"role": "off", "sites": []})  # off lists no sites
    assert r.status_code == 200, r.text
    assert not api.rt.secrets.exists("federation-alpha")


# -- a hub's scrape sync -------------------------------------------------------


def test_a_federation_sync_is_a_conflict_off_a_hub(cli):
    api = make_api(cli)
    r = api.client().post("/api/federation/sync")
    assert r.status_code == 409 and r.json()["code"] == "conflict"
    assert r.json()["message"] == "only a hub syncs federation"


def test_a_federation_sync_needs_prometheus(cli):
    api = make_api(cli)
    _hub(api, [SITE])
    r = api.client().post("/api/federation/sync")
    assert r.status_code == 409 and r.json()["message"] == "prometheus is not installed"


def test_a_hub_with_prometheus_queues_one_links_sync(cli):
    api = make_api(cli)
    _hub(api, [SITE])
    _prometheus(api)
    r = api.client().post("/api/federation/sync")
    assert r.status_code == 200
    body = r.json()
    assert body["queued"] is True and isinstance(body["job_id"], int)
    assert api.rt.runner.get(body["job_id"]).kind == "links.sync"


# -- the fleet view ------------------------------------------------------------


def test_the_fleet_is_a_conflict_off_a_hub(cli):
    api = make_api(cli)
    r = api.client().get("/api/federation/fleet")
    assert r.status_code == 409 and r.json()["code"] == "conflict"


def test_the_fleet_reports_each_site_and_never_a_failed_one_as_ok(cli, monkeypatch):
    api = make_api(cli)
    for site_id in ("alpha", "beta", "gamma", "epsilon"):
        api.rt.secrets.generate(f"federation-{site_id}", kind="api_key")
    _hub(api, [
        {"id": "alpha", "name": "Alpha", "target": "https://alpha.example.com"},
        {"id": "beta", "name": "Beta", "target": "https://beta.example.com"},
        {"id": "gamma", "name": "Gamma", "target": "https://gamma.example.com"},
        {"id": "delta", "name": "Delta", "target": "https://delta.example.com"},
        {"id": "epsilon", "name": "Epsilon", "target": "https://epsilon.example.com", "enabled": False},
    ])  # fmt: skip
    _fake(monkeypatch, {
        "https://alpha.example.com": _expo("alpha", apps_total=5, updates=2, unhealthy=1),
        "https://beta.example.com": _expo("other-site"),  # the target names a different site
        "https://gamma.example.com": OSError("down"),
        # delta has no token, so it is never fetched
    })  # fmt: skip

    rows = api.client().get("/api/federation/fleet").json()
    by = {row["site"]: row for row in rows}

    assert by["alpha"]["status"] == "ok" and by["alpha"]["stale"] is False
    assert by["alpha"]["apps_total"] == 5 and by["alpha"]["apps_unhealthy"] == 1
    assert by["alpha"]["updates_available"] == 2 and by["alpha"]["version"] == "1.5.0"
    assert by["alpha"]["reported_site_id"] == "alpha"

    assert by["beta"]["status"] == "error" and by["beta"]["reported_site_id"] == "other-site"
    assert by["beta"]["apps_total"] is None

    assert by["gamma"]["status"] == "never" and by["gamma"]["stale"] is False
    assert by["gamma"]["apps_total"] is None and by["gamma"]["apps_unhealthy"] is None

    assert by["delta"]["status"] == "no-token"
    assert by["epsilon"]["status"] == "disabled"
    # enabled rows come first, the disabled site last
    assert rows[-1]["site"] == "epsilon"
    # a hub knows which rows already hold a bearer, disabled ones included; the value never comes back
    assert by["alpha"]["token_present"] is True
    assert by["delta"]["token_present"] is False
    assert by["epsilon"]["token_present"] is True


def test_a_failed_site_keeps_its_last_good_facts_as_stale(cli, monkeypatch):
    api = make_api(cli)
    api.rt.secrets.generate("federation-stable", kind="api_key")
    _hub(api, [{"id": "stable", "name": "Stable", "target": "https://stable.example.com"}])
    _fake(monkeypatch, {
        "https://stable.example.com": _expo("stable", apps_total=7, updates=3, unhealthy=2),
    })  # fmt: skip
    first = api.client().get("/api/federation/fleet").json()[0]
    assert first["status"] == "ok" and first["apps_total"] == 7

    _fake(monkeypatch, {"https://stable.example.com": OSError("down")})
    second = api.client().get("/api/federation/fleet").json()[0]
    assert second["status"] == "stale" and second["stale"] is True
    assert second["status"] != "ok"
    assert second["apps_total"] == 7 and second["apps_unhealthy"] == 2
    assert second["error"]


def test_a_missing_unhealthy_sample_stays_null_on_stale(cli, monkeypatch):
    api = make_api(cli)
    api.rt.secrets.generate("federation-quiet", kind="api_key")
    _hub(api, [{"id": "quiet", "name": "Quiet", "target": "https://quiet.example.com"}])
    _fake(monkeypatch, {
        "https://quiet.example.com": _expo("quiet", apps_total=2, include_unhealthy=False),
    })  # fmt: skip
    assert api.client().get("/api/federation/fleet").json()[0]["apps_unhealthy"] is None

    _fake(monkeypatch, {"https://quiet.example.com": OSError("down")})
    row = api.client().get("/api/federation/fleet").json()[0]
    assert row["status"] == "stale" and row["apps_unhealthy"] is None  # never 0


def test_a_reading_past_three_intervals_is_error_with_null_facts(cli, monkeypatch):
    api = make_api(cli)
    api.rt.secrets.generate("federation-old", kind="api_key")
    _hub(api, [{"id": "old", "name": "Old", "target": "https://old.example.com"}], interval=60)
    stale_at = (datetime.now(UTC) - timedelta(seconds=400)).isoformat(timespec="seconds")
    fed_router._last_ok["old"] = {
        "last_ok_at": stale_at.replace("+00:00", "Z"),
        "facts": {"reported_site_id": "old", "version": None, "apps_total": 1,
                  "apps_unhealthy": 0, "updates_available": 0},
    }  # fmt: skip
    _fake(monkeypatch, {"https://old.example.com": OSError("down")})
    row = api.client().get("/api/federation/fleet").json()[0]
    assert row["status"] == "error" and row["stale"] is False
    assert row["apps_total"] is None and row["apps_unhealthy"] is None and row["version"] is None


# -- the spoke's log export ----------------------------------------------------


def _loki(api):
    """Mark Loki installed, the state the log route needs before it reads a store."""
    records.upsert_app(api.rt.db, "loki", options={}, exposure="internal", auth_mode="sso")
    records.mark_installed(api.rt.db, "loki", 1)


def _query(monkeypatch, answer):
    seen = {}

    def query(rt, since_ns, until_ns, limit):
        seen.update({"since_ns": since_ns, "until_ns": until_ns, "limit": limit})
        return answer

    monkeypatch.setattr(fed_router, "query_loki", query)
    return seen


def _loki_answer(*values, stream=None):
    labels = {"container": "web", "app": "web"} if stream is None else stream
    return {"status": "success", "data": {"resultType": "streams",
            "result": [{"stream": labels, "values": list(values)}]}}  # fmt: skip


def test_logs_without_a_bearer_is_401(cli):
    api = make_api(cli)
    r = api.client(token=False).get("/api/federation/logs", params={"since": "2026-01-01T00:00:00Z"})
    assert r.status_code == 401
    assert r.json() == {"code": "unauthorized", "message": "authentication required", "detail": None}


def test_logs_without_a_bearer_and_without_since_is_still_401(cli):
    # The bearer is checked before the query shape, so a caller without the token learns nothing
    # from a request missing ``since`` (a 422 before auth would confirm the route's parameters).
    api = make_api(cli)
    _role(api, "spoke")
    r = api.client(token=False).get("/api/federation/logs")
    assert r.status_code == 401
    assert r.json()["code"] == "unauthorized"


def test_logs_with_a_wrong_bearer_or_while_off_is_401(cli):
    api = make_api(cli)
    token = _token(api)
    _role(api, "spoke")
    assert api.client(token="wrong").get("/api/federation/logs",
                                         params={"since": "2026-01-01T00:00:00Z"}).status_code == 401
    _role(api, "off")
    assert api.client(token=token).get("/api/federation/logs",
                                       params={"since": "2026-01-01T00:00:00Z"}).status_code == 401


def test_logs_without_a_store_is_a_409(cli):
    api = make_api(cli)
    _role(api, "spoke")
    token = _token(api)
    r = api.client(token=token).get("/api/federation/logs", params={"since": "2026-01-01T00:00:00Z"})
    assert r.status_code == 409 and r.json()["message"] == "no log store"


def test_logs_maps_the_store_answer_and_caps_a_line(cli, monkeypatch):
    api = make_api(cli)
    _role(api, "spoke")
    token = _token(api)
    _loki(api)
    long_line = "x" * (fed_router.LOGS_LINE_MAX + 100)
    seen = _query(monkeypatch, _loki_answer(["1700000000123456789", long_line],
                                            ["1700000001123456789", "short"]))  # fmt: skip
    r = api.client(token=token).get(
        "/api/federation/logs",
        params={"since": "2023-11-14T22:13:20Z", "until": "2023-11-14T22:15:00Z", "limit": 2},
    )  # fmt: skip
    assert r.status_code == 200
    body = r.json()
    assert [i["ts"] for i in body["items"]] == ["1700000000123456789", "1700000001123456789"]
    assert body["items"][0]["stream"] == {"container": "web", "app": "web"}
    assert body["items"][0]["line"].endswith(fed_router.LOGS_TRUNCATED)
    assert len(body["items"][0]["line"]) == fed_router.LOGS_LINE_MAX + len(fed_router.LOGS_TRUNCATED)
    assert body["truncated"] is False  # two entries fit the requested limit; the look-ahead found no third
    # The cursor steps one microsecond past the newest line returned, not to the window end.
    assert body["next_since"] == "2023-11-14T22:13:21.123457Z"
    assert seen["since_ns"] == 1700000000 * 1_000_000_000
    assert seen["limit"] == 3  # the requested limit plus one look-ahead entry


def test_logs_validates_limit_only_after_the_bearer(cli, monkeypatch):
    api = make_api(cli)
    _role(api, "spoke")
    token = _token(api)
    _loki(api)
    seen = _query(monkeypatch, _loki_answer(["1700000000123456789", "a"]))
    for bad in ("0", "5001", "abc"):
        r = api.client(token=False).get("/api/federation/logs",
                                        params={"since": "2023-11-14T22:13:20Z", "limit": bad})  # fmt: skip
        assert r.status_code == 401, (bad, r.status_code)
        r = api.client(token=token).get("/api/federation/logs",
                                        params={"since": "2023-11-14T22:13:20Z", "limit": bad})  # fmt: skip
        assert r.status_code == 422 and r.json()["code"] == "validation_error", (bad, r.status_code)
    assert "since_ns" not in seen  # no page was read for a refused limit


def test_logs_a_page_of_exactly_limit_entries_is_complete_and_steps_past_the_last(cli, monkeypatch):
    api = make_api(cli)
    _role(api, "spoke")
    token = _token(api)
    _loki(api)
    seen = _query(monkeypatch, _loki_answer(["1700000000123456789", "a"], ["1700000000123456999", "b"]))
    body = api.client(token=token).get(
        "/api/federation/logs",
        params={"since": "2023-11-14T22:13:20Z", "until": "2023-11-14T22:15:00Z", "limit": 2},
    ).json()  # fmt: skip
    assert [i["line"] for i in body["items"]] == ["a", "b"]
    assert body["truncated"] is False  # the look-ahead asked for a third entry; none came back
    assert seen["limit"] == 3
    assert body["next_since"] == "2023-11-14T22:13:20.123457Z"  # one microsecond after the newest line


def test_logs_a_malformed_stream_is_never_taken_as_the_end(cli, monkeypatch):
    api = make_api(cli)
    _role(api, "spoke")
    token = _token(api)
    _loki(api)
    _query(monkeypatch, {"status": "success", "data": {"resultType": "streams", "result": [
        {"stream": ["not", "a", "mapping"], "values": [["1700000000123456789", "never"]]}]}})  # fmt: skip
    r = api.client(token=token).get("/api/federation/logs", params={"since": "2023-11-14T22:13:20Z"})
    assert r.status_code == 200
    body = r.json()
    assert body["items"] == [] and body["truncated"] is True


def test_logs_truncates_at_the_limit_and_cursors_on_the_last_item(cli, monkeypatch):
    api = make_api(cli)
    _role(api, "spoke")
    token = _token(api)
    _loki(api)
    _query(monkeypatch, _loki_answer(["1700000000123456789", "a"], ["1700000001123456789", "b"],
                                     ["1700000002123456789", "c"]))  # fmt: skip
    body = api.client(token=token).get(
        "/api/federation/logs", params={"since": "2023-11-14T22:13:20Z", "limit": 2}
    ).json()  # fmt: skip
    assert [i["line"] for i in body["items"]] == ["a", "b"]
    assert body["truncated"] is True
    assert body["next_since"].startswith("2023-11-14T22:13:21")
