"""The observe alert rules Grafana provisions: PromQL, ``for``, the alert opt-out, the delete file."""

from __future__ import annotations

import re

import pytest
import yaml

import stackhull.links.observe as obs
from stackhull.core import naming

FS = 'fstype=~"ext2|ext3|ext4|xfs|btrfs|zfs|f2fs",hull_target!="",hull_alert!="off"'
ON = 'hull_target!="",hull_alert!="off"'
NO_ADDR = "without (instance, job)"
GUEST = "by (site, agent, vmid)"
CERT = f"(min {NO_ADDR} (probe_ssl_earliest_cert_expiry{{{ON}}}) - time()) / 86400"
# uid -> (PromQL, for, severity, noDataState) with the default 60 s interval and three scraped targets
EXPECTED = {
    "hull-obs-target-down": (f"min {NO_ADDR} (up{{{ON}}}) == bool 0", "5m", "critical", "OK"),
    "hull-obs-not-scraped": (f"count(up{{{ON}}}) < bool 3", "5m", "critical", "Alerting"),
    "hull-obs-fs-full": (
        f"100 * (1 - node_filesystem_avail_bytes{{{FS}}} / (node_filesystem_size_bytes{{{FS}}} > 0)) > 85", "10m",
        "warning", "OK"),
    "hull-obs-pve-storage-full": (
        f'100 * pve_disk_usage_bytes{{id=~"storage/.+",{ON}}} / (pve_disk_size_bytes{{id=~"storage/.+",{ON}}} > 0) > 85',
        "10m", "warning", "OK"),
    "hull-obs-memory-pressure": (
        f"100 * (1 - node_memory_MemAvailable_bytes{{{ON}}} / node_memory_MemTotal_bytes{{{ON}}}) > 90", "15m",
        "warning", "OK"),
    "hull-obs-systemd-failed": (f'node_systemd_unit_state{{state="failed",{ON}}} == 1', "5m", "warning", "OK"),
    "hull-obs-guest-stopped": (
        f'(pve_up{{id=~"(qemu|lxc)/.+",{ON}}} == bool 0) * on (site, agent, id) (pve_onboot_status{{{ON}}} == bool 1)',
        "5m", "warning", "OK"),
    "hull-obs-pve-node-down": (f'pve_up{{id=~"node/.+",{ON}}} == bool 0', "3m", "critical", "OK"),
    "hull-obs-probe-failed": (f"min {NO_ADDR} (probe_success{{{ON}}}) == bool 0", "3m", "critical", "OK"),
    "hull-obs-cert-expiring": (f"{CERT} < 21 >= 7", "10m", "warning", "OK"),
    "hull-obs-cert-expiry-critical": (f"{CERT} < bool 7", "10m", "critical", "OK"),
    "hull-obs-backup-overdue": (
        f"(time() - max {GUEST} (hull_backup_last_success_timestamp_seconds{{{ON}}})) > on (site, agent, vmid) "
        f"(max {GUEST} (hull_backup_expected_interval_seconds{{{ON}}}) + 7200)", "10m", "warning", "OK"),
    "hull-obs-backup-failed": (f"min {GUEST} (hull_backup_last_result{{{ON}}}) == bool 0", "1m", "critical", "OK"),
    "hull-obs-backup-uncovered": (f"max {GUEST} (hull_backup_job_covered{{{ON}}}) == bool 0", "60m", "warning", "OK"),
    "hull-obs-zfs-degraded": (
        f'max {NO_ADDR} (node_zfs_zpool_state{{state=~"degraded|faulted|offline|removed|unavail|suspended",{ON}}})'
        " == bool 1", "5m", "critical", "OK"),
    "hull-obs-smart-failing": (f"min {NO_ADDR} (smartctl_device_smart_status{{{ON}}}) == bool 0", "5m", "critical",
                               "OK"),
    "hull-obs-agent-silent": (
        'label_join(label_join((time() - max by (observe_agent, observe_site) '
        '(hull_observe_agent_last_push_timestamp_seconds{job="hull-daemon",agent=""})) > 270 '
        "and on (observe_agent, observe_site) "
        '(max by (observe_agent, observe_site) (hull_observe_agent_expected{job="hull-daemon",agent=""}) == 1), '
        '"agent", "", "observe_agent"), "site", "", "observe_site")', "1m", "critical", "OK"),
}  # fmt: skip


