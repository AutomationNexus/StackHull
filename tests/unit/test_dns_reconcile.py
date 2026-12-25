"""The DNS reconcile against an in-memory Cloudflare zone behind the opener seam."""

from __future__ import annotations

import io
import json
import urllib.error
import logging
from types import SimpleNamespace

import pytest
from _dns_helpers import PANEL, TOKEN, V4, Z, Zone, client, contents, go, proven, setup, tag
from _forward_helpers import A6, Host, widen

from stackhull.core import naming
from stackhull.core.jobs import JobConflict, JobEvent
from stackhull.core.scheduler import Interval
from stackhull.dns import facts as F
from stackhull.dns import reconcile, store
from stackhull.dns.cloudflare import TOKEN_SECRET, CloudflareClient
from stackhull.net import forward


@pytest.fixture(autouse=True)
def _wide(monkeypatch):
    widen(monkeypatch)


@pytest.fixture
def rt(bundled):
    return setup(bundled)


def test_off_mode_makes_no_call_at_all(rt):
    rt.store.update("dns", {"mode": "off"}, actor="operator")
    zone, fetched = Zone(), []
    res = go(rt, zone, fetch=lambda url: fetched.append(url) or "")
    assert res.status == "skipped" and zone.calls == [] and fetched == []


def test_no_domain_or_no_token_skips(rt):
    assert reconcile.run(rt).reason == "no token"
    rt.store.update("edge", {"domain": None}, actor="operator")
    assert reconcile.run(rt).reason == "no domain"


def test_review_mode_writes_nothing_and_queues(rt):
    rt.store.update("dns", {"mode": "review"}, actor="operator")
    zone = Zone()
    res = go(rt, zone)
    assert zone.writes() == [] and res.applied == 0 and res.backup_id is None
    queued = store.list_pending(rt.db)
    assert sorted(p.action for p in queued) == ["create", "create"] and res.queued == 2
    assert all("review mode" in p.reason for p in queued)


def test_auto_writes_cs_records_with_a_backup_first_and_never_touches_foreign(rt):
    zone = Zone()
    zone.add("f1", "TXT", Z, "google-site-verification=abc")
    zone.add("f2", "A", PANEL, "198.51.100.9")  # a foreign A where StackHull wants one: adopt, in review
    seen = []
    zone.on_write = lambda: seen.append(len(store.list_backups(rt.db)))
    res = go(rt, zone)
    assert seen and seen[0] == 1  # the backup exists before the first write
    assert all(not path.endswith(("/f1", "/f2")) for _, path, _ in zone.writes())
    assert zone.records["f2"]["content"] == "198.51.100.9" and zone.records["f2"]["comment"] is None
    assert [(m, b["type"]) for m, _, b in zone.writes()] == [("POST", "AAAA")]
    assert zone.records["n1"]["comment"] == tag("panel") and zone.records["n1"]["proxied"] is False
    assert [p.action for p in store.list_pending(rt.db)] == ["adopt"] and res.status == "ok"
    backup = store.get_backup(rt.db, res.backup_id)
    assert backup.reason == "pre-apply" and backup.record_count == 2


def test_second_run_is_a_no_op(rt):
    zone = Zone()
    assert go(rt, zone).applied == 2
    assert contents(zone) == [("A", V4), ("AAAA", A6)]
    before = len(zone.writes())
    res = go(rt, zone)
    assert len(zone.writes()) == before and res.applied == 0 and res.backup_id is None and res.queued == 0


def test_the_same_machine_moves_its_records_only_after_a_good_test_at_the_new_address(rt):
    zone, new = Zone(), "198.51.100.60"
    go(rt, zone)
    go(rt, zone, v4=new, ok=False)  # the test at the new address gives no answer
    assert ("A", V4) in contents(zone) and ("A", new) not in contents(zone)
    go(rt, zone, v4=new)
    assert contents(zone) == [("A", new), ("AAAA", A6)]


def at(rt, *good):
    """A prober whose ports answer only at the ``good`` addresses."""
    return type("P", (forward.Prober,), {"inside": lambda self, t, addrs, *a: any(x in good for x in addrs) or None})(
        rt, rt.host)  # fmt: skip


def moved_run(rt, zone, v4, *good):
    return reconcile.run(rt, client=client(zone), prober=at(rt, *good), fetch=lambda url: f"ip={v4}\n")


NEW = "198.51.100.60"


@pytest.mark.parametrize("v6", [True, False])
def test_a_new_address_that_never_answers_waits_for_review_and_can_be_approved(rt, monkeypatch, v6):
    monkeypatch.setattr(F, "FAIL_GAP_S", 0)
    monkeypatch.setattr(forward, "expected_leaves", lambda rt: {"leaf"})
    if not v6:
        rt.store.update("network", {"v6_mode": "off"}, actor="operator")
    rest = [("AAAA", A6)] if v6 else []
    zone = Zone()
    moved_run(rt, zone, V4, V4)
    first = None
    for n in range(5):  # unknown at first, a failed proof from the third miss on
        res = moved_run(rt, zone, NEW, *([V4] if n == 0 else []))  # the old line goes away after the first run
        assert res.applied == 0 and contents(zone) == [("A", V4), *rest]
        [row] = store.list_pending(rt.db)
        assert row.action == "update" and json.loads(row.record_json)["record"]["content"] == NEW
        assert "Not done by itself" in row.reason and ("of no use" in row.reason) == (n > 0)
        first = first or row.id
        assert row.id == first  # one row for the whole time, with the text of the last run
    assert PANEL in res.survey.want.v6_only
    assert reconcile.apply_pending(rt, [first], client=client(zone)).applied == 1
    for _ in range(3):  # the test goes on failing: what was approved is not offered for deletion
        moved_run(rt, zone, NEW)
        assert store.list_pending(rt.db) == [] and contents(zone) == [("A", NEW), *rest]
    moved_run(rt, zone, "198.51.100.61")  # and the next change of the address is offered as before
    assert [p.action for p in store.list_pending(rt.db)] == ["update"]


