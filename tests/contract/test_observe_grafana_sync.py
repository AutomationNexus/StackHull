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
from stackhull.core import activity
from stackhull.core.settings import AgentScrape, ObserveAgent, ObserveSettings
from stackhull.lifecycle import observe_sync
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


# ------------------------------------------------------------------ notifications from the notification settings

SMTP_PASSWORD = "Smtp-Pass-for-the-test-9"  # nosec - a test value
NTFY_TOKEN_VALUE = "tk_contracttesttoken0123456"  # nosec - a test value


def _channel(env, kind: str) -> None:
    from stackhull.notify import channels

    if kind == "ntfy":
        channels.save(env.rt.db, env.rt.secrets, "phone", "ntfy", {"server": "https://ntfy.example.com"}, [],
                      secret_values={"topic": "hull-alerts", "token": NTFY_TOKEN_VALUE})  # fmt: skip
    else:
        channels.save(env.rt.db, env.rt.secrets, "mail", "smtp",
                      {"host": "smtp.example.com", "port": 587, "security": "starttls", "username": "alerts",
                       "from": "alerts@example.com", "to": "ops@example.com"}, [],
                      secret_values={"password": SMTP_PASSWORD})  # fmt: skip


def _ship_ini(env) -> None:
    """The install renders the app's ``files/grafana.ini``; this runtime installs without rendering files."""
    path = env.stack("grafana", obs.GRAFANA_INI)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(obs.grafana_ini(None), encoding="utf-8")


def _grafana_texts(env) -> str:
    root = env.stack("grafana", "")
    return "".join(p.read_text(encoding="utf-8") for p in root.rglob("*")
                   if p.is_file() and p.name != "smtp-password")  # fmt: skip


@pytest.mark.parametrize("kinds", [(), ("ntfy",), ("smtp",), ("ntfy", "smtp")])
def test_each_combination_of_channels_writes_a_policy_and_the_password_only_in_its_file(env, kinds, caplog):
    _ship_ini(env)
    for kind in kinds:
        _channel(env, kind)
    sync(env.ctx())
    policy = env.stack("grafana", obs.NOTIFY_FILE)
    ini = env.stack("grafana", obs.GRAFANA_INI).read_text(encoding="utf-8")
    password = env.stack("grafana", obs.SMTP_PASSWORD_FILE)
    if not kinds:
        assert not policy.exists() and not password.exists() and ini == obs.grafana_ini(None)
        return
    data = yaml.safe_load(policy.read_text(encoding="utf-8"))
    (tree,) = data["policies"]
    assert tree["receiver"] == (obs.EMAIL_CONTACT if "smtp" in kinds else obs.NTFY_CONTACT)
    assert ("enabled = true" in ini) == ("smtp" in kinds) and password.exists() == ("smtp" in kinds)
    if "smtp" in kinds:
        assert password.read_text(encoding="utf-8") == SMTP_PASSWORD
    assert SMTP_PASSWORD not in _grafana_texts(env) and SMTP_PASSWORD not in caplog.text
    assert NTFY_TOKEN_VALUE not in caplog.text


def test_removing_every_channel_resets_the_tree_and_drops_the_password(env):
    from stackhull.notify import channels

    _ship_ini(env)
    _channel(env, "smtp")
    sync(env.ctx())
    assert env.stack("grafana", obs.SMTP_PASSWORD_FILE).exists()
    channels.delete(env.rt.db, env.rt.secrets, "mail")
    env.rt.docker.calls.clear()
    sync(env.ctx())
    data = yaml.safe_load(env.stack("grafana", obs.NOTIFY_FILE).read_text(encoding="utf-8"))
    assert data["resetPolicies"] == [obs.ORG_ID] and "policies" not in data
    assert not env.stack("grafana", obs.SMTP_PASSWORD_FILE).exists()
    assert env.stack("grafana", obs.GRAFANA_INI).read_text(encoding="utf-8") == obs.grafana_ini(None)
    assert env.grafana_restarts() == 1
    env.rt.docker.calls.clear()
    sync(env.ctx())  # Grafana restarted on the reset and applied it: the file goes, so an own tree stays
    assert not env.stack("grafana", obs.NOTIFY_FILE).exists() and env.grafana_restarts() == 0
    assert not (env.rt.paths.stacks / "grafana" / ".notify-sync.json").exists()
    sync(env.ctx())  # nothing left to do
    assert not env.stack("grafana", obs.NOTIFY_FILE).exists() and env.grafana_restarts() == 0


