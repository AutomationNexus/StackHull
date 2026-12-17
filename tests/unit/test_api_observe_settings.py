"""``PUT /api/settings/observe``: validated whole, a change queues a links sync, a stale credential is dropped."""

from __future__ import annotations

import json

import pytest
from _api_helpers import make_api

from stackhull.lifecycle import observe_sync
from stackhull.links import reconcile

NODE = {"id": "web-1", "kind": "node", "address": "10.0.0.5:9100"}
BEARER = {"id": "web-2", "kind": "node", "address": "web-2.example.com", "auth": "bearer"}
PVE = {"id": "pve-a", "kind": "pve", "address": "192.168.1.20", "pve_user": "monitor@pve", "pve_key_name": "hull"}


@pytest.fixture
def api(cli, monkeypatch):
    a = make_api(cli)
    a.syncs = []
    monkeypatch.setattr(reconcile, "request_sync", lambda rt, actor="operator": a.syncs.append(actor) or 1)
    return a


def put(api, body):
    return api.client().put("/api/settings/observe", json=body)


def test_the_group_reads_back_with_the_default_port_and_a_change_queues_one_sync(api):
    r = put(api, {"targets": [NODE, PVE]})
    assert r.status_code == 200, r.text
    values = r.json()["values"]
    assert [t["address"] for t in values["targets"]] == ["10.0.0.5:9100", "192.168.1.20:8006"]
    assert api.syncs == ["operator"]
    assert put(api, {"targets": [NODE, PVE]}).status_code == 200
    assert api.syncs == ["operator"]  # nothing changed: nothing to sync
    assert api.client().get("/api/settings/observe").json()["values"]["scrape_interval_s"] == 60


@pytest.mark.parametrize("bad", [
    {"targets": [{**NODE, "address": "http://10.0.0.5:9100/metrics"}]},
    {"targets": [{**NODE, "metrics_path": "/a b"}]},
    {"targets": [NODE, NODE]},
    {"targets": [{**NODE, "password": "hull_TEST_secret"}]},
    {"scrape_interval_s": 5},
])  # fmt: skip
def test_invalid_input_is_refused_and_never_stored(api, bad):
    r = put(api, bad)
    assert r.status_code == 422 and r.json()["code"] == "validation_error"
    assert "hull_TEST_secret" not in r.text
    assert api.rt.store.get("observe").targets == [] and api.syncs == []


def test_a_removed_or_re_pointed_target_loses_its_credential(api):
    other = {**BEARER, "id": "web-3"}
    assert put(api, {"targets": [BEARER, other, PVE]}).status_code == 200
    for target_id in ("web-2", "web-3", "pve-a"):
        api.rt.secrets.set(observe_sync.secret_name(target_id), f"hull_TEST_{target_id}", kind="api_key")
    moved = {**other, "address": "elsewhere.example.com"}
    r = put(api, {"targets": [moved, {**PVE, "name": "Lab PVE"}]})  # web-2 removed, web-3 re-pointed
    assert r.status_code == 200, r.text
    assert not api.rt.secrets.exists("observe-target-web-2")
    assert not api.rt.secrets.exists("observe-target-web-3")
    assert api.rt.secrets.get("observe-target-pve-a").reveal() == "hull_TEST_pve-a"  # a name change keeps it


@pytest.mark.parametrize("change", [{"auth": "none"}, {"kind": "pve", "pve_user": "monitor@pve", "pve_key_name": "hull"}])
def test_an_auth_or_kind_change_drops_the_credential(api, change):
    assert put(api, {"targets": [BEARER]}).status_code == 200
    api.rt.secrets.set("observe-target-web-2", "hull_TEST_x", kind="api_key")
    changed = {**{k: v for k, v in BEARER.items() if not (change.get("kind") == "pve" and k == "auth")}, **change}
    assert put(api, {"targets": [changed]}).status_code == 200
    assert not api.rt.secrets.exists("observe-target-web-2")