def test_review_mode_never_offers_the_only_live_address_while_the_aaaa_waits(rt, monkeypatch):
    monkeypatch.setattr(F, "FAIL_GAP_S", 0)
    rt.store.update("dns", {"mode": "review"}, actor="operator")
    zone = Zone()
    zone.add("c1", "A", PANEL, V4, tag("app:old"))  # an old address under another source: a delete, not an update

    def queued():
        for _ in range(3):
            res = moved_run(rt, zone, NEW)
        assert PANEL in res.survey.want.v6_only and zone.writes() == []
        rows = [(p.action, json.loads(p.record_json)["record"]) for p in store.list_pending(rt.db)]
        return sorted((a, r["type"]) for a, r in rows if r["name"] == PANEL)

    assert queued() == [("create", "AAAA")]
    zone.add("c2", "AAAA", PANEL, A6, tag("panel"))
    assert queued() == [("delete", "A")]


def test_a_new_address_that_answers_later_moves_by_itself_and_one_that_changes_back_leaves_nothing(rt):
    zone = Zone()
    moved_run(rt, zone, V4, V4)
    moved_run(rt, zone, NEW)
    assert len(store.list_pending(rt.db)) == 1
    moved_run(rt, zone, V4)  # back, with no answer either: the record is right as it is
    assert store.list_pending(rt.db) == [] and contents(zone) == [("A", V4), ("AAAA", A6)]
    moved_run(rt, zone, NEW)
    assert len(store.list_pending(rt.db)) == 1
    moved_run(rt, zone, NEW, NEW)
    assert store.list_pending(rt.db) == [] and contents(zone) == [("A", NEW), ("AAAA", A6)]


def test_a_manual_nat_row_takes_the_name_over_from_an_unproven_a(rt):
    zone = Zone()
    moved_run(rt, zone, V4, V4)
    store.add_manual(rt.db, name=PANEL.split(".")[0], kind="host", v4_mode="nat")
    moved_run(rt, zone, NEW)
    assert ("A", NEW) in contents(zone)
    rows = [(p.action, json.loads(p.record_json)["record"]["content"]) for p in store.list_pending(rt.db)]
    assert ("delete", V4) in rows  # the old record is offered for removal, not kept beside the new one


def test_the_reason_of_a_waiting_delete_follows_the_new_record_and_the_queue_row_stays(rt):
    zone = Zone()
    moved_run(rt, zone, V4, V4)
    rt.store.update("dns", {"mode": "review"}, actor="operator")
    store.add_manual(rt.db, name=PANEL.split(".")[0], kind="host", v4_mode="nat")

    def row(action, content):
        moved_run(rt, zone, NEW)
        [p] = [p for p in store.list_pending(rt.db) if p.action == action and content in p.record_json]
        return p

    was = row("delete", V4)
    store.set_pending_reason(rt.db, was.id, "delete A: no longer wanted")  # queued before the text was added
    now = row("delete", V4)
    assert now.id == was.id and now.record_json == was.record_json and "approve the new record first" in now.reason
    assert reconcile.apply_pending(rt, [row("create", NEW).id], client=client(zone)).applied == 1
    now = row("delete", V4)
    assert now.id == was.id and "approve" not in now.reason


class Strict(Zone):
    """Refuses an identical address record as Cloudflare does; ``keep``: record ids whose delete fails."""

    keep = ()

    def __call__(self, req, timeout=None):
        method, body = req.get_method(), json.loads(req.data) if req.data else {}
        twin = any((r["type"], r["name"], r["content"]) == (body.get("type"), body.get("name"), body.get("content"))
                   for r in self.records.values())  # fmt: skip
        if (method == "POST" and twin) or (method == "DELETE" and req.full_url.rsplit("/", 1)[-1] in self.keep):
            self.calls.append((method, "refused", None))
            raise urllib.error.HTTPError(req.full_url, 400, "bad", {}, io.BytesIO(b'{"success": false, "errors": []}'))
        return super().__call__(req, timeout)


def identical(rt, mode="review"):
    """An IPv4-only name whose A a new ``nat`` row takes over at the same address; the zone and the queue rows."""
    rt.store.update("network", {"v6_mode": "off"}, actor="operator")
    zone = Strict()
    moved_run(rt, zone, V4, V4)
    rt.store.update("dns", {"mode": mode}, actor="operator")
    store.add_manual(rt.db, name=PANEL.split(".")[0], kind="host", v4_mode="nat")
    moved_run(rt, zone, V4, V4)
    zone.calls.clear()
    return zone, {p.action: p for p in store.list_pending(rt.db) if V4 in p.record_json}


def test_an_identical_record_is_replaced_when_its_delete_and_the_create_are_approved_together(rt):
    zone, rows = identical(rt)
    assert "together with the new record" in rows["delete"].reason
    res = reconcile.apply_pending(rt, [p.id for p in rows.values()], client=client(zone))
    assert (res.applied, res.skipped, res.failed) == (2, 0, 0)
    assert [c[0] for c in zone.writes()] == ["DELETE", "POST"] and contents(zone) == [("A", V4)]
    [rec] = [r for r in zone.records.values() if r["name"] == PANEL]
    assert "[manual:" in rec["comment"]
    moved_run(rt, zone, V4, V4)
    assert store.list_pending(rt.db) == []


def test_in_auto_mode_a_run_follows_the_approved_delete_and_writes_the_new_record(rt, monkeypatch):
    submitted = []
    monkeypatch.setattr(rt.runner, "submit", lambda kind, params, *, actor: submitted.append((kind, params, actor)))
    zone, rows = identical(rt, mode="auto")
    assert list(rows) == ["delete"]  # the create was tried and refused: it does not wait in the queue
    assert reconcile.apply_pending(rt, [rows["delete"].id], client=client(zone)).applied == 1
    assert submitted == [(reconcile.KIND, {"source": "trigger"}, "system")] and contents(zone) == []
    moved_run(rt, zone, V4, V4)
    assert contents(zone) == [("A", V4)] and store.list_pending(rt.db) == []


