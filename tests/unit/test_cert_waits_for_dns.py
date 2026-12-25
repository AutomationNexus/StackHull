"""A certificate for a new name is ordered after its DNS record exists: the hooks, the short retry and its limit."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from _cert_helpers import StubCtx, throwaway_bundle
from _dns_helpers import A6, PANEL, V4, Z, Zone, client, go, setup, tag
from _forward_helpers import widen
from _panel_helpers import install

from stackhull import notify
from stackhull.certs import jobs, store, swap
from stackhull.certs.jobs import RECORD_TRIES, in_backoff, on_edge_applied, retry_missing_records
from stackhull.certs.preflight import dns_preflight
from stackhull.certs.store import CertStore
from stackhull.certs.verify import VerifyResult
from stackhull.core import runtime_state
from stackhull.core.jobs import JobRunner
from stackhull.dns import desired, machine, reconcile
from stackhull.dns import store as dns_store
from stackhull.dns.cloudflare import TOKEN_SECRET
from stackhull.docker.fake import FakeDocker
from stackhull.lifecycle import edge

APP = f"heimdall.{Z}"


@pytest.fixture
def rt(bundled, monkeypatch):
    """The panel with a certificate, DNS on ``auto`` with one run done, and a resolver that reads the fake zone."""
    widen(monkeypatch)
    rt = setup(bundled)
    rt.secrets.set(TOKEN_SECRET, "synthetic-token-0123456789", kind="token")
    rt.store.update("certs", {"challenge": "dns01_cloudflare", "email": "ops@example.com"}, actor="operator")
    rt.docker = FakeDocker()
    rt.docker.script_lego()
    rt.runner = JobRunner(rt)
    monkeypatch.setattr(JobRunner, "accepting", property(lambda self: True))
    monkeypatch.setattr(store, "chown", lambda *a: None)
    if os.name == "nt":  # symlinks need a privilege here
        monkeypatch.setattr(store.os, "symlink", lambda src, dst: Path(dst).write_text(src))
        monkeypatch.setattr(swap.os, "readlink", lambda p: Path(p).read_text())
    monkeypatch.setattr(edge, "apply_edge", lambda ctx, **kw: None)
    monkeypatch.setattr(store, "apply_edge", lambda ctx, **kw: None)
    monkeypatch.setattr(jobs, "health_gate", lambda *a, **kw: None)
    monkeypatch.setattr(swap, "wait_for_leaf", lambda *a, **kw: VerifyResult(True, "x", "x"))
    rt.zone, rt.asked = Zone(), []

    def resolver(name):
        rt.asked.append(name)
        return [r["content"] for r in rt.zone.records.values() if r["name"] == name and r["type"] in ("A", "AAAA")]

    monkeypatch.setattr(jobs, "dns_preflight", lambda rt_, names, **kw: dns_preflight(
        rt_, names, resolver=resolver, interfaces=lambda: {A6}, **kw))
    install(rt, "traefik", exposure="lan")  # its own host needs no certificate here
    CertStore(rt).sync_hosts()
    crt, key = throwaway_bundle((PANEL,), days=90, staging=rt.settings.certs.staging)
    n = CertStore(rt).write_version(PANEL, crt, key, (PANEL,))
    CertStore(rt).point(StubCtx(rt), PANEL, n)
    CertStore(rt).activate(PANEL, n)
    go(rt, rt.zone)
    yield rt
    rt.runner.stop(timeout=5)


def issues(rt, status="queued"):
    return [json.loads(r["params_json"])["name"] for r in rt.db.connection().execute(
        "SELECT params_json FROM jobs WHERE kind='cert.issue' AND status=? ORDER BY id", (status,))]


def work(rt):
    """Run the queued certificate jobs one after the other; return their results."""
    out = []
    for name in issues(rt):
        with rt.db.transaction() as conn:
            conn.execute("DELETE FROM jobs WHERE kind='cert.issue' AND status='queued'")
        out.append(rt.runner.run_inline("cert.issue", {"name": name, "when_due": True}, actor="system").status)
    return out


def later(rt, name=APP, **by):
    """Move the last attempt of ``name`` into the past."""
    at = (datetime.now(UTC) - timedelta(**by)).isoformat()
    with rt.db.transaction() as conn:
        conn.execute("UPDATE certs SET last_attempt_at=? WHERE name=?", (at, name))


def new_app(rt):
    install(rt, "heimdall", exposure="domain")
    on_edge_applied(rt)


def mode(rt, value):
    rt.store.update("dns", {"mode": value}, actor="operator")


def test_an_install_orders_one_certificate_after_the_dns_run_and_it_succeeds(rt):
    new_app(rt)
    assert issues(rt) == [] and rt.asked == []  # the record is still to come, and no DNS server was asked
    go(rt, rt.zone)
    assert issues(rt) == [APP]
    assert work(rt) == ["succeeded"]
    assert len(rt.docker.lego_runs) == 1 and CertStore(rt).active(APP) == 1


def test_a_finished_issue_and_its_dns_run_queue_nothing_more(rt):
    new_app(rt)
    go(rt, rt.zone)
    work(rt)
    for _ in range(3):  # a finished cert.issue starts a DNS run; every edge apply calls the hook
        go(rt, rt.zone, count=False)
        on_edge_applied(rt)
    assert issues(rt) == [] and len(rt.docker.lego_runs) == 1


def test_a_failed_order_keeps_its_24_hours_when_a_record_is_written(rt):
    new_app(rt)
    go(rt, rt.zone)
    rt.docker.script_lego(exit_code=1, stderr_tail="refused")
    assert work(rt) == ["failed"]
    rt.zone.records.clear()
    go(rt, rt.zone)  # every record is created again
    assert issues(rt) == [] and in_backoff(rt, APP)
    later(rt, hours=23)
    assert in_backoff(rt, APP) and retry_missing_records(rt) is None


def test_the_record_that_someone_else_added_releases_the_certificate(rt):
    new_app(rt)
    for i, (kind, value) in enumerate((("A", V4), ("AAAA", A6))):
        rt.zone.add(f"x{i}", kind, APP, value)  # written by hand after the last run
    go(rt, rt.zone)
    assert issues(rt) == [APP]


def test_a_name_that_gets_no_record_is_tried_once_after_the_dns_run(rt, monkeypatch):
    monkeypatch.setattr(desired, "families_for", lambda ports, facts: {"AAAA": False, "A": None})  # nothing proven
    new_app(rt)
    assert issues(rt) == []
    go(rt, rt.zone)
    assert [r for r in rt.zone.records.values() if r["name"] == APP] == []
    assert issues(rt) == [APP]


def test_a_record_that_could_not_be_written_keeps_the_certificate_waiting(rt):
    new_app(rt)
    rt.zone.fail.add(("POST", APP))
    go(rt, rt.zone)
    assert issues(rt) == []
    rt.zone.fail.clear()
    go(rt, rt.zone)
    assert issues(rt) == [APP]


def test_a_missing_record_is_tried_again_five_times_and_then_waits_24_hours(rt, monkeypatch):
    new_app(rt)
    go(rt, rt.zone)
    rt.zone.records.clear()  # the resolver still answers "no such name"
    told = []
    monkeypatch.setattr(notify, "SINKS", [lambda event, data: told.append(event)])
    assert work(rt) == ["failed"] and in_backoff(rt, APP)
    for _ in range(RECORD_TRIES):
        assert told == []  # nothing is reported while another try follows soon
        later(rt, minutes=9)
        assert retry_missing_records(rt) is None
        later(rt, minutes=11)
        assert retry_missing_records(rt) is not None
        assert work(rt) == ["failed"]
    assert told == ["cert_failed"]
    later(rt, hours=23)
    assert in_backoff(rt, APP) and retry_missing_records(rt) is None
    later(rt, hours=25)
    assert not in_backoff(rt, APP) and retry_missing_records(rt) is None  # the daily check takes over
    assert rt.docker.lego_runs == []  # no order in all this time


def test_a_short_retry_succeeds_once_the_resolver_knows_the_name(rt):
    new_app(rt)
    go(rt, rt.zone)
    kept, rt.zone.records = rt.zone.records, {}
    assert work(rt) == ["failed"]
    rt.zone.records = kept
    later(rt, minutes=11)
    retry_missing_records(rt)
    assert work(rt) == ["succeeded"]
    assert runtime_state.get(rt.db, jobs.RECORD_KEY) == {} and not in_backoff(rt, APP)


def test_a_new_record_ends_the_wait_after_a_missing_record(rt):
    install(rt, "heimdall", exposure="domain")
    CertStore(rt).sync_hosts()
    jobs.queue_issue(rt, APP)  # started by hand, before the DNS run
    assert work(rt) == ["failed"] and in_backoff(rt, APP)
    go(rt, rt.zone)
    assert issues(rt) == [APP] and work(rt) == ["succeeded"]


def test_dns_off_fails_as_before_and_waits_24_hours(rt):
    mode(rt, "off")
    new_app(rt)
    assert issues(rt) == [APP] and work(rt) == ["failed"]
    later(rt, hours=23)
    assert in_backoff(rt, APP) and retry_missing_records(rt) is None


def test_review_queues_at_once_as_before_and_again_after_the_approval(rt):
    mode(rt, "review")
    new_app(rt)
    assert issues(rt) == [APP] and work(rt) == ["failed"]
    later(rt, hours=23)
    assert in_backoff(rt, APP) and retry_missing_records(rt) is None
    go(rt, rt.zone)
    assert issues(rt) == []  # nothing was written yet
    ids = [p.id for p in dns_store.list_pending(rt.db)]
    assert reconcile.apply_pending(rt, ids, client=client(rt.zone)).applied == len(ids) > 0
    assert issues(rt) == [APP] and work(rt) == ["succeeded"]


def test_an_approval_in_auto_mode_releases_the_certificate(rt):
    rt.store.update("dns", {"write_cap": 1}, actor="operator")  # the run is over its limit: all goes to review
    new_app(rt)
    go(rt, rt.zone)
    assert issues(rt) == []
    ids = [p.id for p in dns_store.list_pending(rt.db)]
    reconcile.apply_pending(rt, ids, client=client(rt.zone))
    assert issues(rt) == [APP]


def test_the_first_certificate_of_an_install_is_still_started_by_the_operator(rt):
    with rt.db.transaction() as conn:
        conn.execute("UPDATE certs SET version=0, status='pending', domains_json='[]'")
        conn.execute("DELETE FROM activity WHERE action='cert.issued'")
    rt.zone.records.clear()
    go(rt, rt.zone)
    on_edge_applied(rt)
    assert issues(rt) == []


def test_an_unknown_record_list_queues_as_before(rt):
    dns_store.set_state(rt.db, reconcile.ADDRESSED, None)  # no run since the upgrade
    new_app(rt)
    assert issues(rt) == [APP]


def test_a_wildcard_record_answers_for_the_name(rt):
    rt.zone.add("w", "AAAA", f"*.{Z}", A6, tag("wildcard"))
    dns_store.set_state(rt.db, reconcile.ADDRESSED, json.dumps(
        {"zone": reconcile._zone_key(Z), "names": [reconcile._name_hash(f"*.{Z}")]}))
    assert reconcile.awaits_record(rt, [PANEL]) is False


def test_the_stored_list_holds_no_name_and_belongs_to_one_zone(rt):
    raw = dns_store.get_state(rt.db, reconcile.ADDRESSED)
    assert raw and Z not in raw and "stackhull" not in raw
    assert reconcile._addressed(rt, "other.example") is None


def test_during_a_machine_hold_no_certificate_waits_for_a_record_the_run_will_not_write(rt):
    """Nothing is written then, so waiting would be silent and endless: the order is made and its failure is told."""
    new_app(rt)
    assert reconcile.awaits_record(rt, [APP])
    dns_store.set_state(rt.db, machine.HOLD, "restored")
    assert not reconcile.awaits_record(rt, [APP])


def test_a_renewal_with_the_dns_challenge_goes_on_during_a_machine_hold(rt):
    dns_store.set_state(rt.db, machine.HOLD, "restored")
    before, runs = CertStore(rt).active(PANEL), len(rt.docker.lego_runs)
    got = rt.runner.run_inline("cert.issue", {"name": PANEL}, actor="operator")
    assert got.status == "succeeded" and len(rt.docker.lego_runs) == runs + 1
    assert CertStore(rt).active(PANEL) != before and machine.held(rt)
