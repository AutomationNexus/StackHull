"""The observe-target builders: one scrape job per target, never a credential in a scrape file."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import yaml

from stackhull.core.settings import ObserveTarget
from stackhull.links import observe as obs

NODE = {"id": "web-1", "kind": "node", "address": "10.0.0.5:9100"}
PVE = {"id": "pve-a", "kind": "pve", "address": "pve.example.com", "pve_user": "monitor@pve",
       "pve_token_name": "hull"}  # fmt: skip
TOKEN = "hull_TEST_observe_token"


def job(target, interval=60):
    text = obs.observe_scrape(target, interval)
    assert text.startswith(obs.HEADER)
    jobs = yaml.safe_load(text)["scrape_configs"]
    assert len(jobs) == 1
    return jobs[0]


def test_file_names_use_an_underscore_no_app_id_can_hold():
    assert obs.observe_scrape_file("web-1") == "scrape/observe_web-1.yml"
    assert obs.observe_cred_file("web-1") == "scrape/observe_web-1.cred"


@pytest.mark.parametrize("bad", ["../x", "Web", "a b", "", "x" * 33, "a/b", None])
def test_a_crafted_id_never_shapes_a_path(bad):
    with pytest.raises(ValueError):
        obs.observe_scrape_file(bad)
    with pytest.raises(ValueError):
        obs.observe_cred_file(bad)


def test_a_plain_node_target_renders_the_documented_job():
    assert job(ObserveTarget(**NODE)) == {
        "job_name": "observe_web-1",
        "metrics_path": "/metrics",
        "scrape_interval": "60s",
        "static_configs": [{"targets": ["10.0.0.5:9100"], "labels": {
            "host": "web-1", "hull_target": "web-1", "hull_target_kind": "node"}}],
    }


def test_labels_interval_and_alert_opt_out():
    t = ObserveTarget(**NODE, host="web1", role="hypervisor", site="lab", interval_s=30, alerts=False)
    j = job(t, interval=120)
    assert j["scrape_interval"] == "30s"  # the target's own interval wins
    assert j["static_configs"][0]["labels"] == {
        "host": "web1", "role": "hypervisor", "site": "lab", "hull_target": "web-1", "hull_target_kind": "node",
        "hull_alert": "off"}  # fmt: skip


def test_https_without_tls_check_and_a_proxy_path():
    t = ObserveTarget(**{**NODE, "address": "proxy.example.com:443"}, scheme="https", tls_verify=False,
                      metrics_path="/node/web-1/metrics")  # fmt: skip
    j = job(t)
    assert j["scheme"] == "https" and j["tls_config"] == {"insecure_skip_verify": True}
    assert j["metrics_path"] == "/node/web-1/metrics"
    assert "tls_config" not in job(ObserveTarget(**NODE, scheme="https"))


def test_basic_auth_names_the_credential_file_only():
    j = job(ObserveTarget(**NODE, auth="basic", auth_user="scraper"))
    assert j["basic_auth"] == {"username": "scraper", "password_file": "/etc/prometheus/scrape/observe_web-1.cred"}
    assert "authorization" not in j


def test_bearer_auth_names_the_credential_file_only():
    j = job(ObserveTarget(**NODE, auth="bearer"))
    assert j["authorization"] == {"type": "Bearer", "credentials_file": "/etc/prometheus/scrape/observe_web-1.cred"}


def test_a_pve_target_is_scraped_through_the_exporter():
    j = job(ObserveTarget(**PVE))
    assert j == {
        "job_name": "observe_pve-a",
        "metrics_path": "/pve",
        "scrape_interval": "60s",
        "params": {"module": ["pve-a"], "cluster": ["1"], "node": ["1"]},
        "static_configs": [{"targets": ["pve.example.com:8006"], "labels": {
            "host": "pve-a", "hull_target": "pve-a", "hull_target_kind": "pve"}}],
        "relabel_configs": [
            {"source_labels": ["__address__"], "target_label": "__param_target"},
            {"source_labels": ["__param_target"], "target_label": "instance"},
            {"target_label": "__address__", "replacement": "pve-exporter:9221"},
        ],
    }
    assert "basic_auth" not in j and "authorization" not in j


@pytest.mark.parametrize(("field", "bad"), [
    ("id", "../x"), ("address", "x.example.com:9100/evil"), ("address", "x.example.com"),
    ("metrics_path", "/a b"), ("host", 'a"b'), ("kind", "snmp"), ("interval_s", 5), ("auth", "digest"),
    ("scheme", "ftp"),
])  # fmt: skip
def test_a_stored_row_that_skipped_validation_still_cannot_shape_the_yaml(field, bad):
    raw = SimpleNamespace(**{**ObserveTarget(**NODE).model_dump(), field: bad})
    with pytest.raises(ValueError):
        obs.observe_scrape(raw, 60)


def test_the_python_check_accepts_every_built_file_and_refuses_others():
    targets = [ObserveTarget(**NODE), ObserveTarget(**PVE), ObserveTarget(**NODE, auth="bearer"),
               ObserveTarget(**NODE, scheme="https", tls_verify=False, auth="basic", auth_user="u")]  # fmt: skip
    for t in targets:
        assert obs.observe_scrape_ok(obs.observe_scrape(t, 60), t.id)
    good = obs.observe_scrape(targets[0], 60)
    assert not obs.observe_scrape_ok(good, "other")
    assert not obs.observe_scrape_ok("scrape_configs: [", "web-1")
    assert not obs.observe_scrape_ok(good.replace("metrics_path", "honor_labels: true\n  metrics_path"), "web-1")
    assert not obs.observe_scrape_ok(good + "global: {}\n", "web-1")
    assert not obs.observe_scrape_ok("scrape_configs: []\n", "web-1")


def test_pve_modules_key_each_module_at_the_top_level():
    text = obs.pve_modules([ObserveTarget(**PVE), ObserveTarget(**NODE),
                            ObserveTarget(**{**PVE, "id": "pve-b", "verify_ssl": False})],
                           {"pve-a": TOKEN, "pve-b": TOKEN + "b", "web-1": "ignored"})  # fmt: skip
    assert text.startswith(obs.HEADER)
    assert yaml.safe_load(text) == {
        "pve-a": {"user": "monitor@pve", "token_name": "hull", "token_value": TOKEN, "verify_ssl": True},
        "pve-b": {"user": "monitor@pve", "token_name": "hull", "token_value": TOKEN + "b", "verify_ssl": False},
    }


def test_pve_modules_leave_out_a_target_without_a_token_and_refuse_a_bad_one():
    assert yaml.safe_load(obs.pve_modules([ObserveTarget(**PVE)], {})) == {}
    with pytest.raises(ValueError) as err:
        obs.pve_modules([ObserveTarget(**PVE)], {"pve-a": "has a space"})
    assert "has a space" not in str(err.value)


def test_no_credential_ever_reaches_a_scrape_file():
    for t in (ObserveTarget(**PVE), ObserveTarget(**NODE, auth="bearer")):
        assert TOKEN not in obs.observe_scrape(t, 60)