def test_only_a_deleted_address_record_starts_a_run(rt, monkeypatch):
    submitted = []

    def busy(kind, params, *, actor):
        submitted.append(kind)
        raise JobConflict("a run is queued", 1)

    monkeypatch.setattr(rt.runner, "submit", busy)
    zone, rows = identical(rt)
    [old] = zone.records
    zone.keep = (old,)
    assert reconcile.apply_pending(rt, [rows["delete"].id], client=client(zone)).failed == 1 and submitted == []
    zone.keep = ()
    zone.add("t1", "TXT", f"old.{Z}", "x", tag("panel"))
    moved_run(rt, zone, V4, V4)
    [txt] = [p for p in store.list_pending(rt.db) if p.live_id == "t1"]
    assert reconcile.apply_pending(rt, [txt.id], client=client(zone)).applied == 1 and submitted == []
    [gone] = [p for p in store.list_pending(rt.db) if p.action == "delete"]
    assert reconcile.apply_pending(rt, [gone.id], client=client(zone)).applied == 1  # a queued run is no failure
    assert submitted == [reconcile.KIND]


@pytest.mark.parametrize("how", ["fails", "skipped"])
def test_an_identical_record_that_was_not_deleted_keeps_its_place_and_the_create_waits(rt, how):
    zone, rows = identical(rt)
    [old] = [i for i, r in zone.records.items() if r["name"] == PANEL]
    if how == "fails":
        zone.keep = (old,)
    else:
        zone.records[old]["ttl"] = 1234  # changed since review
    res = reconcile.apply_pending(rt, [p.id for p in rows.values()], client=client(zone))
    assert res.applied == 0 and "POST" not in [c[0] for c in zone.calls] and contents(zone) == [("A", V4)]
    assert {p.id for p in rows.values()} <= {p.id for p in store.list_pending(rt.db)}
    assert len(res.rows) == 2 and all(r["status"] in ("failed", "skipped") and r["reason"] for r in res.rows)


def test_an_identical_record_makes_a_create_approved_alone_stale(rt):
    zone, rows = identical(rt)
    res = reconcile.apply_pending(rt, [rows["create"].id], client=client(zone))
    assert [r["reason"] for r in res.rows] == ["changed since review"] and zone.writes() == []


def test_a_removed_nat_row_never_costs_an_ipv4_only_name_its_last_address(rt, monkeypatch):
    monkeypatch.setattr(F, "FAIL_GAP_S", 0)
    rt.store.update("network", {"v6_mode": "off"}, actor="operator")
    zone = Zone()
    moved_run(rt, zone, V4, V4)
    row = store.add_manual(rt.db, name=PANEL.split(".")[0], kind="host", v4_mode="nat")
    moved_run(rt, zone, NEW)
    store.remove_manual(rt.db, row.id)
    for _ in range(4):
        moved_run(rt, zone, NEW)
    reconcile.apply_pending(rt, [p.id for p in store.list_pending(rt.db)], client=client(zone))  # approve all
    assert contents(zone) == [("A", NEW)]


def test_the_record_of_a_removed_nat_row_moves_with_the_public_address_after_an_approval(rt, monkeypatch):
    monkeypatch.setattr(F, "FAIL_GAP_S", 0)
    rt.store.update("network", {"v6_mode": "off"}, actor="operator")
    zone, last = Zone(), "198.51.100.61"
    zone.add("m1", "A", PANEL, NEW, tag("manual:1"))  # the row is gone, its record is the only one
    for _ in range(5):  # unknown at first, then a failed proof
        res = moved_run(rt, zone, last)
        [row] = store.list_pending(rt.db)
        assert (row.action, row.live_id) == ("update", "m1") and contents(zone) == [("A", NEW)]
    assert PANEL in res.survey.want.v6_only
    assert reconcile.apply_pending(rt, [row.id], client=client(zone)).applied == 1
    assert contents(zone) == [("A", last)] and "[panel]" in zone.records["m1"]["comment"]
    for good in ((), (), (last,)):  # quiet while the test fails, and once it succeeds
        writes = len(zone.writes())
        moved_run(rt, zone, last, *good)
        assert store.list_pending(rt.db) == [] and contents(zone) == [("A", last)] and len(zone.writes()) == writes


def test_an_srv_row_does_not_replan_forever_against_cloudflares_readonly_content(rt):
    store.add_manual(rt.db, name="_sip._tcp", kind="srv", value="5 5060 sip.example.com", priority=10)
    zone = Zone()
    go(rt, zone)
    srv = next(r for r in zone.records.values() if r["type"] == "SRV")
    sent = next(b for m, _, b in zone.writes() if b and b.get("type") == "SRV")
    assert srv["content"] == "10 5 5060 sip.example.com" and "content" not in sent and sent["data"]["priority"] == 10
    before = len(zone.writes())
    res = go(rt, zone)
    assert [i for i in res.plan.items if i.record.type == "SRV"] == []
    assert len(zone.writes()) == before


def test_a_proxied_owned_record_keeps_its_orange_cloud_on_a_drift_update(rt):
    zone = Zone()
    zone.add("a1", "A", PANEL, V4, tag("panel"), ttl=120, proxied=True)
    zone.add("a2", "AAAA", PANEL, A6, tag("panel"))
    s = reconcile.survey(rt, client=client(zone), prober=proven(rt), fetch=lambda url: f"ip={V4}\n")
    [item] = [i for i in s.plan.items if i.record.type == "A"]
    assert "ttl" in item.reason and item.as_dict()["proxied"] is True
    res = go(rt, zone)
    assert res.applied == 1 and zone.records["a1"]["proxied"] is True
    patch = next(b for m, _, b in zone.writes() if m == "PATCH" and b.get("type") == "A")
    assert patch["proxied"] is True


def test_an_apply_keeps_the_last_plans_counts(rt):
    zone = Zone()
    stale_cs(zone)
    go(rt, zone)
    before = json.loads(store.get_state(rt.db, reconcile.LAST_RUN))
    assert before["plan"]["class"]["review"] == 1
    [p] = store.list_pending(rt.db)
    reconcile.apply_pending(rt, [p.id], client=client(zone))
    after = json.loads(store.get_state(rt.db, reconcile.LAST_RUN))
    assert after["applied"] == 1 and after["plan"] == before["plan"]


