"""A hub's Prometheus scrapes each enabled, tokened spoke; a token never reaches a scrape file or a log."""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from _lifecycle_helpers import StubCtx, make_runtime

from stackhull.core.settings import FederationSettings, FederationSite
from stackhull.docker.controller import MANAGED_LABEL
from stackhull.lifecycle import federation_sync, hookctx, records
from stackhull.lifecycle.federation_sync import sync_federation
from stackhull.lifecycle.hookctx import build_context
from stackhull.links import observe as obs

APPS = Path(__file__).resolve().parents[2] / "src" / "stackhull" / "apps"

ALPHA = {"id": "alpha", "name": "Alpha", "target": "https://alpha.example.com"}
BETA = {"id": "beta", "name": "Beta", "target": "http://beta.example.com:8080"}


@pytest.fixture
def rt(state_dir, tmp_path):
    root = tmp_path / "apps"
    shutil.copytree(APPS / "prometheus", root / "prometheus")
    runtime = make_runtime(state_dir, root)
    runtime.bootstrap = SimpleNamespace(port=8800)
    records.upsert_app(runtime.db, "prometheus", options={}, exposure="internal", auth_mode="sso")
    records.mark_installed(runtime.db, "prometheus", 1)
    runtime.docker.add_container("hull-prometheus", project="hull-prometheus", service="main", status="running",
                                labels={MANAGED_LABEL: "true"})
    yield runtime
    runtime.db.close()


def federation(rt, *, role="hub", sites=(), interval=60):
    """Store a federation settings group on the fake runtime."""
    rt.settings = rt.settings.model_copy(update={"federation": FederationSettings(
        role=role, sites=[FederationSite(**s) for s in sites], scrape_interval_s=interval)})  # fmt: skip


def files_dir(rt):
    return rt.paths.stacks / "prometheus" / "files" / "scrape"


def restarts(rt):
    return sum(1 for c in rt.docker.calls if c.method == "restart_container")


def run(rt):
    return federation_sync.run(StubCtx(rt))


def scrape(rt, site_id):
    return yaml.safe_load((files_dir(rt) / f"federation-{site_id}.yml").read_text(encoding="utf-8"))["scrape_configs"][0]


# -- the render ----------------------------------------------------------------


def test_federation_scrape_renders_the_documented_job():
    text = obs.federation_scrape("node-b", "https://node-b.example.com", "/api/federation/metrics", 45)
    assert text.startswith(obs.HEADER)
    assert yaml.safe_load(text) == {"scrape_configs": [{
        "job_name": "federation-node-b",
        "metrics_path": "/api/federation/metrics",
        "scheme": "https",
        "scrape_interval": "45s",
        "authorization": {"type": "Bearer",
                          "credentials_file": "/etc/prometheus/scrape/federation-node-b.cred"},
        "static_configs": [{"targets": ["node-b.example.com:443"], "labels": {"site": "node-b"}}],
    }]}


def test_federation_scrape_keeps_a_plain_http_target_on_http():
    job = yaml.safe_load(
        obs.federation_scrape("node-b", "http://10.0.0.5:8080/", "/api/federation/metrics", None)
    )["scrape_configs"][0]  # fmt: skip
    assert "scheme" not in job  # http is Prometheus's default
    assert job["static_configs"][0]["targets"] == ["10.0.0.5:8080"]
    assert "scrape_interval" not in job


@pytest.mark.parametrize("bad", ["node-b.example.com", "https://x.example.com?", "https://x.example.com#",
                                 "https://x.example.com/path", "https://u:p@x.example.com", "ftp://x.example.com"])
def test_federation_scrape_refuses_a_target_that_is_not_a_base_url(bad):
    with pytest.raises(ValueError):
        obs.federation_scrape("node-b", bad, "/api/federation/metrics", 60)


@pytest.mark.parametrize("bad", ["../x", "Node-B", "a b", "", "x" * 33, "a/b"])
def test_federation_scrape_refuses_a_crafted_site_id(bad):
    with pytest.raises(ValueError):
        obs.federation_scrape(bad, "http://h:1", "/api/federation/metrics", 60)
    with pytest.raises(ValueError):
        obs.federation_scrape_file(bad)


# -- the sync ------------------------------------------------------------------


