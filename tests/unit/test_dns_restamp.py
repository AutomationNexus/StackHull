"""``hull dns restamp`` end to end: the CLI over the real API against the in-memory zone (never a live zone)."""

from __future__ import annotations

import pytest
from _api_helpers import Api
from _api_helpers import testclient_transport as transport
from _dns_helpers import A6, PANEL, V4, Zone, client, go, setup, tag, wire
from _forward_helpers import widen

from stackhull import cli as cli_pkg
from stackhull.cli import commands
from stackhull.cli.client import LocalClient
from stackhull.dns import reconcile, store

FORMER = "managed by Formerapp [panel]"


@pytest.fixture(autouse=True)
def _wide(monkeypatch):
    widen(monkeypatch)


@pytest.fixture
def zone():
    z = Zone()
    z.add("f1", "A", PANEL, V4, FORMER, proxied=True)
    z.add("f2", "AAAA", PANEL, A6, FORMER, proxied=False)
    return z


@pytest.fixture
def world(bundled, cheap_hash, monkeypatch, zone):
    monkeypatch.setattr(commands._common, "is_root", lambda: True)
    setup(bundled, mode="review")
    wire(monkeypatch, bundled, zone)
    reconcile._LAST.clear()
    go(bundled, zone)  # queues the two flagged adopts; review mode writes nothing
    api = Api(bundled)

    def run(*argv):
        local = LocalClient(8800, api.token, transport=transport(api.client()))
        return cli_pkg.main(["dns", *argv], runtime_factory=lambda: bundled, client_factory=lambda: local)

    return bundled, run


def test_the_list_makes_no_write(world, zone):
    rt, run = world
    before = len(zone.calls)
    assert run("restamp") == 0
    assert zone.calls[before:] == [] and zone.writes() == []
    assert len(store.list_pending(rt.db)) == 2


def test_apply_re_stamps_only_the_note_after_a_backup(world, zone):
    rt, run = world
    assert run("restamp", "--apply", "--yes") == 0
    assert [(m, path.rsplit("/", 1)[1]) for m, path, _ in zone.writes()] == [("PATCH", "f1"), ("PATCH", "f2")]
    assert {r["id"]: (r["content"], r["comment"], r["proxied"]) for r in zone.records.values()} == {
        "f1": (V4, tag("panel"), True), "f2": (A6, tag("panel"), False)}
    assert store.list_backups(rt.db) and store.list_pending(rt.db) == []
    nxt = go(rt, zone)
    assert not [i for i in nxt.plan.items if i.action in ("adopt", "foreign")]


def test_no_cloudflare_call_while_dns_is_off(world, zone):
    rt, run = world
    rt.store.update("dns", {"mode": "off"}, actor="operator")
    before = len(zone.calls)
    assert run("restamp", "--apply", "--yes") == 1
    assert run("restamp") == 0
    assert zone.calls[before:] == []
    assert len(store.list_pending(rt.db)) == 2
    assert reconcile.apply_pending(rt, [p.id for p in store.list_pending(rt.db)], client=client(zone)).reason \
        == "dns is off"
    assert zone.calls[before:] == []


def test_the_pending_list_flags_the_rows_a_restamp_accepts(world, zone):
    """The panel offers a restamp for exactly the flagged rows; any other queued row is not one."""
    rt, _ = world
    c = Api(rt).client()
    rows = c.get("/api/dns/pending").json()
    assert [(r["action"], r["restamp"]) for r in rows] == [("adopt", True), ("adopt", True)]
    store.queue_pending(rt.db, action="delete", record_json='{"item": "x", "restamp": true}', reason="r", live_id="f1")
    store.queue_pending(rt.db, action="adopt", record_json='{"item": "y"}', reason="r", live_id="f2")
    assert [r["restamp"] for r in c.get("/api/dns/pending").json()] == [True, True, False, False]
    r = c.post("/api/dns/pending/restamp", json={"items": [r["item"] for r in rows]})
    assert r.status_code == 200 and r.json()["applied"] == 2