def test_a_failed_run_does_not_reuse_the_last_plans_counts(rt):
    store.set_state(rt.db, reconcile.LAST_PLAN, json.dumps({"class": {"review": 3}, "type": {}, "kept": 0}))
    res = reconcile.run(rt, client=SimpleNamespace(zone_id=lambda zone: None), prober=proven(rt),
                        fetch=lambda url: f"ip={V4}\n")  # fmt: skip
    last = json.loads(store.get_state(rt.db, reconcile.LAST_RUN))
    assert res.status == "failed" and res.reason == "zone not found"
    assert last["plan"] == {}


def test_a_new_domain_clears_the_last_plans_counts(rt):
    zone = Zone()
    go(rt, zone)
    store.set_state(rt.db, reconcile.LAST_PLAN, json.dumps({"class": {"review": 3}, "type": {}, "kept": 0}))
    reconcile._list(rt, client(zone), f"new.{Z}")
    assert store.get_state(rt.db, reconcile.LAST_PLAN) is None


def test_write_cap_sends_the_whole_run_to_review(rt):
    rt.store.update("dns", {"write_cap": 1}, actor="operator")
    zone = Zone()
    res = go(rt, zone)
    assert zone.writes() == [] and res.queued == 2
    assert all("over write cap" in p.reason for p in store.list_pending(rt.db))


def test_stale_v4_holds_a_records(rt):
    store.add_manual(rt.db, name="nas", kind="host", v6_suffix="::1", v4_mode="nat")
    go(rt, Zone())  # caches the public v4
    zone = Zone()

    def down(url):
        raise OSError("down")

    go(rt, zone, fetch=down)
    assert all(b["type"] == "AAAA" for _, _, b in zone.writes())
    held = [json.loads(p.record_json)["record"] for p in store.list_pending(rt.db) if p.action == "create"]
    assert [(r["type"], r["name"]) for r in held] == [("A", f"nas.{Z}")]
    assert "stale" in store.list_pending(rt.db)[0].reason


def test_a_v6_prefix_change_updates_every_aaaa_in_one_run(rt):
    for n, name in enumerate(("nas", "nvr", "cam")):
        store.add_manual(rt.db, name=name, kind="host", v6_suffix=f"::{n + 1}")
    zone = Zone()
    go(rt, zone)
    assert len([r for r in zone.records.values() if r["type"] == "AAAA"]) == 4
    rt.host = Host(v6=["2001:db8:5::10"])
    calls = len(zone.calls)
    res = go(rt, zone)
    patches = [c for c in zone.calls[calls:] if c[0] == "PATCH"]
    assert len(patches) == 4 and res.queued == 0 and res.status == "ok"
    assert sorted(r["content"] for r in zone.records.values() if r["type"] == "AAAA") == [
        "2001:db8:5::1", "2001:db8:5::10", "2001:db8:5::2", "2001:db8:5::3"]


def test_a_per_item_failure_continues(rt):
    zone = Zone()
    zone.fail.add(("POST", PANEL))
    store.add_manual(rt.db, name="nas", kind="host", v6_suffix="::1")
    res = go(rt, zone)
    assert res.failed == 2 and res.applied == 1 and res.status == "partial"
    assert contents(zone, f"nas.{Z}") == [("AAAA", "2001:db8::1")]


def stale_cs(zone):
    zone.add("old1", "A", f"old.{Z}", V4, tag("app:gone"))


def test_apply_pending_deletes_an_unchanged_record_and_skips_a_changed_one(rt):
    zone = Zone()
    stale_cs(zone)
    zone.add("old2", "A", f"older.{Z}", V4, tag("app:gone2"))
    go(rt, zone)
    pend = {json.loads(p.record_json)["record"]["name"]: p for p in store.list_pending(rt.db)}
    assert set(pend) == {f"old.{Z}", f"older.{Z}"} and {p.action for p in pend.values()} == {"delete"}
    zone.records["old2"]["content"] = "192.0.2.99"  # someone edited it after the review was queued
    client = CloudflareClient(TOKEN, opener=zone, backoff=0)
    ids = [json.loads(p.record_json)["item"] for p in pend.values()]
    res = reconcile.apply_pending(rt, ids, client=client)
    assert res.applied == 1 and res.skipped == 1 and res.backup_id is not None
    assert "old1" not in zone.records and "old2" in zone.records
    assert [json.loads(p.record_json)["record"]["name"] for p in store.list_pending(rt.db)] == [f"older.{Z}"]


def test_apply_pending_adopts_a_foreign_record(rt):
    zone = Zone()
    zone.add("f2", "A", PANEL, "198.51.100.9")
    go(rt, zone)
    [p] = store.list_pending(rt.db)
    res = reconcile.apply_pending(rt, [p.id], client=CloudflareClient(TOKEN, opener=zone, backoff=0))
    assert res.applied == 1
    assert (zone.records["f2"]["content"], zone.records["f2"]["comment"]) == (V4, tag("panel"))
    assert go(rt, zone).applied == 0 and store.list_pending(rt.db) == []


def test_apply_pending_runs_deletes_before_creates(rt):
    zone = Zone()
    zone.add("c1", "CNAME", PANEL, f"elsewhere.{Z}", tag("app:old"))
    go(rt, zone)
    pend = store.list_pending(rt.db)
    assert {p.action for p in pend} == {"create", "delete"}
    res = reconcile.apply_pending(rt, [p.id for p in pend], client=CloudflareClient(TOKEN, opener=zone, backoff=0))
    assert res.failed == 0 and res.applied == len(pend)
    assert zone.writes()[0][0] == "DELETE" and "c1" not in zone.records