def test_a_reset_written_while_grafana_is_stopped_stays_until_it_has_started(env):
    from stackhull.notify import channels

    _ship_ini(env)
    _channel(env, "ntfy")
    sync(env.ctx())
    channels.delete(env.rt.db, env.rt.secrets, "phone")
    env.rt.docker.stop_container("hull-grafana")
    for _ in range(2):  # stopped: the reset waits for the next start, however many syncs run
        sync(env.ctx())
        data = yaml.safe_load(env.stack("grafana", obs.NOTIFY_FILE).read_text(encoding="utf-8"))
        assert data["resetPolicies"] == [obs.ORG_ID]
    env.rt.docker.start_container("hull-grafana")
    sync(env.ctx())
    assert not env.stack("grafana", obs.NOTIFY_FILE).exists()


def test_a_channel_back_after_a_reset_writes_the_tree_again(env):
    from stackhull.notify import channels

    _ship_ini(env)
    _channel(env, "ntfy")
    sync(env.ctx())
    channels.delete(env.rt.db, env.rt.secrets, "phone")
    sync(env.ctx())
    _channel(env, "ntfy")
    sync(env.ctx())
    data = yaml.safe_load(env.stack("grafana", obs.NOTIFY_FILE).read_text(encoding="utf-8"))
    assert data["policies"][0]["receiver"] == obs.NTFY_CONTACT
    assert observe_sync._notify_state(env.rt) == {"used": ["ntfy"]}  # no reset pending any more


def test_a_render_without_the_shipped_ini_gets_no_password_file(env):
    _channel(env, "smtp")
    sync(env.ctx())
    assert not env.stack("grafana", obs.GRAFANA_INI).exists()
    assert not env.stack("grafana", obs.SMTP_PASSWORD_FILE).exists()
    # no SMTP in Grafana yet: no email contact point either (it could never send), and the skip is said once
    assert not env.stack("grafana", obs.NOTIFY_FILE).exists()
    sync(env.ctx())
    rows = activity.list_recent(env.rt.db, 20, action=observe_sync.SKIP_ACTION)
    assert [(r.target, r.detail["reason"]) for r in rows] == [("mail", "Grafana was rendered before its SMTP settings: redeploy Grafana")]


def test_a_channel_grafana_cannot_use_is_skipped_and_said_once(env, caplog):
    from stackhull.notify import channels

    _ship_ini(env)
    channels.save(env.rt.db, env.rt.secrets, "mail", "smtp",
                  {"host": "smtp.example.com", "port": 587, "security": "tls", "username": "alerts",
                   "from": "Ops <alerts@example.com>", "to": "ops@example.com"}, [],
                  secret_values={"password": SMTP_PASSWORD})  # fmt: skip
    sync(env.ctx())
    sync(env.ctx())
    rows = activity.list_recent(env.rt.db, 20, action=observe_sync.SKIP_ACTION)
    assert len(rows) == 1 and "port 465 or STARTTLS" in rows[0].detail["reason"]
    assert SMTP_PASSWORD not in str(rows[0].detail) and SMTP_PASSWORD not in caplog.text
    assert not env.stack("grafana", obs.NOTIFY_FILE).exists()


def _sink(env) -> None:
    path = env.stack("grafana", obs.contact_point_file("ntfy"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(obs.contact_point("ntfy", "StackHull ntfy", "http://ntfy:80/hull-grafana?template=grafana",
                                      scheme="Bearer", credentials="tk_" + "s" * 29), encoding="utf-8")  # fmt: skip


def test_a_linked_sink_alerts_without_any_channel_and_the_first_tree_is_said(env):
    _ship_ini(env)
    _sink(env)
    sync(env.ctx())
    sync(env.ctx())
    data = yaml.safe_load(env.stack("grafana", obs.NOTIFY_FILE).read_text(encoding="utf-8"))
    (receiver,) = data["contactPoints"][0]["receivers"]
    assert receiver["settings"]["url"].startswith("http://ntfy:80/hull-grafana")
    rows = activity.list_recent(env.rt.db, 20, action=observe_sync.POLICY_ACTION)
    assert [r.detail for r in rows] == [{"receivers": ["ntfy"]}]


def test_an_operators_own_ntfy_channel_wins_over_the_sink(env):
    _ship_ini(env)
    _sink(env)
    _channel(env, "ntfy")
    sync(env.ctx())
    data = yaml.safe_load(env.stack("grafana", obs.NOTIFY_FILE).read_text(encoding="utf-8"))
    assert data["contactPoints"][0]["receivers"][0]["settings"]["url"].startswith("https://ntfy.example.com/")


def test_a_secret_that_cannot_be_read_keeps_the_files_and_grafana_running(env):
    from stackhull.notify import channels

    _ship_ini(env)
    _channel(env, "smtp")
    sync(env.ctx())
    before = _grafana_texts(env)
    env.rt.secrets.delete(channels.secret_name("mail", "password"))  # a store that fails to read it, this once
    env.rt.docker.calls.clear()
    sync(env.ctx())
    assert _grafana_texts(env) == before and env.grafana_restarts() == 0
    assert env.stack("grafana", obs.SMTP_PASSWORD_FILE).read_text(encoding="utf-8") == SMTP_PASSWORD
