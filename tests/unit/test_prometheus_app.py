"""WP-258: the Prometheus bundled app (manifest, command flags, rendered config, capabilities)."""

from __future__ import annotations

import re

import pytest
import yaml

from stackhull.apps.registry import Registry
from stackhull.apps.stacks import STACKS
from stackhull.render.files import load_templates, render_files


@pytest.fixture(scope="module")
def manifest():
    return Registry.load().get("prometheus")


def test_the_manifest_is_in_the_registry_and_in_the_observe_stack(manifest):
    main = manifest.containers.main
    assert (manifest.id, manifest.group) == ("prometheus", "observe")
    assert (main.image, main.tag, main.runs_as, main.web_port) == ("docker.io/prom/prometheus", "v3.16.0", "uid", 9090)
    assert "prometheus" in STACKS["observe"].core


def test_the_tag_fits_its_update_series_and_the_notes_link_keeps_the_v(manifest):
    update = manifest.containers.main.update
    assert update.scheme == "semver" and re.fullmatch(update.series, "v3.16.0")
    assert not re.fullmatch(update.series, "3.16.0") and not re.fullmatch(update.series, "v4.0.0")
    assert update.release_notes.replace("{tag}", "v3.16.0") == (
        "https://github.com/prometheus/prometheus/releases/tag/v3.16.0")  # {version} would drop the v: a 404
    assert update.notes.repo == "prometheus/prometheus"


def test_nothing_can_change_it_over_http_and_retention_is_fixed(manifest):
    cmd = manifest.containers.main.command
    assert cmd == (
        "--config.file=/etc/prometheus/prometheus.yml", "--storage.tsdb.path=/prometheus",
        "--storage.tsdb.retention.time=15d")  # fmt: skip
    assert not [c for c in cmd if "lifecycle" in c or "admin" in c]
    assert not manifest.settings  # a setting reaches an env var only; `command` takes no template


def test_the_tsdb_is_app_data_that_a_snapshot_skips_and_the_config_is_the_stack_files(manifest):
    mounts = [m.model_dump() for m in manifest.containers.main.mounts]
    assert {"kind": "config", "subpath": "data", "target": "/prometheus", "read_only": False} in mounts
    assert {"kind": "files", "subpath": None, "target": "/etc/prometheus"} in mounts
    assert manifest.snapshot.exclude == ("data",)


def test_it_is_never_an_open_lan_port_and_always_behind_sso(manifest):
    assert (manifest.exposure.default, manifest.exposure.allowed) == ("internal", ("internal", "domain"))
    assert (manifest.auth.default, manifest.auth_allowed) == ("sso", ("sso",))
    assert not manifest.own_login and manifest.login_check is None


def test_health_is_the_ready_endpoint(manifest):
    probe = manifest.health.probe()
    assert (probe.port, probe.path, probe.expect) == (9090, "/-/ready", (200,))


def test_it_provides_a_metrics_store_and_consumes_metrics_from_any_number_of_apps(manifest):
    (prov,) = manifest.provides
    assert (prov.capability, prov.port, prov.path, prov.auth) == ("metrics-store", 9090, "/", None)
    (cons,) = manifest.consumes
    assert (cons.capability, cons.need, cons.cardinality) == ("metrics", "optional", "many")


def test_it_holds_no_secret_and_no_env(manifest):
    assert not manifest.secrets and not manifest.containers.main.env and manifest.auto_update.default


def test_the_rendered_config_scrapes_itself_and_reads_the_scrape_directory():
    templates = load_templates("prometheus")
    assert sorted(templates) == ["prometheus.yml"]
    text = render_files(templates, {"app": {"id": "prometheus"}}, lambda n: pytest.fail("no secret"))["prometheus.yml"]
    doc = yaml.safe_load(text)
    assert doc["global"]["scrape_interval"] == "30s"
    assert doc["scrape_config_files"] == ["/etc/prometheus/scrape/*.yml"]
    (job,) = doc["scrape_configs"]
    assert job["job_name"] == "prometheus" and job["static_configs"][0]["targets"] == ["localhost:9090"]