def test_apply_pending_skips_an_unreadable_row_and_applies_the_rest(rt):
    zone = Zone()
    stale_cs(zone)
    go(rt, zone)
    [p] = store.list_pending(rt.db)
    bad = store.queue_pending(rt.db, action="delete", record_json="{not json", reason="x", live_id="old1")
    assert bad
    bad_id = next(q.id for q in store.list_pending(rt.db) if q.id != p.id)
    res = reconcile.apply_pending(rt, [p.id, bad_id], client=CloudflareClient(TOKEN, opener=zone, backoff=0))
    assert (res.applied, res.skipped) == (1, 1) and "old1" not in zone.records


def test_apply_pending_settles_a_legacy_action_row_once_instead_of_failing_every_apply(rt):
    """A queue row with the removed ``update_foreign`` action (the SQL CHECK still allows it) is dropped, not sent."""
    zone = Zone()
    stale_cs(zone)
    go(rt, zone)
    [p] = store.list_pending(rt.db)
    with rt.db.transaction() as conn:  # an adopted or hand-edited database: nothing queues this action today
        conn.execute("INSERT INTO dns_pending(action, record_json, live_id, reason, created_at)"
                     " VALUES ('update_foreign', ?, ?, 'legacy', '2026-01-01T00:00:00Z')", (p.record_json, p.live_id))
    legacy = next(q.id for q in store.list_pending(rt.db) if q.action == "update_foreign")
    client = CloudflareClient(TOKEN, opener=zone, backoff=0)
    before = len(zone.writes())

    res = reconcile.apply_pending(rt, [legacy], client=client)

    assert (res.applied, res.failed, res.skipped) == (0, 0, 1) and res.status == "ok"  # the counts show the row
    assert res.rows[0]["status"] == "skipped" and res.rows[0]["reason"].startswith("dropped:")
    assert "no longer supported" in res.rows[0]["reason"]
    assert [q.id for q in store.list_pending(rt.db)] == [p.id]  # the legacy row is gone, the real one stays
    assert len(zone.writes()) == before and "old1" in zone.records
    assert reconcile.apply_pending(rt, [legacy], client=client).reason == "nothing approved"


def test_apply_pending_reports_busy_instead_of_waiting_forever(rt, monkeypatch):
    monkeypatch.setattr(reconcile, "LOCK_WAIT_S", 0.01)
    assert reconcile._LOCK.acquire(timeout=1)
    try:
        res = reconcile.apply_pending(rt, ["1"], client=CloudflareClient(TOKEN, opener=Zone(), backoff=0))
    finally:
        reconcile._LOCK.release()
    assert res.status == "skipped" and "in progress" in res.reason


def test_queue_sync_drops_resolved_items(rt):
    zone = Zone()
    stale_cs(zone)
    go(rt, zone)
    assert [p.action for p in store.list_pending(rt.db)] == ["delete"]
    first = store.list_pending(rt.db)[0].id
    go(rt, zone)
    assert [p.id for p in store.list_pending(rt.db)] == [first]  # a re-plan keeps the row
    zone.records.pop("old1")  # removed by hand
    res = go(rt, zone)
    assert store.list_pending(rt.db) == [] and res.dropped == 1


def test_unknown_a_keeps_the_live_a_and_a_triggered_run_counts_no_miss(rt):
    zone = Zone()
    zone.add("c1", "A", PANEL, V4, tag("panel"))
    zone.add("c2", "AAAA", PANEL, A6, tag("panel"))
    res = go(rt, zone, ok=False, count=False)  # no proof yet and an inconclusive probe: A unknown
    assert res.plan.kept == 1 and contents(zone) == [("A", V4), ("AAAA", A6)] and store.list_pending(rt.db) == []
    assert store.get_state(rt.db, "nat4_fails:443/tcp") in (None, "0")
    go(rt, zone, ok=False)
    assert store.get_state(rt.db, "nat4_fails:443/tcp") == "1"


def test_nothing_secret_reaches_logs_activity_or_state(rt, monkeypatch, caplog):
    rt.secrets.set(TOKEN_SECRET, TOKEN, kind="token")
    zone = Zone()
    zone.add("f2", "A", PANEL, "198.51.100.9")
    zone.fail.add(("POST", PANEL))
    real = CloudflareClient
    monkeypatch.setattr(reconcile, "CloudflareClient", lambda token: real(token, opener=zone, backoff=0))
    lines = []
    with caplog.at_level(logging.DEBUG):
        reconcile.run(rt, prober=proven(rt), fetch=lambda url: f"ip={V4}\n", log_line=lines.append)
        stale_cs(zone)
        reconcile.run(rt, prober=proven(rt), fetch=lambda url: f"ip={V4}\n", log_line=lines.append)
        ids = [p.id for p in store.list_pending(rt.db)]
        reconcile.apply_pending(rt, ids, log_line=lines.append)
    rows = [r["detail_json"] for r in rt.db.connection().execute("SELECT detail_json FROM activity WHERE action LIKE 'dns.%'")]
    text = "\n".join([caplog.text, *lines, *rows, store.get_state(rt.db, "last_plan"), store.get_state(rt.db, "last_run")])
    assert len(rows) == 3 and lines
    for secret in (TOKEN, Z, V4, A6, "198.51.100.9", "2001:db8"):
        assert secret not in text, secret
    assert f"{naming.PANEL_HOST_DEFAULT}.<zone>" in text or "old.<zone>" in text


# -- job, schedule, triggers ---------------------------------------------------------------------------------


def test_schedule_is_six_hours_offset_after_the_forward_check(rt):
    got = {}
    reconcile.register_schedule(SimpleNamespace(register=lambda name, trig, act: got.update(name=name, trig=trig, act=act)))
    assert got["name"] == "dns.reconcile" and got["trig"] == Interval(6 * 3600, jitter=300, offset=1800)
    rt.store.update("dns", {"mode": "off"}, actor="operator")
    assert got["act"](rt) is None  # off: no job


def test_interval_offset_delays_only_the_first_run():
    from datetime import datetime

    from stackhull.core.scheduler import Scheduler

    s = Scheduler(SimpleNamespace(settings=None))
    now = datetime(2026, 6, 1, 12, 0).astimezone()
    trig = Interval(600, offset=60)
    assert s._compute(trig, now, first=True) - now.timestamp() == 660
    assert s._compute(trig, now) - now.timestamp() == 600


