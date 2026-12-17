"""Named certificates — the store, the per-cert jobs, the multi-cert ``_tls.yml`` and the
host rule that follows an assignment."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml
from _cert_helpers import StubCtx, add_app, cert_runtime, throwaway_bundle
from _render_helpers import FIXTURES, SETTINGS

from stackhull.apps.manifest import load_manifest
from stackhull.certs import jobs, lego, store, swap
from stackhull.certs.jobs import daily_check, on_edge_applied
from stackhull.certs.store import DEFAULT, CertStore
from stackhull.core import jobs as core_jobs
from stackhull.core.checks import CheckResult
from stackhull.core.db import Database, load_migrations
from stackhull.core.jobs import JobRunner
from stackhull.core.settings import Settings
from stackhull.docker.fake import FakeDocker
from stackhull.lifecycle import edge
from stackhull.render.traefik import AppEdge, render_edge

MANAGER = ("172.30.0.1", 8800)
WILDCARD = "dns01_cloudflare"


@pytest.fixture
def rt(life, tmp_path, monkeypatch):
    rt = cert_runtime(life, tmp_path, monkeypatch)
    rt.docker = FakeDocker()
    rt.runner = JobRunner(rt)
    rt.applies = []
    monkeypatch.setattr(store, "chown", lambda *a: None)
    if os.name == "nt":  # symlinks need a privilege here; a file holding the target is enough
        monkeypatch.setattr(store.os, "symlink", lambda src, dst: Path(dst).write_text(src))
    monkeypatch.setattr(jobs, "dns_preflight", lambda rt_, names, **kw: [CheckResult("certs.dns", "ok", "fine")])
    monkeypatch.setattr(edge, "apply_edge", lambda ctx, **kw: rt.applies.append(kw))
    monkeypatch.setattr(store, "apply_edge", lambda ctx: rt.applies.append({"point": True}))
    rt.docker.script_lego()
    return rt


@pytest.fixture
def accepting(monkeypatch):
    monkeypatch.setattr(JobRunner, "accepting", property(lambda self: True))
    return True


def seed(rt, name, names, days=90, staging=None):
    """Write, point and activate one version of certificate ``name`` (no lego, no network)."""
    crt, key = throwaway_bundle(tuple(names), days=days,
                                staging=rt.settings.certs.staging if staging is None else staging)
    certstore = CertStore(rt)
    n = certstore.write_version(name, crt, key, tuple(names))
    certstore.point(StubCtx(rt), name, n)
    certstore.activate(name, n)


def queued(rt):
    rows = rt.db.connection().execute(
        "SELECT params_json FROM jobs WHERE kind='cert.issue' ORDER BY id").fetchall()
    return [json.loads(r["params_json"]) for r in rows]


# --------------------------------------------------------------- the migration


def test_migration_0620_is_additive_on_a_database_at_0350(tmp_path):
    db = Database(tmp_path / "old.db")
    early = [m for m in load_migrations() if m[0] <= 350]
    assert db.migrate(early) == [20, 80, 120, 150, 160, 180, 210, 230, 240, 251, 330, 350]
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO certs(name, domains_json, challenge, issuer, serial, not_after, version,"
            " status, staging, updated_at) VALUES ('default',?,'http01','CA','ab','2030-01-01T00:00:00Z',"
            "3,'active',0,'2026-10-01T00:00:00Z')",
            (json.dumps(["stackhull.example.com"]),),
        )
    assert db.migrate() == [490, 530, 540, 620, 670, 1590, 1870, 1890, 1900, 1920, 1960, 1980, 2000, 2010, 2020, 2030, 2040, 2050, 2051, 2060, 2061, 2062, 2063, 2070, 2080, 2090, 2100, 2110, 2120, 2130, 2140, 2150, 2160, 2170, 2180, 2190, 2200, 2210, 2220, 2221, 2222]
    conn = db.connection()
    row = dict(conn.execute("SELECT * FROM certs WHERE name='default'").fetchone())  # no row rewritten
    assert (row["domains_json"], row["challenge"], row["version"]) == (
        json.dumps(["stackhull.example.com"]), "http01", 3)
    assert (row["base_domain"], row["wildcard"], row["provider_ref"]) == (None, None, None)
    assert row["kind"] == "named"  # migration 2200: existing rows stay named certificates
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "cert_assignments" in tables
    db.close()


# --------------------------------------------------------------- the multi-cert edge


def test_two_certificates_render_both_pairs_and_default_alone_as_the_default(rt):
    CertStore(rt).add("apps", "apps.example.com")
    seed(rt, DEFAULT, ["stackhull.example.com"])
    seed(rt, "apps", ["appsso.apps.example.com"])
    doc = yaml.safe_load(store.tls_provider(rt)["dynamic/_tls.yml"])["tls"]
    assert doc["certificates"] == [
        {"certFile": "/certs/apps/v1/fullchain.pem", "keyFile": "/certs/apps/v1/privkey.pem"},
        {"certFile": "/certs/default/v1/fullchain.pem", "keyFile": "/certs/default/v1/privkey.pem"},
    ]
    assert doc["stores"]["default"]["defaultCertificate"] == doc["certificates"][1]
    assert doc["options"]["default"]["minVersion"] == "VersionTLS12"


def test_an_assigned_apps_host_rule_uses_its_certificate_base_domain():
    appsso = load_manifest(FIXTURES / "traefik" / "appsso" / "app.yml")
    out = render_edge(Settings.model_validate(SETTINGS),
                      [AppEdge(appsso, "domain", "sso", cert_domain="apps.example.com")], MANAGER)
    files = {k.removeprefix("dynamic/"): v for k, v in out.files.items()}
    assert yaml.safe_load(files["appsso.yml"])["http"]["routers"]["app-appsso"]["rule"] == (
        "Host(`appsso.apps.example.com`)")
    panel = yaml.safe_load(files["_edge.yml"])["http"]["routers"]["hull-panel"]  # the panel stays on default
    assert panel["rule"] == "Host(`stackhull.example.com`)"


def test_a_host_rule_without_an_assignment_keeps_edge_domain():
    appsso = load_manifest(FIXTURES / "traefik" / "appsso" / "app.yml")
    out = render_edge(Settings.model_validate(SETTINGS), [AppEdge(appsso, "domain", "sso")], MANAGER)
    files = {k.removeprefix("dynamic/"): v for k, v in out.files.items()}
    assert yaml.safe_load(files["appsso.yml"])["http"]["routers"]["app-appsso"]["rule"] == (
        "Host(`appsso.example.com`)")


# --------------------------------------------------------------- the per-cert loops


def test_the_daily_check_queues_each_due_cert_in_sorted_name_order(rt):
    certstore = CertStore(rt)
    certstore.add("web", "apps.example.com")
    certstore.add("blog", "blog.example.com")
    add_app(rt, "appsso")
    add_app(rt, "appown")
    certstore.assign("appsso", "web")
    certstore.assign("appown", "blog")
    assert daily_check(rt) is not None
    # deterministic, alphabetical; the panel host certificate joins the named certificates
    assert [p["name"] for p in queued(rt)] == ["blog", "stackhull.example.com", "web"]
    assert all(p["when_due"] for p in queued(rt))
    locks = core_jobs._KINDS["cert.issue"].locks  # each job declares only its own cert:<name>
    assert locks({"name": "web"}, rt) == ["cert:web"]
    assert locks({"name": "blog"}, rt) == ["cert:blog"]
    assert locks({"name": DEFAULT}, rt) == [f"cert:{DEFAULT}"]


def test_a_named_certificate_with_no_names_is_never_queued(rt):
    CertStore(rt).add("empty", "empty.example.com")
    seed(rt, "empty", ["empty.example.com"])  # active, but no installed app is assigned to it
    assert jobs.needs_issue(rt, "empty") == "empty has no names to issue"
    assert daily_check(rt) is not None  # the panel host certificate is due
    assert jobs.needs_issue(rt, DEFAULT) is None  # per-host mode: default is no longer desired
    assert [p["name"] for p in queued(rt)] == ["stackhull.example.com"]


def test_the_hook_queues_each_uncovered_cert_once(rt, accepting):
    assert accepting
    certstore = CertStore(rt)
    certstore.add("web", "apps.example.com")
    add_app(rt, "appsso")
    add_app(rt, "appown")
    certstore.assign("appsso", "web")
    seed(rt, "web", ["appsso.apps.example.com"])
    certstore.assign("appown", "web")  # installs a name the active version does not carry
    on_edge_applied(rt)
    on_edge_applied(rt)  # the queued job already does the work: no second row
    # the panel host certificate also queues; default has no row: not the hook's job
    assert [p["name"] for p in queued(rt)] == ["stackhull.example.com", "web"]


def test_an_assignment_that_leaves_a_cert_short_of_a_name_marks_it_due(rt):
    certstore = CertStore(rt)
    certstore.add("web", "apps.example.com")
    add_app(rt, "appsso")
    certstore.assign("appsso", "web")
    seed(rt, "web", ["appsso.apps.example.com"])
    assert jobs.needs_issue(rt, "web") is None
    add_app(rt, "appown")
    certstore.assign("appown", "web")
    assert "appown.apps.example.com not covered" in jobs.needs_issue(rt, "web")


# --------------------------------------------------------------- the non-overlap validator


def test_a_wildcard_refuses_an_app_already_assigned_to_another_cert(rt):
    certstore = CertStore(rt)
    certstore.add("apps", "apps.example.com")
    add_app(rt, "appsso")
    certstore.assign("appsso", "apps")
    with pytest.raises(ValueError, match="overlaps"):
        certstore.add("wild", "apps.example.com", wildcard=True, challenge=WILDCARD)


def test_an_assignment_refuses_a_wildcard_that_already_covers_the_app(rt):
    certstore = CertStore(rt)
    certstore.add("wild", "apps.example.com", wildcard=True, challenge=WILDCARD)
    certstore.add("apps", "apps.example.com")
    add_app(rt, "appsso")
    with pytest.raises(ValueError, match="overlaps"):
        certstore.assign("appsso", "apps")
    assert certstore.assigned("appsso") == DEFAULT  # nothing was stored
    # why both ways are needed: covers() matches a one-label wildcard in only one direction
    assert not store.covers(("appsso.apps.example.com",), "*.apps.example.com")
    assert store.covers(("*.apps.example.com",), "appsso.apps.example.com")


def test_a_base_domain_change_that_would_overlap_is_refused(rt):
    certstore = CertStore(rt)
    certstore.add("apps", "apps.example.com")
    add_app(rt, "appsso")
    certstore.assign("appsso", "apps")
    certstore.add("wild", "other.example.com", wildcard=True, challenge=WILDCARD)
    with pytest.raises(ValueError, match="overlaps"):
        certstore.set_domain("apps", "other.example.com")
    assert certstore.row("apps")["base_domain"] == "apps.example.com"


# --------------------------------------------------------------- the refusals the API maps


def test_default_and_an_assigned_certificate_cannot_be_removed(rt):
    certstore = CertStore(rt)
    certstore.add("apps", "apps.example.com")
    add_app(rt, "appsso")
    certstore.assign("appsso", "apps")
    with pytest.raises(ValueError, match="reserved"):
        certstore.remove(DEFAULT)
    with pytest.raises(ValueError, match="still assigned"):
        certstore.remove("apps")
    certstore.assign("appsso", DEFAULT)  # no assignment row means default
    assert certstore.assigned("appsso") == DEFAULT
    certstore.remove("apps")
    assert certstore.row("apps") is None


def test_a_consumer_cannot_be_assigned_to_a_named_certificate(rt):
    certstore = CertStore(rt)
    certstore.add("apps", "apps.example.com")
    certs = rt.settings.certs.model_copy(update={"consumers": ["appsso"]})
    rt.settings = rt.settings.model_copy(update={"certs": certs})
    with pytest.raises(ValueError, match="consumer"):
        certstore.assign("appsso", "apps")


def test_a_bad_name_and_a_reserved_one_are_refused(rt):
    certstore = CertStore(rt)
    for bad in ("Web", "web_cert", "-web", "w" * 32):
        with pytest.raises(ValueError):
            certstore.add(bad, "apps.example.com")
    with pytest.raises(ValueError, match="reserved"):
        certstore.add(DEFAULT, "apps.example.com")
    certstore.add("apps", "apps.example.com")
    with pytest.raises(ValueError, match="already exists"):
        certstore.add("apps", "apps.example.com")


# --------------------------------------------------------------- lego


def test_lego_cleanup_is_per_certificate(rt):
    lego_dir = rt.paths.root / "acme" / "lego"
    for rel in ("certificates/default.crt", "certificates/apps.crt",
                "archives/default.1.crt", "archives/apps.1.crt"):
        p = lego_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
    (lego_dir / "accounts").mkdir(exist_ok=True)
    lego.clean_certificates(rt, DEFAULT)
    assert not (lego_dir / "certificates" / "default.crt").exists()
    assert not (lego_dir / "archives" / "default.1.crt").exists()
    assert (lego_dir / "certificates" / "apps.crt").exists()  # that issue holds only cert:apps
    assert (lego_dir / "archives" / "apps.1.crt").exists()
    assert (lego_dir / "accounts").exists()


def test_a_named_certificate_uses_its_own_dns_token(rt):
    rt.secrets.set("cloudflare.dns_token", "shared-token-0000", kind="token")  # noqa: S105
    rt.secrets.set("cloudflare.dns_token.apps", "apps-token-1111", kind="token")  # noqa: S105
    network = rt.settings.network.name
    rt.docker.script_lego(names=["appsso.apps.example.com"])
    lego.run_lego(rt, lego.LegoRequest(("appsso.apps.example.com",), "ops@example.com", WILDCARD,
                                       False, network, 7, "apps",
                                       provider_ref="cloudflare.dns_token.apps"))
    assert rt.docker.lego_runs[-1]["token"] == "apps-token-1111"
    lego.run_lego(rt, lego.LegoRequest(("stackhull.example.com",), "ops@example.com", WILDCARD,
                                       False, network, 8, DEFAULT))
    assert rt.docker.lego_runs[-1]["token"] == "shared-token-0000"


# --------------------------------------------------------------- swap


def test_choose_cert_prefers_an_assignment(rt):
    certstore = CertStore(rt)
    certstore.add("apps", "apps.example.com")
    seed(rt, DEFAULT, ["stackhull.example.com"])
    seed(rt, "apps", ["appsso.apps.example.com"])
    add_app(rt, "appsso")
    certstore.assign("appsso", "apps")
    assert swap.choose_cert(rt, rt.registry.get("appsso")) == "apps"


def test_choose_cert_keeps_the_cover_rule_for_an_unassigned_app(rt):
    seed(rt, DEFAULT, ["stackhull.example.com"])
    add_app(rt, "appsso")
    assert swap.choose_cert(rt, rt.registry.get("appsso")) == DEFAULT  # the only certificate
