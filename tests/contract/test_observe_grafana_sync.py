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
from stackhull.core import locks
from stackhull.core.settings import ObserveSettings
from stackhull.docker.controller import ExecResult
from stackhull.lifecycle import hookctx, observe_sync, records, stackfiles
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


def test_a_target_writes_the_rules_once_and_a_second_sync_is_a_no_op(env):
    sync(env.ctx())
    before = env.grafana_restarts()
    env.observe(NODE)
    sync(env.ctx())
    assert env.rules.read_text(encoding="utf-8") == obs.observe_rules("3m", 1)
    assert env.grafana_restarts() == before + 1
    assert obs.RULES_FILE in env.hook_files("grafana").read_text(encoding="utf-8").splitlines()
    sync(env.ctx())
    assert env.grafana_restarts() == before + 1  # same bytes: no restart
    assert observe_sync.run(env.ctx()) is False


def test_the_dead_man_counts_targets_with_alerts_on_and_down_waits_for_the_slowest(env):
    env.observe(NODE, QUIET, SLOW)
    sync(env.ctx())
    rules_now = by_uid(env)
    assert rules_now["hull-obs-not-scraped"]["data"][0]["model"]["expr"].endswith("< bool 2")
    assert rules_now["hull-obs-target-down"]["for"] == "6m"  # 3 x 120 s
    env.observe(QUIET)  # alerts off everywhere: no dead man, and the old one is deleted by uid
    sync(env.ctx())
    assert "hull-obs-not-scraped" not in by_uid(env)
    assert rules(env)["deleteRules"] == [{"orgId": 1, "uid": "hull-obs-not-scraped"}]


def test_with_no_target_left_the_file_deletes_every_rule_then_stays(env):
    env.observe(NODE)
    sync(env.ctx())
    restarts = env.grafana_restarts()
    env.observe(dict(NODE, enabled=False))
    sync(env.ctx())
    assert env.rules.read_text(encoding="utf-8") == obs.observe_rules_delete()
    assert env.grafana_restarts() == restarts + 1
    sync(env.ctx())
    assert env.grafana_restarts() == restarts + 1
    assert env.rules.read_text(encoding="utf-8") == obs.observe_rules_delete()


def test_a_changed_interval_rewrites_the_rules_and_restarts_grafana(env):
    env.observe(NODE)
    sync(env.ctx())
    restarts = env.grafana_restarts()
    env.observe(NODE, scrape_interval_s=300)
    sync(env.ctx())
    assert by_uid(env)["hull-obs-target-down"]["for"] == "15m"
    assert env.grafana_restarts() == restarts + 1


def test_without_the_prometheus_datasource_no_rule_is_written(env):
    env.observe(NODE)
    sync(env.ctx())
    assert env.rules.is_file()
    # the metrics-store unlinked: the datasource file holds only deleteDatasources, so the rules are deleted too
    env.stack("grafana", obs.datasource_file("prometheus")).write_text(obs.datasource_delete("Prometheus"), encoding="utf-8")
    assert observe_sync.run(env.ctx()) is True
    assert env.rules.read_text(encoding="utf-8") == obs.observe_rules_delete()


def test_without_prometheus_installed_the_rules_are_deleted(env):
    env.observe(NODE)
    sync(env.ctx())
    records.mark_removed(env.rt.db, "prometheus")
    observe_sync.run(env.ctx())
    assert env.rules.read_text(encoding="utf-8") == obs.observe_rules_delete()


def test_without_grafana_no_context_is_built_and_nothing_is_written(env, monkeypatch):
    env.observe(NODE)
    records.mark_removed(env.rt.db, "grafana")
    real = hookctx.build_context

    def only_others(jctx, app, **kw):
        assert app != "grafana", "the Grafana context must not be built without Grafana"
        return real(jctx, app, **kw)

    monkeypatch.setattr(hookctx, "build_context", only_others)
    observe_sync.run(env.ctx())
    assert not env.rules.exists()


def test_the_rules_file_is_hook_owned_so_drift_never_reports_it(env):
    stack = env.rt.paths.stacks / "grafana"
    (stack / "files").mkdir(parents=True, exist_ok=True)
    (stack / "compose.yml").write_text("services: {}\n", encoding="utf-8")  # a deployment's rendered file
    dep = records.insert_deployment(env.rt.db, "grafana", image_refs={}, render_hash="x")
    records.activate(env.rt.db, dep)
    stackfiles.harvest(env.rt, "grafana", dep)
    env.observe(NODE)
    sync(env.ctx())
    assert env.rules.is_file()
    assert stackfiles.file_drift(env.rt, "grafana", records.active_deployment(env.rt.db, "grafana")) == []


def _promtool(env, *codes):
    seq = iter([ExecResult(code, "", "") for code in codes])
    real = env.rt.docker.exec
    argv = list(observe_sync.PROMTOOL)
    env.rt.docker.exec = lambda c, a, **kw: next(seq) if list(a) == argv else real(c, a, **kw)


def test_the_dead_man_counts_only_targets_whose_file_promtool_accepted(env):
    other = {**NODE, "id": "web-2", "address": "10.0.0.6:9100"}
    env.observe(NODE, other)
    _promtool(env, 1, 0, 0, 1)  # refused together; fine without both; fine with web-1; refused with web-2
    sync(env.ctx())
    assert by_uid(env)["hull-obs-not-scraped"]["data"][0]["model"]["expr"].endswith("< bool 1")  # not 2


def test_a_target_left_unverified_is_not_counted(env):
    env.observe(NODE)
    _promtool(env, 1, 1)  # the config fails with and without it: written, but not accepted
    sync(env.ctx())
    assert observe_sync.unverified_ids(env.rt) == {"web-1"}
    assert not env.rules.exists()  # nothing counts yet, and no rules were ever written


def test_a_skipped_prometheus_section_leaves_the_rules_to_what_is_on_disk(env, monkeypatch):
    real = locks.acquire

    def busy_for_prometheus(name, **kw):
        if name == "app:prometheus":
            raise locks.LockBusy(name)
        return real(name, **kw)

    monkeypatch.setattr(observe_sync.locks, "acquire", busy_for_prometheus)
    observe_sync._reset_retry()
    env.observe(NODE)
    observe_sync.run(env.ctx())
    assert not env.rules.exists()  # no scrape file yet: the dead man must not expect one
    assert observe_sync.retry_pending()
    observe_sync._reset_retry()
