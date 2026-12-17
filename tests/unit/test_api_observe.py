"""The observe sync route: a conflict without Prometheus, else one queued links sync."""

from __future__ import annotations

import pytest
from _api_helpers import make_api

from stackhull.links import reconcile
from stackhull.lifecycle import records


@pytest.fixture
def api(cli, monkeypatch):
    api = make_api(cli)
    synced: list[str] = []
    monkeypatch.setattr(reconcile, "request_sync", lambda rt, actor="operator": synced.append(actor) or 7)
    api.synced = synced
    return api


def test_sync_needs_prometheus(api):
    assert api.client().post("/api/observe/sync").status_code == 409
    assert api.synced == []


def test_sync_queues_one_links_sync(api):
    records.upsert_app(api.rt.db, "prometheus", options={}, exposure="internal", auth_mode="sso")
    records.mark_installed(api.rt.db, "prometheus", 1)
    r = api.client().post("/api/observe/sync")
    assert r.status_code == 200 and r.json() == {"queued": True, "job_id": 7}
    assert api.synced == ["operator"]