def test_trigger_listener_follows_the_mode_and_the_kinds():
    submitted = []
    kinds = {1: "app.install", 2: "net.forward_check", 3: "cert.issue", 4: "app.restart"}
    runner = SimpleNamespace(get=lambda j: SimpleNamespace(kind=kinds[j]),
                             submit=lambda kind, params, actor: submitted.append((kind, params, actor)))
    rt = SimpleNamespace(runner=runner, settings=SimpleNamespace(dns=SimpleNamespace(mode="auto")))
    listen = reconcile._after(rt)
    for j in kinds:
        listen(JobEvent(j, "status", {"status": "succeeded"}))
    listen(JobEvent(1, "status", {"status": "failed"}))
    assert submitted == [("dns.reconcile", {"source": "trigger"}, "system")] * 3
    rt.settings.dns.mode = "off"
    listen(JobEvent(1, "status", {"status": "succeeded"}))
    assert len(submitted) == 3
    assert {"app.install", "app.remove", "app.redeploy", "edge.apply", "edge.set_app", "edge.recover_move",
            "net.forward_check", "cert.issue"} == set(reconcile.TRIGGERS)


def test_the_kind_is_registered_single_flight():
    from stackhull.core import jobs

    assert jobs._KINDS["dns.reconcile"].single_flight is True


def test_a_trigger_during_a_reconcile_marks_it_dirty_and_reruns_once():
    from stackhull.core.jobs import JobConflict

    submitted, busy = [], [True]
    kinds = {1: "app.install", 9: "dns.reconcile"}

    def submit(kind, params, actor):
        if busy[0]:
            raise JobConflict("dns.reconcile is already queued or running")
        submitted.append(kind)

    runner = SimpleNamespace(get=lambda j: SimpleNamespace(kind=kinds[j]), submit=submit)
    rt = SimpleNamespace(runner=runner, settings=SimpleNamespace(dns=SimpleNamespace(mode="auto")))
    listen = reconcile._after(rt)
    listen(JobEvent(1, "status", {"status": "succeeded"}))  # lands while a reconcile runs: dirty
    assert submitted == []
    busy[0] = False
    listen(JobEvent(9, "status", {"status": "succeeded"}))
    assert submitted == ["dns.reconcile"]
    listen(JobEvent(9, "status", {"status": "failed"}))  # the flag was cleared: no second re-run
    assert submitted == ["dns.reconcile"]


def test_a_review_queue_failure_still_ends_failed_with_an_activity_row(rt, monkeypatch):
    def boom(*a):
        raise RuntimeError("disk full")

    monkeypatch.setattr(reconcile, "sync_queue", boom)
    res = go(rt, Zone())
    assert res.status == "failed" and res.reason.startswith("review queue:") and res.applied == 2
    rows = rt.db.connection().execute("SELECT action FROM activity WHERE action = 'dns.reconciled'").fetchall()
    assert len(rows) == 1