@pytest.mark.parametrize(("target", "change"), [
    (BEARER, {"scheme": "https"}),
    ({**BEARER, "scheme": "https"}, {"scheme": "http"}),
    ({**BEARER, "scheme": "https"}, {"tls_verify": False}),
    (PVE, {"verify_ssl": False}),
])  # fmt: skip
def test_a_transport_change_drops_the_credential(api, target, change):
    assert put(api, {"targets": [target]}).status_code == 200
    name = observe_sync.secret_name(target["id"])
    api.rt.secrets.set(name, "hull_TEST_x", kind="api_key")
    assert put(api, {"targets": [{**target, **change}]}).status_code == 200
    assert not api.rt.secrets.exists(name)


def test_a_stale_credential_is_gone_before_the_new_list_is_saved(api, monkeypatch):
    assert put(api, {"targets": [BEARER]}).status_code == 200
    api.rt.secrets.set("observe-target-web-2", "hull_TEST_x", kind="api_key")
    seen = []
    real = api.rt.store.update

    def update(group, patch, **kw):
        seen.append(api.rt.secrets.exists("observe-target-web-2"))
        return real(group, patch, **kw)

    monkeypatch.setattr(api.rt.store, "update", update)
    assert put(api, {"targets": [{**BEARER, "address": "elsewhere.example.com"}]}).status_code == 200
    assert seen == [False]  # already deleted when the new address was saved


def test_a_save_that_fails_after_the_credentials_went_logs_which_ones(api, monkeypatch, caplog):
    assert put(api, {"targets": [BEARER]}).status_code == 200
    api.rt.secrets.set("observe-target-web-2", "hull_TEST_x", kind="api_key")

    def update(group, patch, **kw):
        raise RuntimeError("disk full")

    monkeypatch.setattr(api.rt.store, "update", update)
    caplog.set_level("WARNING")
    try:
        r = put(api, {"targets": [{**BEARER, "address": "elsewhere.example.com"}]})
    except RuntimeError:
        pass  # the test client may re-raise instead of answering 500
    else:
        assert r.status_code == 500
    assert not api.rt.secrets.exists("observe-target-web-2")
    text = caplog.text
    assert "not saved" in text and "web-2" in text and "hull_TEST_x" not in text


def test_a_refused_patch_deletes_no_credential(api):
    assert put(api, {"targets": [BEARER]}).status_code == 200
    api.rt.secrets.set("observe-target-web-2", "hull_TEST_x", kind="api_key")
    r = put(api, {"targets": [{**BEARER, "address": "127.0.0.1"}]})
    assert r.status_code == 422 and "loopback" in r.text
    assert api.rt.secrets.exists("observe-target-web-2")


def test_a_failed_sync_request_never_fails_the_write(api, monkeypatch):
    def boom(rt, actor="operator"):
        raise RuntimeError("queue down")

    monkeypatch.setattr(reconcile, "request_sync", boom)
    assert put(api, {"targets": [NODE]}).status_code == 200
    assert [t.id for t in api.rt.store.get("observe").targets] == ["web-1"]


def test_a_stored_target_the_current_rules_refuse_is_dropped_and_its_id_starts_without_a_credential(api):
    """A target an older release stored (a link-local address) is left out on load; added again, the id gets no
    leftover credential from the host it used to name, and the sync never scrapes the dropped one."""
    assert put(api, {"targets": [NODE, BEARER]}).status_code == 200
    api.rt.secrets.set("observe-target-web-2", "hull_TEST_old", kind="api_key")
    stored = api.rt.store.get("observe").model_dump()
    stored["targets"][1]["address"] = "169.254.10.20:9100"
    with api.rt.db.connection() as conn:
        conn.execute("UPDATE settings SET value_json = ? WHERE key = 'observe'", (json.dumps(stored),))
    r = api.client().get("/api/settings/observe")
    assert r.status_code == 200, r.text
    assert [t["id"] for t in r.json()["values"]["targets"]] == ["web-1"]
    assert "web-2" not in observe_sync._desired(api.rt, set())
    r = put(api, {"targets": [NODE, BEARER]})  # added again, now with a DNS name
    assert r.status_code == 200, r.text
    assert not api.rt.secrets.exists("observe-target-web-2")