def _rules(text: str) -> dict[str, dict]:
    (group,) = yaml.safe_load(text)["groups"]
    return {rule["uid"]: rule for rule in group["rules"]}


@pytest.fixture(scope="module")
def text() -> str:
    return obs.observe_rules(obs.target_down_for([60, 60, 60]), 3)


def test_the_rule_promql_for_severity_and_no_data_are_pinned(text):
    rules = _rules(text)
    assert list(rules) == list(EXPECTED)
    for uid, (expr, wait, severity, no_data) in EXPECTED.items():
        rule = rules[uid]
        assert rule["data"][0]["model"]["expr"] == expr, uid
        assert (rule["for"], rule["labels"]["severity"], rule["noDataState"]) == (wait, severity, no_data), uid
        assert rule["labels"]["component"] == "observe", uid
        # a failed evaluation keeps a data rule's state; only the dead man fires on it
        assert rule["execErrState"] == ("Alerting" if uid == f"{naming.TAG}-obs-not-scraped" else "KeepLast"), uid
        assert rule["execErrState"] in ("Alerting", "Error", "OK", "KeepLast"), uid  # what Grafana accepts


def test_every_rule_has_a_for_and_a_unique_grafana_sized_uid(text):
    rules = _rules(text)
    for uid, rule in rules.items():
        assert re.fullmatch(r"\d+[ms]", rule["for"]), uid
        assert uid.startswith(f"{naming.TAG}-obs-") and len(uid) <= 40, uid
    assert set(rules) == set(obs.RULE_UIDS)
    assert len({r["title"] for r in rules.values()}) == len(rules)


def test_every_rule_carries_a_severity_the_policy_routes_on(text):
    for uid, rule in _rules(text).items():
        assert rule["labels"]["severity"] in ("critical", "warning"), uid
    assert {r["labels"]["severity"] for r in _rules(text).values()} == {"critical", "warning"}


def test_agent_silent_joins_the_expected_agents_and_fires_for_one_that_never_pushed():
    expr = _rules(obs.observe_rules("5m", 0, agent_silent_s=600))["hull-obs-agent-silent"]["data"][0]["model"]["expr"]
    # 0 (never pushed) makes time() - 0 huge, so it passes the threshold; only expected agents survive the join
    # the setting plus the receipt flush and the daemon scrape lag, so a 60 s setting cannot flap
    assert f"> {600 + obs.AGENT_SILENT_SLACK_S} and on (observe_agent, observe_site)" in expr
    assert obs.AGENT_SILENT_SLACK_S == 90 and 'hull_observe_agent_expected{job="hull-daemon",agent=""}) == 1' in expr
    assert '"agent", "", "observe_agent"' in expr and '"site", "", "observe_site"' in expr
    for bad in (59, 86401, True, "180"):
        with pytest.raises(ValueError):
            obs.observe_rules("5m", 0, agent_silent_s=bad)


def test_no_rule_holds_a_dollar_grafana_could_read_as_an_environment_variable(text):
    assert "$" not in text