def test_a_backup_failure_writes_nothing_and_ends_failed(rt, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(reconcile, "_backup", boom)
    zone = Zone()
    res = go(rt, zone)
    assert res.status == "failed" and zone.writes() == []
    assert rt.db.connection().execute("SELECT COUNT(*) FROM activity WHERE action = 'dns.reconciled'").fetchone()[0] == 1


def test_records_noted_with_the_other_spelling_are_owned_and_left_alone(rt):
    zone = Zone()
    zone.add("c1", "A", PANEL, V4, "managed by StackHull [panel]", proxied=False)
    zone.add("c2", "AAAA", PANEL, A6, "managed by StackHull [panel]", proxied=False)
    res = go(rt, zone)
    assert zone.writes() == [] and res.applied == 0 and res.queued == 0 and store.list_pending(rt.db) == []


def test_new_records_are_still_written_with_the_current_note_spelling(rt):
    zone = Zone()
    assert go(rt, zone).applied == 2
    notes = {r["comment"] for r in zone.records.values()}
    assert notes == {"managed by Stackhull [panel]"}


@pytest.mark.parametrize("field,value", [("ttl", 600), ("content", "192.0.2.77")])
def test_a_drifted_record_with_the_other_spelling_is_patched_with_the_current_note(rt, field, value):
    zone = Zone()
    zone.add("c1", "A", PANEL, V4, "managed by StackHull [panel]", proxied=False, **{field: value} if field == "ttl" else {})
    if field == "content":
        zone.records["c1"]["content"] = value
    zone.add("c2", "AAAA", PANEL, A6, "managed by StackHull [panel]", proxied=False)
    go(rt, zone)
    patched = [b for m, path, b in zone.writes() if m == "PATCH" and path.endswith("/c1")]
    assert len(patched) == 1 and patched[0]["comment"] == "managed by Stackhull [panel]"
    assert zone.records["c1"]["content"] == V4 and zone.records["c1"]["ttl"] == 300


FORMER = "managed by Formerapp [panel]"  # a previous owner's note: one word, our source charset


def restamp_zone():
    zone = Zone()
    zone.add("f1", "A", PANEL, V4, FORMER, proxied=True)
    zone.add("f2", "AAAA", PANEL, A6, FORMER, proxied=False)
    return zone


def test_only_a_restamp_adopt_carries_the_flag_in_its_queue_row(rt):
    zone = restamp_zone()
    zone.add("f3", "A", f"other.{Z}", "198.51.100.9")  # unrelated foreign: listed, not queued
    rt.store.update("dns", {"mode": "review"}, actor="operator")
    go(rt, zone)
    rows = {json.loads(p.record_json)["live"]["id"]: p for p in store.list_pending(rt.db)}
    assert set(rows) == {"f1", "f2"} and zone.writes() == []
    assert all(json.loads(p.record_json).get("restamp") is True and p.action == "adopt" for p in rows.values())
    assert all(p.reason.startswith("carries a previous owner's note (Formerapp)") for p in rows.values())
    zone.add("f9", "A", f"plain.{Z}", "198.51.100.9")
    zone.records["f1"]["content"] = "198.51.100.7"  # no longer an exact copy: a plain adopt
    go(rt, zone)
    by_live = {json.loads(p.record_json)["live"]["id"]: json.loads(p.record_json) for p in store.list_pending(rt.db)}
    assert "restamp" not in by_live["f1"] and by_live["f2"]["restamp"] is True


def test_a_restamp_patch_sends_the_new_note_alone(rt):
    zone = restamp_zone()
    go(rt, zone)
    pend = store.list_pending(rt.db)
    assert [json.loads(p.record_json).get("restamp") for p in pend] == [True, True]
    before = len(zone.calls)
    res = reconcile.apply_pending(rt, [p.id for p in pend], client=client(zone))
    assert (res.applied, res.failed, res.skipped) == (2, 0, 0)
    patches = {path.rsplit("/", 1)[1]: body for m, path, body in zone.calls[before:] if m == "PATCH"}
    assert patches == {"f1": {"comment": tag("panel")}, "f2": {"comment": tag("panel")}}
    assert (zone.records["f1"]["proxied"], zone.records["f2"]["proxied"]) == (True, False)
    backup = json.loads(store.get_backup(rt.db, res.backup_id).payload)
    assert sorted(r["comment"] for r in backup) == [FORMER, FORMER]  # the pre-apply backup holds the old notes
    after = go(rt, zone)
    assert after.applied == 0 and not [i for i in after.plan.items if i.action in ("adopt", "foreign")]
    assert store.list_pending(rt.db) == []


def test_a_restamp_whose_queued_record_no_longer_equals_the_live_one_is_skipped_unwritten(rt):
    zone = restamp_zone()
    go(rt, zone)
    p = next(p for p in store.list_pending(rt.db) if json.loads(p.record_json)["live"]["id"] == "f1")
    body = json.loads(p.record_json)
    body["record"]["ttl"] = 600  # the approved record would change the TTL: not a note-only write
    with rt.db.transaction() as conn:
        conn.execute("UPDATE dns_pending SET record_json = ? WHERE id = ?", (json.dumps(body), p.id))
    before = len(zone.calls)
    lines = []
    res = reconcile.apply_pending(rt, [p.id], client=client(zone), log_line=lines.append)
    assert (res.applied, res.skipped) == (0, 1)
    assert [c for c in zone.calls[before:] if c[0] != "GET"] == []
    assert any("skipped: the live TTL differs" in line for line in lines)
    assert [q.id for q in store.list_pending(rt.db) if q.id == p.id] == [p.id]  # stays queued


def test_a_restamp_write_refuses_a_live_record_that_is_not_an_exact_copy():
    from stackhull.dns.cloudflare import from_json
    from stackhull.dns.model import Record

    zone = Zone()
    lv = from_json({"id": "f1", "type": "A", "name": PANEL, "content": "198.51.100.9", "ttl": 300,
                    "comment": FORMER})  # fmt: skip
    with pytest.raises(reconcile.WriteRefused, match="content differs"):
        reconcile._write(client(zone), "z1", "adopt", Record("A", PANEL, V4), "f1", lv, restamp=True)
    with pytest.raises(reconcile.WriteRefused, match="unknown"):
        reconcile._write(client(zone), "z1", "adopt", Record("A", PANEL, V4), "f1", None, restamp=True)
    assert zone.calls == []


def _queued_restamp(rt, zone):
    go(rt, zone)
    return next(p for p in store.list_pending(rt.db) if json.loads(p.record_json)["live"]["id"] == "f1")


def _change_ttl(zone):
    zone.records["f1"]["ttl"] = 600


def _change_content(zone):
    zone.records["f1"]["content"] = "198.51.100.7"


def _note_other_word(zone):
    zone.records["f1"]["comment"] = "managed by Otherapp [panel]"


def _note_free_text(zone):
    zone.records["f1"]["comment"] = "hand edited"


def _note_ours(zone):
    zone.records["f1"]["comment"] = tag("panel")


def _delete(zone):
    zone.records.pop("f1")


@pytest.mark.parametrize("change", [_change_ttl, _change_content, _note_other_word, _note_free_text, _note_ours,
                                    _delete])  # fmt: skip
def test_a_restamp_is_skipped_unwritten_when_the_live_record_changed_after_queueing(rt, change):
    zone = restamp_zone()
    p = _queued_restamp(rt, zone)
    change(zone)
    before = len(zone.calls)
    res = reconcile.apply_pending(rt, [p.id], client=client(zone))
    assert (res.applied, res.skipped) == (0, 1)
    assert [c for c in zone.calls[before:] if c[0] != "GET"] == []


def test_an_adopt_without_the_restamp_flag_takes_the_plain_adopt_path(rt):
    zone = restamp_zone()
    p = _queued_restamp(rt, zone)
    body = json.loads(p.record_json)
    body.pop("restamp")
    with rt.db.transaction() as conn:
        conn.execute("UPDATE dns_pending SET record_json = ? WHERE id = ?", (json.dumps(body), p.id))
    before = len(zone.calls)
    res = reconcile.apply_pending(rt, [p.id], client=client(zone))
    assert res.applied == 1
    (patch,) = [b for m, path, b in zone.calls[before:] if m == "PATCH"]
    assert patch["content"] == V4 and patch["comment"] == tag("panel")  # the full record, not a comment alone


def test_a_restamp_row_queued_before_the_upgrade_is_requeued_and_a_rejected_one_stays_rejected(rt):
    zone = restamp_zone()
    go(rt, zone)
    rows = {json.loads(p.record_json)["live"]["id"]: p for p in store.list_pending(rt.db)}
    for p in rows.values():  # the stored bodies as an older version wrote them: no flag
        body = json.loads(p.record_json)
        body.pop("restamp")
        with rt.db.transaction() as conn:
            conn.execute("UPDATE dns_pending SET record_json = ? WHERE id = ?", (json.dumps(body), p.id))
    assert reconcile.reject_pending(rt, [rows["f2"].id]) == 1
    go(rt, zone)
    now = {json.loads(p.record_json)["live"]["id"]: p for p in store.list_pending(rt.db)}
    assert set(now) == {"f1"}  # the old-format row was dropped and queued again (row ids may be reused)
    assert json.loads(now["f1"].record_json)["restamp"] is True
    assert zone.writes() == []


def test_a_restamp_of_txt_mx_and_srv_sends_a_comment_only_body_and_keeps_the_content(rt):
    zone = Zone()
    txt = f'"v=spf1 ip4:{V4} -all"'
    zone.add("t1", "TXT", Z, txt, FORMER)
    zone.add("m1", "MX", Z, f"mail.{Z}", FORMER, priority=10)
    srv = {"priority": 0, "weight": 5, "port": 25, "target": f"mail.{Z}"}
    zone.add("s1", "SRV", f"_submission._tcp.{Z}", "0 5 25 mail", FORMER, data=srv)
    from stackhull.dns.cloudflare import from_json
    from stackhull.dns.model import Record

    before_records = {i: dict(r) for i, r in zone.records.items()}
    lives = {i: from_json(r) for i, r in before_records.items()}
    wanted = {"t1": Record("TXT", Z, lives["t1"].record.content, source="panel"),
              "m1": Record("MX", Z, f"mail.{Z}", priority=10, source="panel"),
              "s1": Record("SRV", f"_submission._tcp.{Z}", lives["s1"].record.content, data=srv, source="panel")}  # fmt: skip
    for rid, rec in wanted.items():
        reconcile._write(client(zone), "z1", "adopt", rec, rid, lives[rid], restamp=True)
    patches = [(path.rsplit("/", 1)[1], b) for m, path, b in zone.calls if m == "PATCH"]
    assert patches == [(rid, {"comment": tag("panel")}) for rid in ("t1", "m1", "s1")]
    for rid, rec in zone.records.items():
        assert {k: v for k, v in rec.items() if k != "comment"} == {
            k: v for k, v in before_records[rid].items() if k != "comment"}


def test_a_restamp_approval_by_key_skips_a_row_whose_reused_queue_id_now_holds_another_change(rt):
    """The highest re-stamp row is dropped while the list is read and a content-changing adopt takes its id."""
    zone = restamp_zone()
    zone.add("f9", "A", f"plain.{Z}", "198.51.100.9")
    go(rt, zone)
    listed = {json.loads(p.record_json)["live"]["id"]: p for p in store.list_pending(rt.db)}
    keys = [json.loads(p.record_json)["item"] for p in listed.values()]
    old = max(listed.values(), key=lambda p: p.id)
    store.drop_pending(rt.db, old.id)
    body = json.loads(old.record_json)
    body.pop("restamp")
    body["item"] = "00000000000000aa"
    body["record"]["content"] = "198.51.100.7"
    body["live"] = {**body["live"], "id": "f9", "name": f"plain.{Z}", "content": "198.51.100.9", "comment": None}
    assert store.queue_pending(rt.db, action="adopt", record_json=json.dumps(body), reason="adopt it", live_id="f9")
    (new,) = [p for p in store.list_pending(rt.db) if p.live_id == "f9"]
    assert new.id == old.id  # SQLite reused the id: an approval by queue id would now apply this row
    before = len(zone.calls)
    res = reconcile.restamp_pending(rt, keys, client=client(zone))
    assert (res.applied, res.skipped, res.failed) == (1, 1, 0)
    writes = [(m, path.rsplit("/", 1)[1], b) for m, path, b in zone.calls[before:] if m != "GET"]
    assert len(writes) == 1 and writes[0][0] == "PATCH" and writes[0][2] == {"comment": tag("panel")}
    assert writes[0][1] != "f9" and zone.records["f9"]["content"] == "198.51.100.9"
    lost = [r for r in res.rows if r["status"] == "skipped"]
    assert [r["item"] for r in lost] == [json.loads(old.record_json)["item"]]
    assert lost[0]["reason"].startswith("no longer queued")
    assert [p.id for p in store.list_pending(rt.db) if p.live_id == "f9"] == [new.id]  # untouched, still queued


def test_the_restamp_path_refuses_a_row_that_is_not_a_restamp(rt):
    zone = restamp_zone()
    p = _queued_restamp(rt, zone)
    body = json.loads(p.record_json)
    body.pop("restamp")  # the same key, now an ordinary adopt (a full PATCH on the plain path)
    with rt.db.transaction() as conn:
        conn.execute("UPDATE dns_pending SET record_json = ? WHERE id = ?", (json.dumps(body), p.id))
    before, lines = len(zone.calls), []
    res = reconcile.restamp_pending(rt, [body["item"]], client=client(zone), log_line=lines.append)
    assert (res.applied, res.skipped, res.backup_id) == (0, 1, None)
    assert [c for c in zone.calls[before:] if c[0] != "GET"] == []
    assert res.rows == [{"item": body["item"], "status": "skipped",
                         "reason": "refused: the queued adopt is not a re-stamp; review it on its own "
                                   "(`hull dns pending`)"}]  # fmt: skip
    assert any("refused: the queued adopt is not a re-stamp" in line for line in lines)
    assert [q.id for q in store.list_pending(rt.db) if q.id == p.id] == [p.id]
    assert reconcile.restamp_pending(rt, [str(p.id)], client=client(zone)).applied == 0  # a queue id never matches


def test_restoring_the_backup_taken_before_a_restamp_deletes_the_restamped_records(rt):
    from stackhull.dns import restore

    zone = restamp_zone()
    go(rt, zone)
    keys = [json.loads(p.record_json)["item"] for p in store.list_pending(rt.db)]
    res = reconcile.restamp_pending(rt, keys, client=client(zone))
    assert res.applied == 2 and res.backup_id
    back = restore.restore(rt, res.backup_id, client=client(zone))
    assert back.applied == 2 and "f1" not in zone.records and "f2" not in zone.records
