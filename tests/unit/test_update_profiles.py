"""Phase 4: the per-app update profile -- pinned, notify, safe (the schedule) and manual (quiet)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from _api_helpers import make_api
from _lifecycle_helpers import write_app
from test_updates_check import NEW, OLD, FakeClient, deploy

from stackhull import notify
from stackhull.lifecycle import attention, records
from stackhull.updates import check, policy

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


@pytest.fixture
def api(cli, cheap_hash, tmp_path):
    root = tmp_path / "apps"
    write_app(root, "traefik")
    path = root / "traefik" / "app.yml"
    path.write_text(path.read_text(encoding="utf-8").replace("group: manage", "group: builtin"), encoding="utf-8")
    api = make_api(cli, apps={"a": {}})
    deploy(api.rt, "a", {"main": ("example.test/a", "1", OLD)})
    return api


@pytest.fixture
def events(monkeypatch):
    got: list = []
    monkeypatch.setattr(notify, "SINKS", [lambda event, data: got.append((event, data))])
    return got


def test_the_profile_derives_from_the_toggle_and_a_stored_one_wins(api):
    rt = api.rt
    assert policy.profile_of(rt, "a") == "safe"  # the test fixture's app row defaults the toggle on
    records.set_auto_update(rt.db, "a", False)
    assert policy.profile_of(rt, "a") == "notify"
    records.set_update_profile(rt.db, "a", "manual")
    assert policy.profile_of(rt, "a") == "manual"
    assert records.get_app(rt.db, "a").auto_update is False
    records.set_update_profile(rt.db, "a", "safe")
    assert records.get_app(rt.db, "a").auto_update is True


def test_a_pinned_app_is_not_requested_and_stores_no_offer(api):
    records.set_update_profile(api.rt.db, "a", "pinned")
    client = FakeClient({})
    assert check.check_app(api.rt, "a", client=client) == []
    assert client.refs == []


def test_a_manual_app_stores_its_offer_but_never_announces(api, events):
    records.set_update_profile(api.rt.db, "a", "manual")
    results = check.check_app(api.rt, "a", client=FakeClient({"example.test/a:1": NEW}))
    assert results[0].result == "available"
    assert [e for e in events if e[0] == "update_available"] == []


def test_a_notifying_app_announces_its_offer(api, events):
    records.set_update_profile(api.rt.db, "a", "notify")
    check.check_app(api.rt, "a", client=FakeClient({"example.test/a:1": NEW}))
    assert [e[0] for e in events if e[0] == "update_available"] == ["update_available"]


def test_attention_ignores_a_quiet_app(api):
    with api.rt.db.transaction() as conn:
        conn.execute("INSERT INTO updates(app_id, container, image, tag, available_digest)"
                     " VALUES ('a','main','example.test/a','1',?)", (NEW,))  # fmt: skip
    ctx = attention.Ctx(api.rt, NOW)
    assert [i.id for i in attention._update_available(ctx)] == ["update.available"]
    records.set_update_profile(api.rt.db, "a", "manual")
    assert attention._update_available(attention.Ctx(api.rt, NOW)) == []


def test_the_api_sets_a_profile_and_keeps_the_toggle_in_step(api):
    with api.rt.db.transaction() as conn:
        conn.execute("INSERT INTO updates(app_id, container, image, tag, available_digest)"
                     " VALUES ('a','main','example.test/a','1',?)", (NEW,))  # fmt: skip
    c = api.client()
    r = c.put("/api/updates/policy/a", json={"profile": "manual"})
    assert r.status_code == 200 and r.json() == {"app": "a", "auto_update": False, "profile": "manual"}
    row = c.get("/api/updates").json()[0]
    assert row["profile"] == "manual" and row["auto_update_app"] is False
    assert c.put("/api/updates/policy/a", json={"profile": "safe"}).json()["auto_update"] is True


def test_pinning_drops_the_stored_offer(api):
    with api.rt.db.transaction() as conn:
        conn.execute("INSERT INTO updates(app_id, container, image, tag, available_digest)"
                     " VALUES ('a','main','example.test/a','1',?)", (NEW,))  # fmt: skip
    assert api.client().put("/api/updates/policy/a", json={"profile": "pinned"}).status_code == 200
    assert api.rt.db.connection().execute("SELECT COUNT(*) FROM updates WHERE app_id='a'").fetchone()[0] == 0


@pytest.mark.parametrize("body", [{}, {"profile": "safe", "auto_update": True}, {"profile": "sometimes"}])
def test_the_body_needs_exactly_one_known_value(api, body):
    assert api.client().put("/api/updates/policy/a", json=body).status_code == 422
