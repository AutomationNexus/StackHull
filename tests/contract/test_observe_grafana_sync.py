"""The observe alert rules through the real link engine: the links sync writes Grafana's ``alerting/observe-rules.yml``.

The file goes through a Grafana hook context (``.hook-files``), only while a target is scraped and the
``hull-prometheus`` datasource is provisioned. Without a target a written file becomes ``deleteRules``; Grafana
restarts only when the bytes changed.
"""

from __future__ import annotations

import pytest
import yaml
from _observe_helpers import observe_env

import stackhull.links.observe as obs
from stackhull.core.settings import ObserveSettings
from stackhull.docker.controller import ExecResult
from stackhull.lifecycle import observe_sync
from stackhull.links.reconcile import sync

NODE = {"id": "web-1", "kind": "node", "address": "10.0.0.5:9100"}
QUIET = {"id": "web-3", "kind": "node", "address": "10.0.0.7:9100", "alerts": False}
SLOW = {"id": "web-4", "kind": "node", "address": "10.0.0.8:9100", "interval_s": 120}


@pytest.fixture
def env(state_dir, tmp_path, monkeypatch):
    e = observe_env(state_dir, tmp_path, monkeypatch, "prometheus", "grafana")
    e.observe = lambda *targets, **kw: setattr(e.rt, "settings", e.rt.settings.model_copy(
        update={"observe": ObserveSettings(targets=list(targets), **kw)}))  # fmt: skip
    e.rules = e.stack("grafana", obs.RULES_FILE)
    e.grafana_restarts = lambda: e.docker_restarts().count("hull-grafana")
    return e


def rules(env) -> dict:
    return yaml.safe_load(env.rules.read_text(encoding="utf-8"))


def by_uid(env) -> dict[str, dict]:
    (group,) = rules(env)["groups"]
    return {rule["uid"]: rule for rule in group["rules"]}


def test_no_target_and_no_rules_written_before_means_no_file(env):
    sync(env.ctx())
    assert env.stack("grafana", obs.datasource_file("prometheus")).is_file()  # the metrics-store link is there
    assert not env.rules.exists() and env.grafana_restarts() == 0


def _promtool(env, *codes):
    seq = iter([ExecResult(code, "", "") for code in codes])
    real = env.rt.docker.exec
    argv = list(observe_sync.PROMTOOL)
    env.rt.docker.exec = lambda c, a, **kw: next(seq) if list(a) == argv else real(c, a, **kw)
