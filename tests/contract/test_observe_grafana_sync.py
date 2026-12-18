"""The observe alert rules through the real link engine: the links sync writes Grafana's ``alerting/observe-rules.yml``.

The file goes through a Grafana hook context (``.hook-files``), only while this hub has an observe agent and the
``hull-prometheus`` datasource is provisioned. Without an agent a written file becomes ``deleteRules``; Grafana
restarts only when the bytes changed. The 1.x dead-man rule (it counted scrape files) is never written.
"""

from __future__ import annotations

import pytest
import yaml
from _observe_helpers import observe_env

import stackhull.links.observe as obs
from stackhull.core.settings import AgentScrape, ObserveAgent, ObserveSettings
from stackhull.links.reconcile import sync

DEAD_MAN = f"{obs.RULE_UID_PREFIX}not-scraped"


def agent(agent_id: str, *scrapes: AgentScrape) -> ObserveAgent:
    return ObserveAgent(id=agent_id, name=agent_id, kind="node", site="hub", scrape=list(scrapes))


@pytest.fixture
def env(state_dir, tmp_path, monkeypatch):
    e = observe_env(state_dir, tmp_path, monkeypatch, "prometheus", "grafana")
    e.observe = lambda *agents: setattr(e.rt, "settings", e.rt.settings.model_copy(
        update={"observe": ObserveSettings(agents=list(agents))}))  # fmt: skip
    e.rules = e.stack("grafana", obs.RULES_FILE)
    e.grafana_restarts = lambda: e.docker_restarts().count("hull-grafana")
    return e


def rules(env) -> dict:
    return yaml.safe_load(env.rules.read_text(encoding="utf-8"))


def by_uid(env) -> dict[str, dict]:
    (group,) = rules(env)["groups"]
    return {rule["uid"]: rule for rule in group["rules"]}


def test_no_agent_and_no_rules_written_before_means_no_file(env):
    sync(env.ctx())
    assert env.stack("grafana", obs.datasource_file("prometheus")).is_file()  # the metrics-store link is there
    assert not env.rules.exists() and env.grafana_restarts() == 0


def test_an_agent_writes_the_rules_once_without_the_dead_man(env):
    env.observe(agent("pve-a", AgentScrape(id="pve", kind="pve-exporter", address="localhost")))
    sync(env.ctx())
    uids = by_uid(env)
    assert uids and DEAD_MAN not in uids and set(uids) < set(obs.RULE_UIDS)
    assert rules(env)["deleteRules"] == [{"orgId": obs.ORG_ID, "uid": DEAD_MAN}]
    assert obs.observe_rules_ok(env.rules.read_text(encoding="utf-8")) and env.grafana_restarts() == 1
    env.rt.docker.calls.clear()
    sync(env.ctx())  # nothing changed: no rewrite, no restart
    assert env.grafana_restarts() == 0


def test_the_longest_alerting_scrape_interval_sets_target_down(env):
    slow = AgentScrape(id="nas", kind="generic", address="10.0.0.8:9100", interval_s=120)
    quiet = AgentScrape(id="lab", kind="generic", address="10.0.0.9:9100", interval_s=600, alerts=False)
    env.observe(agent("pve-a", slow, quiet))
    sync(env.ctx())
    assert by_uid(env)[f"{obs.RULE_UID_PREFIX}target-down"]["for"] == "6m"  # three of 120 s; the quiet one is skipped


def test_removing_every_agent_turns_the_file_into_deletes(env):
    env.observe(agent("pve-a"))
    sync(env.ctx())
    assert env.rules.is_file()
    env.observe()
    env.rt.docker.calls.clear()
    sync(env.ctx())
    assert rules(env) == yaml.safe_load(obs.observe_rules_delete()) and env.grafana_restarts() == 1
