"""The Prometheus and Loki retention renderer: the install template's bytes at the defaults, one line changed else."""

from __future__ import annotations

import difflib

import pytest
import yaml

from stackhull.core.settings import FederationSettings, ObserveSettings, Settings
from stackhull.observe import retention
from stackhull.render.files import load_templates, render_files


def _installed(app_id: str, name: str) -> str:
    # only the config file: a sibling template may read a secret (Prometheus' web.yml), this one never does
    template = {name: load_templates(app_id)[name]}
    rendered = render_files(template, {"app": {"id": app_id}}, lambda n: pytest.fail("no secret"))
    return rendered[name].decode("utf-8")


def _changed(a: str, b: str) -> list[str]:
    return [line for line in difflib.ndiff(a.splitlines(), b.splitlines()) if line[:1] in "+-"]


def test_the_defaults_are_the_install_templates_byte_for_byte():
    assert retention.prometheus_config(15).encode() == _installed("prometheus", "prometheus.yml").encode()
    assert retention.loki_config(14).encode() == _installed("loki", "loki.yml").encode()
    out = retention.configs(Settings())  # a standalone host with nothing set
    assert out == {"prometheus": _installed("prometheus", "prometheus.yml"), "loki": _installed("loki", "loki.yml")}


def test_a_hub_gets_90_and_30_days_and_only_the_retention_changes():
    hub = Settings(federation=FederationSettings(role="hub"))
    out = retention.configs(hub)
    prom, loki = yaml.safe_load(out["prometheus"]), yaml.safe_load(out["loki"])
    assert prom["storage"]["tsdb"]["retention"]["time"] == "90d"
    assert loki["limits_config"]["retention_period"] == "720h" and loki["compactor"]["retention_enabled"] is True
    assert _changed(_installed("prometheus", "prometheus.yml"), out["prometheus"]) == [
        "-       time: 15d", "+       time: 90d"]  # fmt: skip
    assert len(_changed(_installed("loki", "loki.yml"), out["loki"])) == 4  # the header note and the period
    assert "30 days of retention" in out["loki"]


def test_a_set_value_wins_over_the_role():
    s = Settings(federation=FederationSettings(role="hub"), observe=ObserveSettings(retention_metrics_days=7))
    out = retention.configs(s)
    assert "time: 7d" in out["prometheus"] and "retention_period: 720h" in out["loki"]


@pytest.mark.parametrize("bad", [0, -1, 3651, True, "15"])
def test_bad_days_are_refused(bad):
    with pytest.raises(ValueError, match="retention days"):
        retention.prometheus_config(bad)
    with pytest.raises(ValueError, match="retention days"):
        retention.loki_config(bad)


def test_a_template_without_the_anchor_is_an_error(monkeypatch):
    monkeypatch.setattr(retention, "_template", lambda app, name: "global: {}\n")
    with pytest.raises(retention.RetentionTemplateError):
        retention.prometheus_config(30)
    with pytest.raises(retention.RetentionTemplateError):
        retention.loki_config(30)