def test_a_hub_writes_both_files_only_for_a_site_with_a_token(rt):
    federation(rt, sites=[ALPHA, BETA])
    rt.secrets.set("federation-alpha", "hull_TEST_alpha_token", kind="api_key")
    assert run(rt) is True
    assert (files_dir(rt) / "federation-alpha.cred").read_text(encoding="utf-8") == "hull_TEST_alpha_token"
    assert not (files_dir(rt) / "federation-beta.yml").exists()
    assert not (files_dir(rt) / "federation-beta.cred").exists()
    job = scrape(rt, "alpha")
    assert job["job_name"] == "federation-alpha" and job["scrape_interval"] == "60s"
    assert job["scheme"] == "https"
    assert job["static_configs"][0] == {"targets": ["alpha.example.com:443"], "labels": {"site": "alpha"}}
    assert "hull_TEST_alpha_token" not in (files_dir(rt) / "federation-alpha.yml").read_text(encoding="utf-8")
    assert restarts(rt) == 1


def test_a_second_run_writes_and_restarts_nothing(rt):
    federation(rt, sites=[ALPHA])
    rt.secrets.set("federation-alpha", "hull_TEST_alpha_token", kind="api_key")
    assert run(rt) is True
    before = restarts(rt)
    assert run(rt) is False
    assert restarts(rt) == before


def test_a_site_removed_from_the_settings_loses_both_files(rt):
    federation(rt, sites=[ALPHA])
    rt.secrets.set("federation-alpha", "hull_TEST_alpha_token", kind="api_key")
    run(rt)
    before = restarts(rt)
    federation(rt, sites=[])
    assert run(rt) is True
    assert not (files_dir(rt) / "federation-alpha.yml").exists()
    assert not (files_dir(rt) / "federation-alpha.cred").exists()
    assert restarts(rt) == before + 1


def test_switching_the_role_to_spoke_removes_every_federation_file(rt):
    federation(rt, sites=[ALPHA, BETA])
    rt.secrets.set("federation-alpha", "hull_TEST_alpha_token", kind="api_key")
    rt.secrets.set("federation-beta", "hull_TEST_beta_token", kind="api_key")
    run(rt)
    federation(rt, role="spoke")
    assert run(rt) is True
    assert not any(files_dir(rt).glob("federation-*"))


def test_without_prometheus_the_files_go_and_no_context_is_built(rt, monkeypatch):
    federation(rt, sites=[ALPHA])
    rt.secrets.set("federation-alpha", "hull_TEST_alpha_token", kind="api_key")
    run(rt)
    records.mark_removed(rt.db, "prometheus")

    def refuse(*_a, **_kw):
        raise AssertionError("the hook context must not be built without Prometheus")

    monkeypatch.setattr(hookctx, "build_context", refuse)
    assert run(rt) is True
    assert not (files_dir(rt) / "federation-alpha.yml").exists()
    assert not (files_dir(rt) / "federation-alpha.cred").exists()
    assert run(rt) is False  # nothing left to remove


def test_a_token_a_header_cannot_hold_drops_only_that_site(rt):
    federation(rt, sites=[ALPHA, BETA])
    rt.secrets.set("federation-alpha", "hull_TEST_alpha_token", kind="api_key")
    rt.secrets.set("federation-beta", "bad token with a space", kind="api_key")
    assert run(rt) is True
    assert (files_dir(rt) / "federation-alpha.yml").exists()
    assert not (files_dir(rt) / "federation-beta.yml").exists()
    assert not (files_dir(rt) / "federation-beta.cred").exists()
    assert restarts(rt) == 1


def test_a_disabled_site_keeps_no_files(rt):
    federation(rt, sites=[{**ALPHA, "enabled": False}])
    rt.secrets.set("federation-alpha", "hull_TEST_alpha_token", kind="api_key")
    assert run(rt) is False
    assert not (files_dir(rt) / "federation-alpha.yml").exists()


def test_a_busy_prometheus_lock_writes_and_restarts_nothing(rt, monkeypatch):
    from stackhull.core import locks

    federation(rt, sites=[ALPHA])
    rt.secrets.set("federation-alpha", "hull_TEST_alpha_token", kind="api_key")

    def busy(*_a, **_kw):
        raise locks.LockBusy("app:prometheus")

    monkeypatch.setattr(federation_sync.locks, "acquire", busy)
    assert run(rt) is False
    assert not (files_dir(rt) / "federation-alpha.yml").exists()
    assert restarts(rt) == 0


def test_sync_federation_is_callable_through_a_direct_context(rt):
    federation(rt, sites=[ALPHA])
    rt.secrets.set("federation-alpha", "hull_TEST_alpha_token", kind="api_key")
    ctx = build_context(StubCtx(rt), "prometheus", mode="reconcile")
    ctx.arm(60.0)
    try:
        assert sync_federation(rt, ctx) is True
    finally:
        ctx.revoke()
    assert scrape(rt, "alpha")["job_name"] == "federation-alpha"