def test_every_selector_reads_observe_targets_and_skips_the_ones_with_alerts_off(text):
    for uid, rule in _rules(text).items():
        if uid == "hull-obs-agent-silent":  # the hub's own receipt series, not an agent's target
            continue
        selectors = re.findall(r"\{([^}]*)\}", rule["data"][0]["model"]["expr"])
        assert selectors, uid
        assert all('hull_alert!="off"' in s and 'hull_target!=""' in s for s in selectors), uid
        # every metric name is followed by its selector: no bare metric reads a series with alerts off
        outside = re.sub(r"\{[^}]*\}", "{}", rule["data"][0]["model"]["expr"])
        outside = re.sub(r"\b(?:by|without|on)\s*\([^)]*\)", "", outside)  # grouping clauses name labels only
        names = re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\b(\{?)", outside)
        bare = {n for n, brace in names if not brace} - BARE_WORDS
        assert not bare, (uid, bare)


BARE_WORDS = {"bool", "count", "min", "max", "time"}  # operators and functions; any other bare word is a metric


def _hub_only(name: str, hub: str | None) -> str:
    """The receipt series read from the hub's own daemon only: its direct scrape, or its own agent's push of its daemon scrape."""
    direct = f'{name}{{job="hull-daemon",agent=""}}'
    pushed = f'{name}{{job="prometheus.scrape.daemon",agent="{hub}",site="{hub}",hull_target=""}}'
    return f"{direct} or {pushed}" if hub else direct


def _agent_silent(expr: str, pushed: dict, expected: dict, now: float, hub: str | None = None) -> dict:
    """Evaluate the agent-silent shape the way PromQL does, after checking the text is exactly that shape.

    ``pushed`` and ``expected`` map ``(observe_agent, observe_site)`` to a sample. A comparison without ``bool``
    filters; ``and on (...)`` keeps left samples whose label pair is on the right; ``label_join`` copies labels.
    """
    m = re.fullmatch(
        r'label_join\(label_join\(\(time\(\) - max by \(observe_agent, observe_site\) '
        r"\((.+)\)\) > (\d+) and on \(observe_agent, observe_site\) "
        r"\(max by \(observe_agent, observe_site\) \((.+)\) == 1\), "
        r'"agent", "", "observe_agent"\), "site", "", "observe_site"\)', expr)  # fmt: skip
    assert m, expr
    assert m.group(1) == _hub_only("hull_observe_agent_last_push_timestamp_seconds", hub)
    assert m.group(3) == _hub_only("hull_observe_agent_expected", hub)
    threshold = int(m.group(2))
    left = {k: now - v for k, v in pushed.items() if now - v > threshold}
    right = {k for k, v in expected.items() if v == 1}
    return {k: {"agent": k[0], "site": k[1], "value": v} for k, v in left.items() if k in right}


def test_agent_silent_fires_for_a_never_pushed_expected_agent_and_never_for_an_unexpected_one():
    expr = _rules(obs.observe_rules("5m", 0))["hull-obs-agent-silent"]["data"][0]["model"]["expr"]
    now = 1_900_000_000.0
    pushed = {("never", "a"): 0.0, ("quiet", "a"): now - 271, ("fresh", "a"): now - 269, ("gone", "b"): 0.0}
    expected = {("never", "a"): 1, ("quiet", "a"): 1, ("fresh", "a"): 1, ("gone", "b"): 0}
    firing = _agent_silent(expr, pushed, expected, now)
    assert sorted(firing) == [("never", "a"), ("quiet", "a")]  # 0 survives the join; expected == 0 suppresses it
    assert firing[("never", "a")]["agent"] == "never" and firing[("never", "a")]["site"] == "a"
    assert _agent_silent(expr, pushed, {}, now) == {}  # no expected series: nothing fires


@pytest.mark.parametrize("hub", [None, "hub-a"])
def test_agent_silent_reads_the_receipts_from_the_hubs_own_daemon_only(hub):
    expr = _rules(obs.observe_rules("5m", 0, hub=hub))["hull-obs-agent-silent"]["data"][0]["model"]["expr"]
    _agent_silent(expr, {}, {}, 0.0, hub)  # the exact shape, its two sources pinned
    assert 'job="hull-daemon",agent=""' in expr and ('agent="hub-a",site="hub-a"' in expr) == bool(hub)
    for bad in ("", "Hub", 'a"}', 3):
        with pytest.raises(ValueError):
            obs.agent_silent_expr(180, bad)


def test_the_rule_shape_is_query_reduce_threshold(text):
    (group,) = yaml.safe_load(text)["groups"]
    assert (group["orgId"], group["name"], group["folder"], group["interval"]) == (1, "observe", "StackHull alerts", "1m")
    for uid, rule in _rules(text).items():
        a, b, c = rule["data"]
        assert rule["condition"] == "C"
        assert (a["refId"], a["relativeTimeRange"], a["model"]["instant"]) == ("A", {"from": 600, "to": 0}, True)
        assert (b["model"]["type"], b["model"]["expression"], b["model"]["reducer"]) == ("reduce", "A", "last")
        assert (c["model"]["type"], c["model"]["expression"]) == ("threshold", "B")
        assert c["model"]["conditions"] == [{"evaluator": {"type": "gt", "params": [0]}}], uid


def test_only_the_provisioned_prometheus_and_grafana_expressions_are_data_sources(text):
    data = yaml.safe_load(text)
    uids = {d["datasourceUid"] for g in data["groups"] for r in g["rules"] for d in r["data"]}
    assert uids == {naming.grafana_uid("prometheus"), "__expr__"}
    found = set(re.findall(r"(?:datasourceUid|uid): (\S+)", text)) - set(obs.RULE_UIDS)
    assert found == {"hull-prometheus", "__expr__"}


def test_no_rule_names_a_receiver_so_the_default_policy_routes_them(text):
    assert "notification_settings" not in text and "receiver" not in text and "contactPoints" not in text
    assert "policies" not in yaml.safe_load(text)


@pytest.mark.parametrize("build", [lambda: obs.observe_rules("3m", 1), lambda: obs.observe_rules("3m", 0),
                                   obs.observe_rules_delete])
def test_the_files_hold_no_jinja_opener_and_read_back(build):
    text = build()
    assert not any(opener in text for opener in ("{{", "{%", "{#"))
    assert text.startswith("# Managed by StackHull") and obs.observe_rules_ok(text)


@pytest.mark.parametrize(("intervals", "expected"), [
    ([], "5m"), ([60], "5m"), ([15, 30], "5m"), ([60, 120], "6m"), ([101], "303s"), ([3600], "180m")])
def test_target_down_waits_three_intervals_and_three_minutes_at_the_least(intervals, expected):
    assert obs.target_down_for(intervals) == expected


@pytest.mark.parametrize("bad", [[0], [14], [3601], [True], ["60"]])
def test_target_down_refuses_an_interval_settings_would_refuse(bad):
    with pytest.raises(ValueError):
        obs.target_down_for(bad)


def test_the_dead_man_counts_the_scraped_targets_with_alerts_on_and_goes_with_none():
    rules = _rules(obs.observe_rules("6m", 5))
    assert rules["hull-obs-not-scraped"]["data"][0]["model"]["expr"].endswith("< bool 5")
    assert rules["hull-obs-target-down"]["for"] == rules["hull-obs-not-scraped"]["for"] == "6m"
    data = yaml.safe_load(obs.observe_rules("3m", 0))
    # every target has alerts off: no dead man, and an older one (with a higher count) is deleted by uid
    assert "hull-obs-not-scraped" not in _rules(obs.observe_rules("3m", 0))
    assert data["deleteRules"] == [{"orgId": 1, "uid": "hull-obs-not-scraped"}]


def test_the_delete_file_deletes_every_observe_rule_by_uid_and_nothing_else():
    data = yaml.safe_load(obs.observe_rules_delete())
    assert data == {"apiVersion": 1, "deleteRules": [{"orgId": 1, "uid": uid} for uid in obs.RULE_UIDS]}
    assert len(obs.RULE_UIDS) == 17


@pytest.mark.parametrize("bad", [("3", 1), ("3m", -1), ("3m", True), ("3m\nx: 1", 1)])
def test_the_builder_refuses_a_bad_duration_or_count(bad):
    with pytest.raises(ValueError):
        obs.observe_rules(*bad)


def _tamper(text: str, fn) -> str:
    data = yaml.safe_load(text)
    fn(data)
    return yaml.safe_dump(data)


@pytest.mark.parametrize("change", [
    lambda d: d["groups"][0]["rules"][0].pop("for"),
    lambda d: d["groups"][0]["rules"][0].update(uid="other"),
    lambda d: d["groups"][0]["rules"][0]["data"][0].update(datasourceUid="hull-loki"),
    lambda d: d["groups"][0]["rules"][0].update(notification_settings={"receiver": "x"}),
    lambda d: d["groups"][0]["rules"][0]["labels"].pop("severity"),
    lambda d: d["groups"][0]["rules"][0]["labels"].update(severity="info"),
    lambda d: d["groups"][0].update(folder="General"),
    lambda d: d.update(policies=[]),
    lambda d: d.update(deleteRules=[{"orgId": 1, "uid": "someone-elses"}]),
])
def test_the_read_back_check_refuses_a_file_the_builder_never_writes(text, change):
    assert obs.observe_rules_ok(text)
    assert not obs.observe_rules_ok(_tamper(text, change))
    assert not obs.observe_rules_ok("groups: [")
