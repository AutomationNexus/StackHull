"""Per-host certificates: desired rows, sync/retire/prune, refusals, preferred default, jobs, AdGuard, API."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from _api_helpers import make_api
from _cert_helpers import StubCtx, add_app, cert_runtime, throwaway_bundle
from _forward_helpers import with_domain
from _panel_helpers import install
from _render_helpers import FIXTURES
from cryptography.hazmat.primitives import serialization

from stackhull.certs import adguard_dot, jobs, store, swap, tlsa_keys
from stackhull.certs.adguard_dot import check_adguard_dot
from stackhull.certs.jobs import daily_check, needs_issue, on_edge_applied
from stackhull.certs.store import DEFAULT, CertStore, render_tls_all, tls_provider
from stackhull.core import activity
from stackhull.core.checks import CheckContext, CheckResult
from stackhull.core.db import Database, load_migrations
from stackhull.core.jobs import JobRunner
from stackhull.docker.fake import FakeDocker
from stackhull.lifecycle import edge, external_routes, records
from stackhull.render.files import RenderError
from stackhull.certs.verify import VerifyResult

TOKEN = "cf-test-token-0123456789-abcdef"  # obviously fake  # noqa: S105
PANEL = "stackhull.example.com"


@pytest.fixture
def rt(life, tmp_path, monkeypatch):
    rt = cert_runtime(life, tmp_path, monkeypatch)
    rt.docker = FakeDocker()
    rt.runner = JobRunner(rt)
    rt.applies = []
    monkeypatch.setattr(store, "chown", lambda *a: None)
    if os.name == "nt":
        monkeypatch.setattr(store.os, "symlink", lambda src, dst: Path(dst).write_text(src))
        monkeypatch.setattr(swap.os, "readlink", lambda p: Path(p).read_text())
    monkeypatch.setattr(jobs, "dns_preflight", lambda rt_, names, **kw: [CheckResult("certs.dns", "ok", "fine")])
    monkeypatch.setattr(edge, "apply_edge", lambda ctx, **kw: rt.applies.append(kw))
    monkeypatch.setattr(store, "apply_edge", lambda ctx: rt.applies.append({"point": True}))
    monkeypatch.setattr(swap, "wait_for_leaf", lambda *a, **kw: VerifyResult(True, "x", "x"))
    rt.docker.script_lego()
    yield rt
    rt.runner.stop(timeout=5)


@pytest.fixture
def accepting(monkeypatch):
    monkeypatch.setattr(JobRunner, "accepting", property(lambda self: True))
    return True


def cert_queued(rt):
    rows = rt.db.connection().execute(
        "SELECT params_json FROM jobs WHERE kind='cert.issue' ORDER BY id").fetchall()
    return [json.loads(r["params_json"]) for r in rows]


def all_queued(rt):
    return [j.kind for j in rt.runner.list(status="queued")]


def seed(rt, name=DEFAULT, names=None, days=90, staging=None):
    """Write, point and activate one version (no lego, no network)."""
    if names is None:
        names = (PANEL,) if name == DEFAULT else (name,)
    names = tuple(names)
    staging = rt.settings.certs.staging if staging is None else staging
    crt, key = throwaway_bundle(names, days=days, staging=staging)
    certstore = CertStore(rt)
    n = certstore.write_version(name, crt, key, names)
    certstore.point(StubCtx(rt), name, n)
    certstore.activate(name, n)
    return key


# --------------------------------------------------------------- desired_hosts


def test_desired_hosts_panel_dashboard_and_routes(rt):
    certstore = CertStore(rt)
    assert certstore.desired_hosts() == {PANEL: (PANEL,)}
    rt.settings = rt.settings.model_copy(update={
        "edge": rt.settings.edge.model_copy(update={"traefik_dashboard": True})})
    desired = certstore.desired_hosts()
    assert list(desired) == [PANEL, "traefik.example.com"]
    external_routes.create_route(rt, "nas", "http://192.0.2.10:8080", trigger=False)
    external_routes.create_route(rt, "off", "http://192.0.2.11:8080", enabled=False, trigger=False)
    desired = certstore.desired_hosts()
    assert desired.get("nas.example.com") == ("nas.example.com",)
    assert desired.get("off.example.com") is None


def test_desired_hosts_is_empty_without_edge_domain(rt):
    rt.settings = rt.settings.model_copy(update={
        "edge": rt.settings.edge.model_copy(update={"domain": None})})
    assert CertStore(rt).desired_hosts() == {}


def test_desired_hosts_apps_consumers_and_adguard(bundled):
    with_domain(bundled)
    install(bundled, "adguard", exposure="domain")
    install(bundled, "stalwart", exposure="domain")
    install(bundled, "heimdall", exposure="domain")
    install(bundled, "sftpgo", exposure="internal")
    install(bundled, "qbittorrent", exposure="lan")
    bundled.store.update("certs", {"challenge": "dns01_cloudflare"}, actor="operator")
    desired = CertStore(bundled).desired_hosts()
    # stable order: panel first, then apps sorted by certificate name
    assert list(desired) == [PANEL, "adguard.example.com", "heimdall.example.com", "stalwart.example.com"]
    assert desired["adguard.example.com"] == ("adguard.example.com", "*.adguard.example.com")
    assert desired["stalwart.example.com"] == (
        "stalwart.example.com", "autoconfig.example.com", "autodiscover.example.com",
        "mail.example.com", "mta-sts.example.com")  # fmt: skip
    assert desired["heimdall.example.com"] == ("heimdall.example.com",)
    assert "sftpgo.example.com" not in desired and "qbittorrent.example.com" not in desired
    # under HTTP-01 the nested wildcard is never requested: no record for it would validate
    bundled.store.update("certs", {"challenge": "http01"}, actor="operator")
    assert CertStore(bundled).desired_hosts()["adguard.example.com"] == ("adguard.example.com",)


def test_desired_hosts_excludes_an_app_on_a_named_certificate(rt):
    add_app(rt, "appsso")
    certstore = CertStore(rt)
    certstore.add("custom", "example.com")
    certstore.assign("appsso", "custom")
    assert certstore.names("custom") == ("appsso.example.com",)
    assert certstore.desired_hosts() == {PANEL: (PANEL,)}


def test_desired_hosts_includes_switch_group_hosts(rt, tmp_path):
    from stackhull.apps.registry import Registry

    root = tmp_path / "manifests_group"
    shutil.copytree(FIXTURES / "traefik", root)
    app = root / "appsso" / "app.yml"
    app.write_text(app.read_text(encoding="utf-8")
                   + "\nswitch: { group: remote-desktop, exclusive: true }\n", encoding="utf-8")
    rt.registry = Registry.load(root)
    add_app(rt, "appsso")
    desired = CertStore(rt).desired_hosts()
    assert desired["appsso.example.com"] == ("appsso.example.com",)
    assert desired["desk.example.com"] == ("desk.example.com",)


# --------------------------------------------------------------- names, spec, set_row


def test_names_host_rows_and_legacy_default(rt):
    store_ = CertStore(rt)
    add_app(rt, "appsso")
    assert store_.names(DEFAULT) == (PANEL, "appsso.example.com")
    store_.sync_hosts()
    assert store_.names(DEFAULT) == ()  # per-host mode with no legacy default row left
    assert store_.names(PANEL) == (PANEL,)
    assert store_.names("appsso.example.com") == ("appsso.example.com",)


def test_a_legacy_default_row_still_gets_its_names_and_renews_until_retired(rt):
    store_ = CertStore(rt)
    add_app(rt, "appsso")
    seed(rt, DEFAULT, (PANEL, "appsso.example.com"), staging=rt.settings.certs.staging)
    store_.sync_hosts()  # host rows created; the pending host rows keep default as fallback
    assert store_.row(DEFAULT) is not None
    assert store_.names(DEFAULT) == (PANEL, "appsso.example.com")
    assert needs_issue(rt, DEFAULT) is None  # still valid and covering
    with rt.db.transaction() as conn:  # within the renewal window: the legacy default is renewed, not ignored
        conn.execute("UPDATE certs SET not_after=? WHERE name=?",
                     ((datetime.now(UTC) + timedelta(days=5)).isoformat(), DEFAULT))
    assert needs_issue(rt, DEFAULT) is not None


def test_spec_and_set_row_of_a_host_row_follow_the_settings(rt):
    certstore = CertStore(rt)
    certstore.sync_hosts()
    row = certstore.row(PANEL)
    assert (row["kind"], row["base_domain"], row["wildcard"], row["challenge"], row["provider_ref"]) == (
        "host", None, None, None, None)
    assert (row["version"], row["status"], row["staging"]) == (0, "pending", 0)
    spec = certstore.spec(PANEL)
    assert (spec.base_domain, spec.wildcard, spec.challenge, spec.provider_ref) == (
        "example.com", False, "http01", None)
    certs = rt.settings.certs.model_copy(update={"challenge": "dns01_cloudflare", "staging": False})
    rt.settings = rt.settings.model_copy(update={"certs": certs})
    assert certstore.spec(PANEL).challenge == "dns01_cloudflare"
    crt, key = throwaway_bundle((PANEL,), staging=False)
    n = certstore.write_version(PANEL, crt, key, (PANEL,))
    certstore.set_row(PANEL, n)
    after = certstore.row(PANEL)
    assert after["kind"] == "host" and after["challenge"] is None and after["version"] == n
    # a new default row written by set_row stays named
    crt, key = throwaway_bundle((PANEL,))
    n = certstore.write_version(DEFAULT, crt, key, (PANEL,))
    certstore.set_row(DEFAULT, n)
    assert certstore.row(DEFAULT)["kind"] == "named"


# --------------------------------------------------------------- sync_hosts


def test_sync_hosts_creates_updates_and_deletes_rows(rt):
    certstore = CertStore(rt)
    assert certstore.sync_hosts() == [PANEL]
    assert certstore.row(PANEL)["kind"] == "host"
    assert certstore.uses_host_certs() and [r["name"] for r in certstore.host_rows()] == [PANEL]
    assert certstore.sync_hosts() == []  # idempotent
    add_app(rt, "appsso")
    assert certstore.sync_hosts() == ["appsso.example.com"]
    assert [r["name"] for r in certstore.host_rows()] == ["appsso.example.com", PANEL]
    records.upsert_app(rt.db, "appsso", options={}, exposure="internal", auth_mode="none")
    assert certstore.sync_hosts() == ["appsso.example.com"]
    assert [r["name"] for r in certstore.host_rows()] == [PANEL]


def test_sync_hosts_retires_the_legacy_default_only_when_every_host_serves(rt):
    certstore = CertStore(rt)
    seed(rt, DEFAULT, (PANEL,), staging=False)
    assert certstore.sync_hosts() == [PANEL]
    assert certstore.sync_hosts() == []  # the host row is pending: default stays as fallback
    assert certstore.row(DEFAULT) is not None
    # a staging host certificate does not count as serving
    seed(rt, PANEL, staging=True)
    assert certstore.sync_hosts() == [] and certstore.row(DEFAULT) is not None
    # an expired one does not count either
    with rt.db.transaction() as conn:
        conn.execute("UPDATE certs SET not_after=? WHERE name=?",
                     ((datetime.now(UTC) - timedelta(days=1)).isoformat(), PANEL))
    assert certstore.sync_hosts() == [] and certstore.row(DEFAULT) is not None
    # a production, valid host certificate retires the legacy default and prunes its directory
    seed(rt, PANEL, staging=False)
    assert certstore.sync_hosts() == [DEFAULT]
    assert certstore.row(DEFAULT) is None
    assert not (certstore.root / DEFAULT).exists()


def test_sync_hosts_keeps_a_directory_still_referenced_by_tls_yml(rt):
    certstore = CertStore(rt)
    orphan = certstore.root / "orphan" / "v1"
    kept = certstore.root / "kept" / "v1"
    orphan.mkdir(parents=True)
    kept.mkdir(parents=True)
    tls = rt.paths.root / "traefik" / "dynamic" / "_tls.yml"
    tls.parent.mkdir(parents=True, exist_ok=True)
    tls.write_text("certFile: /certs/kept/v1/fullchain.pem\n", encoding="utf-8")
    certstore.sync_hosts()
    assert not (certstore.root / "orphan").exists()
    assert kept.exists()
    tls.unlink()
    assert certstore.sync_hosts() == []
    assert not (certstore.root / "kept").exists()


# --------------------------------------------------------------- refusals


def test_host_rows_refuse_operator_mutations(rt):
    certstore = CertStore(rt)
    certstore.sync_hosts()
    add_app(rt, "appsso")
    with pytest.raises(ValueError):
        certstore.add(PANEL, "example.com")
    with pytest.raises(ValueError, match="host certificate and follows edge.domain"):
        certstore.set_domain(PANEL, "other.example.com")
    with pytest.raises(ValueError, match="host certificate and cannot be assigned"):
        certstore.assign("appsso", PANEL)
    with pytest.raises(ValueError, match="host certificate and is managed automatically"):
        certstore.remove(PANEL)
    assert certstore.row(PANEL)["kind"] == "host"


# --------------------------------------------------------------- render


def test_render_tls_all_prefers_the_panel_host_certificate(rt):
    def chosen(doc):
        return doc["tls"]["stores"]["default"]["defaultCertificate"]

    certs = {"app.example.com": 1, PANEL: 2}
    doc = yaml.safe_load(render_tls_all(certs, preferred=PANEL))
    assert [c["certFile"] for c in doc["tls"]["certificates"]] == [
        "/certs/app.example.com/v1/fullchain.pem", f"/certs/{PANEL}/v2/fullchain.pem"]
    assert chosen(doc) == {"certFile": f"/certs/{PANEL}/v2/fullchain.pem",
                           "keyFile": f"/certs/{PANEL}/v2/privkey.pem"}
    # a preferred name that is absent: no defaultCertificate (never another host's certificate)
    doc = yaml.safe_load(render_tls_all(certs, preferred="missing.example.com"))
    assert "stores" not in doc["tls"]
    # the legacy default always wins while present
    doc = yaml.safe_load(render_tls_all({DEFAULT: 3, PANEL: 2}, preferred=PANEL))
    assert chosen(doc)["certFile"] == "/certs/default/v3/fullchain.pem"
    # without a preferred name and without default, no defaultCertificate (the old behaviour)
    doc = yaml.safe_load(render_tls_all({"app.example.com": 1}))
    assert "stores" not in doc["tls"]
    doc = yaml.safe_load(render_tls_all({}))
    assert doc["tls"]["certificates"] == [] and "stores" not in doc["tls"]


def test_tls_provider_sorts_certificates_and_defaults_to_the_panel(rt):
    certstore = CertStore(rt)
    certstore.sync_hosts()
    seed(rt, PANEL, staging=False)
    add_app(rt, "appsso")
    certstore.sync_hosts()
    seed(rt, "appsso.example.com", staging=False)
    doc = yaml.safe_load(tls_provider(rt)["dynamic/_tls.yml"])
    assert [c["certFile"] for c in doc["tls"]["certificates"]] == [
        "/certs/appsso.example.com/v1/fullchain.pem", f"/certs/{PANEL}/v1/fullchain.pem"]
    assert doc["tls"]["stores"]["default"]["defaultCertificate"] == {
        "certFile": f"/certs/{PANEL}/v1/fullchain.pem", "keyFile": f"/certs/{PANEL}/v1/privkey.pem"}


# --------------------------------------------------------------- tlsa_keys legacy key


def test_served_key_falls_back_to_the_legacy_default_key_before_the_host_cert_serves(rt):
    certstore = CertStore(rt)
    legacy_key = seed(rt, DEFAULT, (PANEL,), staging=False)
    certstore.sync_hosts()
    served = tlsa_keys.served_key(rt, PANEL)
    want = serialization.load_pem_private_key(legacy_key, password=None).public_key().public_numbers()
    assert served.public_key().public_numbers() == want
    # once the host certificate has an active version, its own key is served
    host_key = seed(rt, PANEL, staging=False)
    served = tlsa_keys.served_key(rt, PANEL)
    want = serialization.load_pem_private_key(host_key, password=None).public_key().public_numbers()
    assert served.public_key().public_numbers() == want


def test_served_key_fallback_maps_an_unreadable_legacy_key_to_tlsa_key_error(rt):
    certstore = CertStore(rt)
    seed(rt, DEFAULT, (PANEL,), staging=False)
    certstore.sync_hosts()
    (certstore.version_dir(DEFAULT, 1) / "privkey.pem").write_bytes(b"broken")
    with pytest.raises(tlsa_keys.TlsaKeyError, match="default"):
        tlsa_keys.served_key(rt, PANEL)


# --------------------------------------------------------------- migration 2200


def test_migration_2200_adds_kind_and_keeps_existing_rows_named(tmp_path):
    db = Database(tmp_path / "old.db")
    early = [m for m in load_migrations() if m[0] < 2200]
    db.migrate(early)
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO certs(name, domains_json, challenge, issuer, serial, not_after, version,"
            " status, staging, updated_at) VALUES ('default',?,'http01','CA','ab','2030-01-01T00:00:00Z',"
            "3,'active',0,'2026-10-01T00:00:00Z')",
            (json.dumps([PANEL]),),
        )
    assert db.migrate() == [2200, 2210, 2220, 2221, 2222]
    conn = db.connection()
    row = dict(conn.execute("SELECT * FROM certs WHERE name='default'").fetchone())
    assert row["kind"] == "named" and row["version"] == 3 and row["challenge"] == "http01"
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO certs(name, kind, status, staging, updated_at)"
            " VALUES ('host.example.com', 'host', 'pending', 0, '2026-10-01T00:00:00Z')")
    assert dict(conn.execute("SELECT name, kind FROM certs WHERE name='host.example.com'").fetchone()) == {
        "name": "host.example.com", "kind": "host"}
    with pytest.raises(sqlite3.IntegrityError), db.transaction() as conn:
        conn.execute(
            "INSERT INTO certs(name, kind, status, staging, updated_at)"
            " VALUES ('bad.example.com', 'bogus', 'pending', 0, '2026-10-01T00:00:00Z')")
    db.close()


def test_migration_2200_on_a_fresh_database(tmp_path):
    db = Database(tmp_path / "fresh.db")
    assert 2200 in db.migrate()
    assert any(r["name"] == "kind" and r["dflt_value"] == "'named'"
               for r in db.connection().execute("PRAGMA table_info(certs)"))
    db.close()


# --------------------------------------------------------------- jobs


def test_needs_issue_for_host_rows_and_the_legacy_default(rt):
    certstore = CertStore(rt)
    add_app(rt, "appsso")
    assert needs_issue(rt, DEFAULT) == "no certificate is referenced"  # legacy mode before sync
    seed(rt, DEFAULT, (PANEL,), staging=True)
    assert "appsso.example.com not covered" in needs_issue(rt, DEFAULT)
    certstore.sync_hosts()  # per-host mode
    # the legacy default row still present is evaluated (and renewed) until it is retired
    assert "appsso.example.com not covered" in needs_issue(rt, DEFAULT)
    with rt.db.transaction() as conn:  # retired: the row is deleted
        conn.execute("DELETE FROM certs WHERE name=?", (DEFAULT,))
    assert needs_issue(rt, DEFAULT) is None
    assert needs_issue(rt, PANEL) == "no certificate is referenced"
    seed(rt, PANEL, staging=True)
    assert needs_issue(rt, PANEL) is None
    assert needs_issue(rt, "appsso.example.com") == "no certificate is referenced"
    seed(rt, "appsso.example.com", (PANEL,), staging=True)
    assert needs_issue(rt, "appsso.example.com") == "appsso.example.com not covered"
    with rt.db.transaction() as conn:  # a stray host row that is not desired has no names
        conn.execute(
            "INSERT INTO certs(name, kind, status, staging, updated_at)"
            " VALUES ('ghost.example.com', 'host', 'pending', 0, '2026-10-01T00:00:00Z')")
    seed(rt, "ghost.example.com", (PANEL,), staging=True)
    assert needs_issue(rt, "ghost.example.com") == "ghost.example.com has no names to issue"
    rt.settings = rt.settings.model_copy(update={
        "edge": rt.settings.edge.model_copy(update={"domain": None})})
    assert needs_issue(rt, PANEL) is None


def test_on_edge_applied_creates_host_rows_and_queues_them_once_active(rt, accepting):
    add_app(rt, "appsso")
    on_edge_applied(rt)
    assert all_queued(rt) == []  # rows without a version do not change _tls.yml; no edge apply is queued
    assert cert_queued(rt) == []
    seed(rt, DEFAULT, (PANEL,), staging=True)
    CertStore(rt).add("named", "named.example.com")  # an operator named cert with no version: not auto-issued
    on_edge_applied(rt)
    # the legacy default fallback is still evaluated for coverage while its row exists
    assert [p["name"] for p in cert_queued(rt)] == ["appsso.example.com", DEFAULT, PANEL]
    assert all(p["when_due"] for p in cert_queued(rt))
    assert all_queued(rt)[:3] == ["cert.issue", "cert.issue", "cert.issue"]
    on_edge_applied(rt)  # coalesced, no second rows
    assert len(cert_queued(rt)) == 3


def test_on_edge_applied_skips_a_host_in_backoff_and_retires_the_default(rt, accepting):
    certstore = CertStore(rt)
    seed(rt, DEFAULT, (PANEL,), staging=True)
    certstore.sync_hosts()
    seed(rt, PANEL, staging=True)
    with rt.db.transaction() as conn:
        conn.execute("UPDATE certs SET status='failed', last_error='boom', last_attempt_at=? WHERE name=?",
                     (datetime.now(UTC).isoformat(), PANEL))
        conn.execute("UPDATE certs SET domains_json='[]' WHERE name=?", (PANEL,))  # force uncovered
    assert jobs.in_backoff(rt, PANEL)
    on_edge_applied(rt)
    assert cert_queued(rt) == []  # the host in backoff is skipped
    # once every desired host row serves (production), default is retired
    seed(rt, PANEL, staging=False)
    assert certstore.sync_hosts() == [DEFAULT]
    assert certstore.row(DEFAULT) is None


def test_on_edge_applied_retires_the_default_when_all_hosts_serve(rt, accepting):
    certstore = CertStore(rt)
    add_app(rt, "appsso")
    seed(rt, DEFAULT, (PANEL,), staging=False)
    certstore.sync_hosts()
    seed(rt, PANEL, staging=False)
    seed(rt, "appsso.example.com", staging=False)
    on_edge_applied(rt)
    assert certstore.row(DEFAULT) is None
    assert cert_queued(rt) == []


def test_daily_check_syncs_host_rows_and_queues_them(rt, accepting):
    add_app(rt, "appsso")
    daily_check(rt)
    assert [r["name"] for r in CertStore(rt).host_rows()] == ["appsso.example.com", PANEL]
    assert [p["name"] for p in cert_queued(rt)] == ["appsso.example.com", PANEL]
    assert all_queued(rt)[-1] == "edge.apply"
    # the change was synced once: a second check adds no edge.apply and coalesces the cert jobs
    daily_check(rt)
    assert [j.kind for j in rt.runner.list(status="queued")].count("edge.apply") == 1
    assert len(cert_queued(rt)) == 2


def test_daily_check_skips_a_host_in_backoff(rt, accepting):
    CertStore(rt).sync_hosts()
    with rt.db.transaction() as conn:
        conn.execute("UPDATE certs SET status='failed', last_error='boom', last_attempt_at=?, updated_at=? WHERE name=?",
                     (datetime.now(UTC).isoformat(), datetime.now(UTC).isoformat(), PANEL))
    assert daily_check(rt) is None
    assert cert_queued(rt) == []


def test_host_certificate_issue_job_keeps_kind_and_follows_settings(rt):
    rt.docker.script_lego(staging=True)
    CertStore(rt).sync_hosts()
    job = rt.runner.run_inline("cert.issue", {"name": PANEL}, actor="operator")
    assert job.status == "succeeded", job.error
    certstore = CertStore(rt)
    row = certstore.row(PANEL)
    assert (row["kind"], row["version"], row["status"], row["challenge"], row["staging"]) == (
        "host", 1, "active", None, int(rt.settings.certs.staging))
    assert json.loads(row["domains_json"]) == [PANEL]
    assert certstore.active(PANEL) == 1 and len(rt.docker.lego_runs) == 1


def test_start_host_migration_is_registered_after_the_staged_issue_hook():
    from stackhull.api import lifespan

    hooks = lifespan.STARTUP_HOOKS
    index = hooks.index(jobs.start_staged_issues)
    assert hooks[index + 1] is jobs.start_host_migration


def test_start_host_migration_creates_rows_and_queues_the_edge_apply(rt, accepting):
    add_app(rt, "appsso")
    jobs.start_host_migration(rt)
    assert [r["name"] for r in CertStore(rt).host_rows()] == ["appsso.example.com", PANEL]
    assert all_queued(rt) == ["edge.apply"]
    jobs.start_host_migration(rt)  # no change now: nothing queued again
    assert all_queued(rt) == ["edge.apply"]


def test_start_host_migration_contains_a_store_error(rt, monkeypatch, caplog):
    def boom(self):
        raise RuntimeError("db busy")

    monkeypatch.setattr(CertStore, "sync_hosts", boom)
    jobs.start_host_migration(rt)  # never raises into the startup hook loop
    assert "queueing the per-host certificate migration failed" in caplog.text


# --------------------------------------------------------------- AdGuard DoT/DoQ


def dot_context(rt):
    return CheckContext(settings=rt.settings, docker=None, paths=rt.paths, listen_port=0, host=None,
                        db=rt.db, registry=rt.registry)  # fmt: skip


def fresh_adguard(rt):
    with_domain(rt)
    rt.store.update("certs", {"challenge": "dns01_cloudflare"}, actor="operator")
    install(rt, "adguard", exposure="domain")
    activity.record(rt.db, actor="system", action=adguard_dot.MARKER, target="adguard", detail={"wizard": True})


def test_adguard_reconcile_uses_the_host_certificate_without_flipping_the_wildcard(bundled):
    rt = bundled
    fresh_adguard(rt)
    assert adguard_dot.reconcile(rt) == "issuing"
    assert not rt.settings.certs.wildcard  # host mode never flips certs.wildcard
    certstore = CertStore(rt)
    row = certstore.row("adguard.example.com")
    assert row is not None and row["kind"] == "host"
    assert certstore.names("adguard.example.com") == ("adguard.example.com", "*.adguard.example.com")
    assert [json.loads(r["params_json"]) for r in rt.db.connection().execute(
        "SELECT params_json FROM jobs WHERE kind='cert.issue'")] == [
        {"name": "adguard.example.com", "when_due": True}]
    assert [r.action for r in activity.list_recent(rt.db, 100, action="adguard.dot.*")] == [
        adguard_dot.WILDCARD]
    # a second reconcile while waiting does not reset the wait marker
    assert adguard_dot.reconcile(rt) == "issuing"
    marks = [r for r in activity.list_recent(rt.db, 100, action=adguard_dot.WILDCARD)]
    assert len(marks) == 1 and marks[0].detail == {"cert": "adguard.example.com"}


def test_adguard_doctor_uses_the_host_certificate_and_warns_when_stale_or_in_backoff(bundled, monkeypatch):
    rt = bundled
    fresh_adguard(rt)
    assert adguard_dot.reconcile(rt) == "issuing"
    ctx = dot_context(rt)
    assert adguard_dot._adguard_cert(ctx) == "adguard.example.com"
    assert check_adguard_dot(ctx) is None  # just queued: not stale yet
    future = datetime.now(UTC) + timedelta(seconds=adguard_dot.STALE_S + 60)
    monkeypatch.setattr(adguard_dot, "_now", lambda: future)
    res = check_adguard_dot(ctx)
    assert res.status == "warn" and res.data == {"state": "issuing"}
    with rt.db.transaction() as conn:
        conn.execute("UPDATE certs SET status='failed', last_error='boom', last_attempt_at=?, updated_at=?"
                     " WHERE name='adguard.example.com'",
                     (datetime.now(UTC).isoformat(), datetime.now(UTC).isoformat()))
    res = check_adguard_dot(ctx)
    assert res.status == "warn" and res.data == {"state": "issue_backoff"}


# --------------------------------------------------------------- API


@pytest.fixture
def hosts_api(cli, cheap_hash):
    api = make_api(cli, apps={"appsso": {}})
    api.rt.store.update("certs", {"challenge": "http01", "email": "ops@example.com", "consumers": []},
                        actor="operator")  # fmt: skip
    api.rt.store.update("edge", {"domain": "example.com", "domain_skipped": False}, actor="operator")
    add_app(api.rt, "appsso")
    return api


def test_api_cert_out_carries_kind_and_issue_fans_out_to_due_host_certs(hosts_api):
    api = hosts_api
    c = api.client()
    r = c.post("/api/certs", json={"name": "extra", "base_domain": "extra.example.com"})
    assert r.status_code == 201 and r.json()["kind"] == "named"
    first = c.post("/api/certs/issue", json={})
    assert first.status_code == 202
    again = c.post("/api/certs/issue")
    assert again.status_code == 202 and again.json() == first.json()
    assert CertStore(api.rt).row(PANEL)["kind"] == "host"
    rows = c.get("/api/certs").json()
    host_rows = [(r["name"], r["kind"], r["base_domain"], r["names"]) for r in rows if r["kind"] == "host"]
    assert host_rows == [
        ("appsso.example.com", "host", None, []),
        (PANEL, "host", None, []),
    ]  # per-host rows carry no scope of their own
    issued = [json.loads(r["params_json"]) for r in api.rt.db.connection().execute(
        "SELECT params_json FROM jobs WHERE kind='cert.issue' ORDER BY id")]
    assert issued == [{"name": "appsso.example.com"}, {"name": PANEL}]


def test_api_delete_and_token_refuse_a_host_certificate(hosts_api):
    api = hosts_api
    c = api.client()
    assert c.post("/api/certs/issue", json={}).status_code == 202
    r = c.delete(f"/api/certs/{PANEL}")
    assert (r.status_code, r.json()["code"]) == (409, "conflict")
    assert "host certificate" in r.json()["message"]
    r = c.put(f"/api/certs/cloudflare-token?name={PANEL}", json={"token": TOKEN})
    assert (r.status_code, r.json()["code"]) == (422, "validation_error")
    assert "shared Cloudflare token" in r.json()["message"]
    assert CertStore(api.rt).row(PANEL) is not None


# --------------------------------------------------------------- regressions: hook sync, failure rows, API


def test_on_edge_applied_syncs_host_rows_even_without_a_challenge(rt, accepting):
    rt.settings = rt.settings.model_copy(update={
        "certs": rt.settings.certs.model_copy(update={"challenge": None})})
    add_app(rt, "appsso")
    on_edge_applied(rt)
    assert [r["name"] for r in CertStore(rt).host_rows()] == ["appsso.example.com", PANEL]
    assert all_queued(rt) == []  # rows carry no version yet: _tls.yml is unchanged, so no edge apply is queued
    assert cert_queued(rt) == []


def test_a_failure_or_attempt_before_sync_creates_a_host_kind_row_not_a_named_one(rt):
    from types import SimpleNamespace

    add_app(rt, "appsso")  # an installed app: its host is desired before sync_hosts() has run
    ctx = SimpleNamespace(runtime=rt, emitted=set(), job_id=1, log=lambda _m: None)
    jobs._record_failure(ctx, "appsso.example.com", RuntimeError("boom"))
    jobs._mark_attempt(rt, "stackhull.example.com")
    certstore = CertStore(rt)
    assert certstore.row("appsso.example.com")["kind"] == "host"
    assert certstore.row(PANEL)["kind"] == "host"
    # the rows already are the desired host rows: sync_hosts() sees them and writes nothing (no conflict)
    assert certstore.sync_hosts() == []
    assert sorted(r["name"] for r in certstore.host_rows()) == ["appsso.example.com", PANEL]


def test_sync_hosts_adopts_a_stray_dotted_named_row(rt):
    add_app(rt, "appsso")
    with rt.db.transaction() as conn:
        conn.execute(
            "INSERT INTO certs(name, kind, status, staging, updated_at) VALUES ('appsso.example.com', 'named', 'failed', 0, ?)",
            (datetime.now(UTC).isoformat(),))
    assert CertStore(rt).sync_hosts() == ["appsso.example.com", PANEL]
    row = CertStore(rt).row("appsso.example.com")
    assert row["kind"] == "host" and row["status"] == "failed" and row["version"] == 0
    assert sorted(r["name"] for r in CertStore(rt).host_rows()) == ["appsso.example.com", PANEL]


def test_api_preflight_on_default_in_host_mode_checks_every_desired_host_name(hosts_api, monkeypatch):
    api = hosts_api
    assert CertStore(api.rt).sync_hosts()
    seen = []
    monkeypatch.setattr("stackhull.api.routers.certs.dns_preflight",
                        lambda rt_, names, **kw: seen.append(tuple(names)) or [CheckResult("certs.dns", "ok", "fine")])
    r = api.client().post("/api/certs/preflight")
    assert r.status_code == 200 and seen == [("appsso.example.com", PANEL)]
    assert r.json() == [{"id": "certs.dns", "status": "ok", "summary": "fine", "hint": None, "data": {}, "link": None}]


def test_api_renew_on_a_retired_default_reports_nothing_is_due(hosts_api):
    api = hosts_api
    assert CertStore(api.rt).sync_hosts()
    assert CertStore(api.rt).row(DEFAULT) is None
    r = api.client().post(f"/api/certs/{DEFAULT}/renew", json={})
    assert r.status_code == 200
    assert r.json() == {"job_id": None, "message": "default is retired: host certificates are renewed on their own"}
    assert cert_queued(api.rt) == []
    forced = api.client().post(f"/api/certs/{DEFAULT}/renew", json={"force": True})
    assert forced.status_code == 200 and forced.json()["job_id"] is None  # force cannot un-retire default
    assert cert_queued(api.rt) == []


# --------------------------------------------------------------- host-mode consumers and unwanted rows


def _active_row(rt, name, sans, kind="host"):
    with rt.db.transaction() as conn:
        conn.execute(
            "INSERT INTO certs(name, kind, status, version, domains_json, staging, updated_at)"
            " VALUES (?,?, 'active', 1, ?, 0, ?)",
            (name, kind, json.dumps(list(sans)), datetime.now(UTC).isoformat()),
        )


def test_desired_hosts_covers_a_lan_exposed_certificate_consumer(bundled):
    with_domain(bundled)
    install(bundled, "sftpgo", exposure="lan")
    install(bundled, "adguard", exposure="domain")
    bundled.store.update("certs", {"challenge": "dns01_cloudflare"}, actor="operator")
    desired = CertStore(bundled).desired_hosts()
    assert desired["sftpgo.example.com"] == ("sftpgo.example.com",)
    assert desired["adguard.example.com"] == ("adguard.example.com", "*.adguard.example.com")


def test_choose_cert_in_host_mode_picks_the_consumers_own_pending_certificate(bundled):
    with_domain(bundled)
    install(bundled, "stalwart", exposure="domain")
    bundled.store.update("certs", {"consumers": ["stalwart"]}, actor="operator")
    _active_row(bundled, PANEL, [PANEL])
    _active_row(bundled, "adguard.example.com", ["adguard.example.com"])
    m = bundled.registry.get("stalwart")
    # its own host certificate is not issued yet: its own name, never the panel certificate
    assert swap.cert_for(bundled, m) == "stalwart.example.com"
    _active_row(bundled, "stalwart.example.com", ["stalwart.example.com", "mail.example.com"])
    assert swap.cert_for(bundled, m) == "stalwart.example.com"


def test_choose_cert_in_host_mode_keeps_the_legacy_shared_certificate_while_it_serves(bundled):
    with_domain(bundled)
    install(bundled, "stalwart", exposure="lan")
    bundled.store.update("certs", {"consumers": ["stalwart"], "challenge": "dns01_cloudflare"}, actor="operator")
    _active_row(bundled, PANEL, [PANEL])
    _active_row(bundled, DEFAULT, ["example.com", "*.example.com", "*.adguard.example.com"], kind="named")
    assert swap.cert_for(bundled, bundled.registry.get("stalwart")) == DEFAULT  # legacy fallback covers it
    with bundled.db.transaction() as conn:
        conn.execute("DELETE FROM certs WHERE name=?", (DEFAULT,))
    assert swap.cert_for(bundled, bundled.registry.get("stalwart")) == "stalwart.example.com"  # lan is desired


def test_a_certificate_consumer_on_internal_exposure_is_refused_in_host_mode(bundled):
    with_domain(bundled)
    install(bundled, "sftpgo", exposure="internal")
    bundled.store.update("certs", {"consumers": ["sftpgo"]}, actor="operator")
    _active_row(bundled, PANEL, [PANEL])
    _active_row(bundled, "adguard.example.com", ["adguard.example.com"])
    with pytest.raises(RenderError, match="needs domain or lan exposure"):
        swap.cert_for(bundled, bundled.registry.get("sftpgo"))
    with pytest.raises(ValueError, match="sftpgo is internal"):
        swap.validate_consumers(bundled, ["sftpgo"])


def test_choose_cert_refuses_an_internal_consumer_even_when_the_legacy_certificate_covers_it(bundled):
    with_domain(bundled)
    install(bundled, "sftpgo", exposure="internal")
    bundled.store.update("certs", {"consumers": ["sftpgo"]}, actor="operator")
    _active_row(bundled, PANEL, [PANEL])
    _active_row(bundled, DEFAULT, ["example.com", "*.example.com", "*.adguard.example.com"], kind="named")
    with pytest.raises(RenderError, match="needs domain or lan exposure, not internal"):
        swap.cert_for(bundled, bundled.registry.get("sftpgo"))


def test_validate_consumers_refuses_an_uninstalled_consumer_that_installs_internal_by_default(bundled, monkeypatch):
    with_domain(bundled)
    _active_row(bundled, PANEL, [PANEL])
    monkeypatch.setattr(swap.exposure_default, "install_exposure", lambda m, s: "internal")
    with pytest.raises(ValueError, match="sftpgo installs internal by default: a certificate consumer needs"):
        swap.validate_consumers(bundled, ["sftpgo"])


def test_sync_hosts_keeps_the_default_until_every_host_row_covers_its_desired_names(bundled, monkeypatch):
    rt = bundled
    monkeypatch.setattr(store, "chown", lambda *a: None)
    monkeypatch.setattr(store, "apply_edge", lambda ctx: None)
    if os.name == "nt":
        monkeypatch.setattr(store.os, "symlink", lambda src, dst: Path(dst).write_text(src))
        monkeypatch.setattr(swap.os, "readlink", lambda p: Path(p).read_text())
    with_domain(rt)
    rt.store.update("certs", {"challenge": "dns01_cloudflare"}, actor="operator")
    install(rt, "adguard", exposure="domain")
    certstore = CertStore(rt)
    desired = certstore.desired_hosts()
    assert desired["adguard.example.com"] == ("adguard.example.com", "*.adguard.example.com")
    seed(rt, DEFAULT, ("example.com", "*.example.com", "*.adguard.example.com"), staging=False)
    for name, sans in desired.items():
        seed(rt, name, ("adguard.example.com",) if name == "adguard.example.com" else sans, staging=False)
    assert certstore.sync_hosts() == []  # the adguard row has no nested wildcard SAN yet: default stays
    assert certstore.row(DEFAULT) is not None
    seed(rt, "adguard.example.com", desired["adguard.example.com"], staging=False)
    assert certstore.sync_hosts() == [DEFAULT]
    assert certstore.row(DEFAULT) is None


def test_set_row_refuses_a_host_row_that_is_no_longer_desired(rt):
    crt, key = throwaway_bundle(("ghost.example.com",))
    certstore = CertStore(rt)
    n = certstore.write_version("ghost.example.com", crt, key, ("ghost.example.com",))
    with pytest.raises(store.CertError, match="certificate ghost.example.com is no longer wanted"):
        certstore.set_row("ghost.example.com", n)
    assert certstore.row("ghost.example.com") is None


def test_a_host_row_left_behind_by_a_move_is_not_wanted_and_its_failures_write_nothing(rt, monkeypatch):
    from types import SimpleNamespace

    add_app(rt, "appsso")
    certstore = CertStore(rt)
    certstore.sync_hosts()
    seed(rt, "appsso.example.com", staging=False)
    records.upsert_app(rt.db, "appsso", options={}, exposure="internal", auth_mode="sso")  # moved, not synced yet
    assert certstore.row("appsso.example.com") is not None
    assert not certstore.wanted("appsso.example.com") and not jobs._wanted(rt, "appsso.example.com")
    emitted = []
    monkeypatch.setattr(jobs, "emit", lambda *a, **k: emitted.append((a, k)))
    ctx = SimpleNamespace(runtime=rt, emitted=set(), job_id=1, log=lambda _m: None)
    jobs._record_failure(ctx, "appsso.example.com", RuntimeError("boom"))
    jobs._mark_attempt(rt, "appsso.example.com")
    assert emitted == [] and "cert_failed" not in ctx.emitted
    row = certstore.row("appsso.example.com")
    assert row["status"] == "active" and row["last_error"] is None and row["last_attempt_at"] is None
    jobs.issue(ctx, {"name": "appsso.example.com"})
    assert certstore.row("appsso.example.com")["status"] == "active"
    assert rt.runner.list(status="queued") == []


def test_swap_run_refuses_a_host_that_is_no_longer_desired(rt):
    add_app(rt, "appsso")
    certstore = CertStore(rt)
    certstore.sync_hosts()
    records.mark_removed(rt.db, "appsso")
    crt, key = throwaway_bundle(("appsso.example.com",))
    with pytest.raises(swap.SwapDiscarded, match="is no longer wanted: the issued certificate is not swapped"):
        swap.run(StubCtx(rt), "appsso.example.com", crt, key, ("appsso.example.com",))
    assert certstore.versions("appsso.example.com") == []


def test_a_swap_whose_row_is_removed_mid_flight_is_discarded_without_a_renewed_event(rt, monkeypatch):
    seed(rt, PANEL, staging=False)
    certstore = CertStore(rt)

    def remove_then_apply(ctx):
        with rt.db.transaction() as conn:
            conn.execute("DELETE FROM certs WHERE name=?", (PANEL,))

    monkeypatch.setattr(store, "apply_edge", remove_then_apply)
    emitted = []
    monkeypatch.setattr(swap, "emit", lambda *a, **k: emitted.append((a, k)))
    ctx = StubCtx(rt)
    ctx.emitted, ctx.job_id = set(), 1
    crt, key = throwaway_bundle((PANEL,))
    with pytest.raises(swap.SwapDiscarded, match="no longer wanted: the issued certificate was discarded"):
        swap.run(ctx, PANEL, crt, key, (PANEL,))
    assert certstore.row(PANEL) is None
    assert not certstore.version_dir(PANEL, 2).exists() and certstore.versions(PANEL) == [1]
    assert emitted == [] and "cert_renewed" not in ctx.emitted


def test_check_edge_reports_a_row_removed_while_the_swap_ran(rt):
    seed(rt, PANEL, staging=False)
    certstore = CertStore(rt)
    expected = swap.expected_leaf(certstore, PANEL, 1)
    with rt.db.transaction() as conn:
        conn.execute("DELETE FROM certs WHERE name=?", (PANEL,))
    with pytest.raises(swap.SwapError, match="has no row any more"):
        swap._check_edge(StubCtx(rt), PANEL, expected, 0.1)


def test_the_issue_job_discards_a_bundle_whose_certificate_stopped_being_wanted(rt, monkeypatch):
    from types import SimpleNamespace

    add_app(rt, "appsso")
    certstore = CertStore(rt)
    certstore.sync_hosts()

    def gone(ctx, name, fullchain, key, names=()):
        raise swap.SwapDiscarded(f"{name} is no longer wanted: the issued certificate was discarded")

    monkeypatch.setattr(swap, "run", gone)
    ctx = StubCtx(rt)
    ctx.emitted, ctx.job_id = set(), 1
    crt, key = throwaway_bundle(("appsso.example.com",))
    staged = (store.StagedBundle(crt, key, {}), SimpleNamespace(serial="01"))
    jobs._issue(ctx, "appsso.example.com", staged)
    assert certstore.row("appsso.example.com")["version"] == 0
    assert "cert_failed" not in ctx.emitted
    assert any("no longer wanted" in line for line in ctx.lines)


def test_a_failure_for_a_host_that_is_no_longer_desired_writes_no_row_and_emits_nothing(rt, monkeypatch):
    from types import SimpleNamespace

    add_app(rt, "appsso")
    certstore = CertStore(rt)
    assert set(certstore.sync_hosts()) == {PANEL, "appsso.example.com"}
    records.mark_removed(rt.db, "appsso")
    assert certstore.sync_hosts() == ["appsso.example.com"]
    assert certstore.row("appsso.example.com") is None
    emitted = []
    monkeypatch.setattr(jobs, "emit", lambda *a, **k: emitted.append((a, k)))
    ctx = SimpleNamespace(runtime=rt, emitted=set(), job_id=1, log=lambda _m: None)
    jobs._record_failure(ctx, "appsso.example.com", RuntimeError("boom"))
    jobs._mark_attempt(rt, "appsso.example.com")
    assert certstore.row("appsso.example.com") is None
    assert emitted == [] and "cert_failed" not in ctx.emitted


def test_issue_job_for_a_retired_default_returns_without_writing_a_row(rt, monkeypatch):
    from types import SimpleNamespace

    add_app(rt, "appsso")
    CertStore(rt).sync_hosts()
    emitted = []
    monkeypatch.setattr(jobs, "emit", lambda *a, **k: emitted.append((a, k)))
    ctx = SimpleNamespace(runtime=rt, emitted=set(), job_id=1, log=lambda _m: None)
    jobs.issue(ctx, {"name": DEFAULT})
    assert CertStore(rt).row(DEFAULT) is None
    assert emitted == [] and "cert_failed" not in ctx.emitted


def test_a_row_removed_during_the_edge_check_discards_the_swap(rt, monkeypatch):
    seed(rt, PANEL, staging=False)
    certstore = CertStore(rt)
    crt, key = throwaway_bundle((PANEL,))
    n = certstore.write_version(PANEL, crt, key, (PANEL,))
    certstore.point(StubCtx(rt), PANEL, n)
    real = swap._check_edge

    def remove_then_check(ctx, name, expected, wait):
        with rt.db.transaction() as conn:
            conn.execute("DELETE FROM certs WHERE name=?", (name,))
        return real(ctx, name, expected, wait)

    monkeypatch.setattr(swap, "_check_edge", remove_then_check)
    ctx = StubCtx(rt)
    ctx.emitted, ctx.job_id = set(), 1
    with pytest.raises(swap.SwapDiscarded, match="issued certificate was discarded"):
        swap.complete(ctx, PANEL, n, 1)
    assert certstore.row(PANEL) is None
    assert not certstore.version_dir(PANEL, n).exists() and certstore.versions(PANEL) == [1]


def test_resume_interrupted_skips_a_row_removed_during_the_edge_check(rt, monkeypatch):
    seed(rt, PANEL, staging=False)
    certstore = CertStore(rt)
    crt, key = throwaway_bundle((PANEL,))
    n = certstore.write_version(PANEL, crt, key, (PANEL,))
    certstore.point(StubCtx(rt), PANEL, n)  # row version newer than current: an interrupted swap
    real = swap._check_edge

    def remove_then_check(ctx, name, expected, wait):
        with rt.db.transaction() as conn:
            conn.execute("DELETE FROM certs WHERE name=?", (name,))
        return real(ctx, name, expected, wait)

    monkeypatch.setattr(swap, "_check_edge", remove_then_check)
    recorded = []
    monkeypatch.setattr(jobs, "_record_failure", lambda *a, **k: recorded.append(a))
    ctx = StubCtx(rt)
    ctx.emitted, ctx.job_id = set(), 1
    assert swap.resume_interrupted(ctx) == []
    assert certstore.row(PANEL) is None and recorded == []
    assert any("issued certificate was discarded" in line for line in ctx.lines)


def test_a_row_that_vanishes_after_the_version_is_written_leaves_no_key(rt, monkeypatch):
    add_app(rt, "appsso")
    certstore = CertStore(rt)
    certstore.sync_hosts()
    real = CertStore.write_version

    def write_then_remove(self, name, *a, **k):
        n = real(self, name, *a, **k)
        records.mark_removed(rt.db, "appsso")
        return n

    monkeypatch.setattr(CertStore, "write_version", write_then_remove)
    ctx = StubCtx(rt)
    ctx.emitted, ctx.job_id = set(), 1
    crt, key = throwaway_bundle(("appsso.example.com",))
    with pytest.raises(swap.SwapDiscarded, match="no longer wanted: the issued certificate was discarded"):
        swap.run(ctx, "appsso.example.com", crt, key, ("appsso.example.com",))
    assert certstore.row("appsso.example.com") is None
    assert certstore.versions("appsso.example.com") == []
    assert not certstore.version_dir("appsso.example.com", 1).exists()


def test_validate_consumers_allows_an_already_stored_internal_consumer_when_a_new_one_is_added(bundled):
    with_domain(bundled)
    install(bundled, "sftpgo", exposure="internal")
    bundled.store.update("certs", {"consumers": ["sftpgo"]}, actor="operator")
    _active_row(bundled, PANEL, [PANEL])
    _active_row(bundled, "adguard.example.com", ["adguard.example.com"])
    with pytest.raises(ValueError, match="sftpgo is internal"):
        swap.validate_consumers(bundled, ["sftpgo", "adguard"])
    swap.validate_consumers(bundled, ["sftpgo", "adguard"], before=["sftpgo"])


def test_clearing_the_edge_domain_ends_host_mode_and_removes_the_host_rows(rt):
    add_app(rt, "appsso")
    certstore = CertStore(rt)
    seed(rt, PANEL, staging=False)
    assert certstore.sync_hosts() == ["appsso.example.com"]  # the seeded panel row already exists
    assert {r["name"] for r in certstore.host_rows()} == {PANEL, "appsso.example.com"}
    assert certstore.uses_host_certs()
    rt.settings = rt.settings.model_copy(update={"edge": rt.settings.edge.model_copy(update={"domain": None})})
    assert not certstore.uses_host_certs()
    assert not certstore.default_retired() and certstore.wanted(DEFAULT)
    assert not certstore.wanted(PANEL) and not certstore.wanted("appsso.example.com")
    assert certstore.sync_hosts() == sorted([PANEL, "appsso.example.com"])
    assert certstore.host_rows() == [] and not certstore.uses_host_certs()


def test_a_domain_change_after_the_default_is_retired_queues_the_new_host_certificates(rt, accepting):
    add_app(rt, "appsso")
    certstore = CertStore(rt)
    seed(rt, PANEL, staging=False)
    seed(rt, "appsso.example.com", staging=False)
    assert certstore.sync_hosts() == [] and certstore.row(DEFAULT) is None
    rt.settings = rt.settings.model_copy(update={"edge": rt.settings.edge.model_copy(update={"domain": "new.example"})})
    on_edge_applied(rt)
    assert [r["name"] for r in certstore.host_rows()] == ["appsso.new.example", "stackhull.new.example"]
    assert sorted(p["name"] for p in cert_queued(rt)) == ["appsso.new.example", "stackhull.new.example"]
    assert "edge.apply" in all_queued(rt)  # the edge re-renders for the new host rows


def test_clearing_the_domain_queues_a_follow_up_apply_after_removing_the_host_rows(rt, accepting):
    add_app(rt, "appsso")
    certstore = CertStore(rt)
    seed(rt, PANEL, staging=False)
    certstore.sync_hosts()
    rt.settings = rt.settings.model_copy(update={"edge": rt.settings.edge.model_copy(update={"domain": None})})
    on_edge_applied(rt)
    assert certstore.host_rows() == []
    assert all_queued(rt) == ["edge.apply"]
    on_edge_applied(rt)  # the follow-up apply finds nothing to change: no further apply
    assert all_queued(rt) == ["edge.apply"]


def test_setting_the_domain_again_after_clearing_it_queues_the_host_certificates(rt, accepting):
    add_app(rt, "appsso")
    certstore = CertStore(rt)
    seed(rt, PANEL, staging=False)
    seed(rt, "appsso.example.com", staging=False)
    for name in (PANEL, "appsso.example.com"):  # a completed swap records cert.issued once per certificate
        activity.record(rt.db, actor="system", action="cert.issued", target=name, detail={"version": 1})
    assert certstore.default_retired() and certstore.sync_hosts() == []
    rt.settings = rt.settings.model_copy(update={"edge": rt.settings.edge.model_copy(update={"domain": None})})
    on_edge_applied(rt)
    assert certstore.host_rows() == [] and certstore.active_all() == {}
    rt.settings = rt.settings.model_copy(update={"edge": rt.settings.edge.model_copy(update={"domain": "example.com"})})
    on_edge_applied(rt)  # no certificate is active before the new rows exist: they still queue
    assert [r["name"] for r in certstore.host_rows()] == ["appsso.example.com", PANEL]
    assert sorted(p["name"] for p in cert_queued(rt)) == ["appsso.example.com", PANEL]


def test_a_second_domain_change_before_the_new_host_certificates_issue_queues_them_again(rt, accepting):
    add_app(rt, "appsso")
    certstore = CertStore(rt)
    seed(rt, PANEL, staging=False)
    seed(rt, "appsso.example.com", staging=False)
    activity.record(rt.db, actor="system", action="cert.issued", target=PANEL, detail={"version": 1})
    rt.settings = rt.settings.model_copy(update={"edge": rt.settings.edge.model_copy(update={"domain": None})})
    on_edge_applied(rt)
    rt.settings = rt.settings.model_copy(update={"edge": rt.settings.edge.model_copy(update={"domain": "first.example"})})
    on_edge_applied(rt)
    assert [r["name"] for r in certstore.host_rows()] == ["appsso.first.example", "stackhull.first.example"]
    assert certstore.active_all() == {}  # nothing issued yet: both rows are still at version 0
    rt.settings = rt.settings.model_copy(update={"edge": rt.settings.edge.model_copy(update={"domain": "second.example"})})
    on_edge_applied(rt)
    assert [r["name"] for r in certstore.host_rows()] == ["appsso.second.example", "stackhull.second.example"]
    assert sorted(p["name"] for p in cert_queued(rt)) == [
        "appsso.first.example", "appsso.second.example", "stackhull.first.example", "stackhull.second.example",
    ]  # fmt: skip
