"""A push agent's rendered Alloy config and bundle: golden node and site configs, escaping, no secret anywhere."""

from __future__ import annotations

import importlib.util
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from stackhull.core.settings import AgentProbe, AgentScrape, ObserveAgent
from stackhull.observe import agent_config as ac

GOLDEN = Path(__file__).parent / "golden_observe_agent"
HUB = "https://hub.example.com"
NODE = {
    "id": "pve-a", "name": 'Proxmox "A" \\ node', "kind": "node", "site": "home",
    "scrape": [
        {"id": "vm-web", "kind": "node_exporter", "address": "10.0.0.5", "role": "web"},
        {"id": "pve", "kind": "pve-exporter", "address": "localhost", "role": "hypervisor"},
        {"id": "ha", "kind": "ha", "address": "10.0.0.7", "auth": "bearer", "alerts": False},
        {"id": "chr", "kind": "snmp", "address": "10.0.0.1", "module": "if_mib"},
        {"id": "gen", "kind": "generic", "address": "[2001:db8::2]:9999", "scheme": "https", "tls_verify": False,
         "auth": "basic", "auth_user": "scraper", "interval_s": 30},
        {"id": "cadv", "kind": "cadvisor", "address": "10.0.0.9", "enabled": False},
    ],
    "probes": [
        {"id": "web", "module": "http", "target": 'https://example.com/a?b="c\\d'},
        {"id": "gw", "module": "icmp", "target": "10.0.0.1"},
        {"id": "smtp", "module": "tcp", "target": "mail.example.com:25", "alerts": False},
    ],
}  # fmt: skip
SITE = {"id": "site-b", "name": "Site B", "kind": "site", "site": "site-b",
        "probes": [{"id": "panel", "module": "http", "target": "https://panel.example.com/"}]}  # fmt: skip


def _golden(name: str, text: str) -> None:
    path = GOLDEN / name
    if os.environ.get("HULL_UPDATE_GOLDENS") == "1":
        assert not os.environ.get("CI"), "HULL_UPDATE_GOLDENS is refused when CI is set"
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    assert text == path.read_text(encoding="utf-8")


def test_node_agent_config_matches_its_golden():
    _golden("node.alloy", ac.render(ObserveAgent.model_validate(NODE), HUB))


def test_site_agent_config_matches_its_golden():
    agent = ObserveAgent.model_validate(SITE)
    _golden("site.alloy", ac.render(agent, HUB))
    _golden("site-files.alloy", ac.render(agent, HUB, secrets="file", daemon="172.30.0.1:8443"))


def test_the_push_token_is_an_env_reference_on_both_ingest_paths():
    text = ac.render(ObserveAgent.model_validate(NODE), HUB + "/")
    assert text.count('credentials = sys.env("HULL_INGEST_TOKEN")') == 2
    assert f'url = "{HUB}/api/observe/ingest/metrics"' in text and f'url = "{HUB}/api/observe/ingest/logs"' in text
    assert "cadv" not in text  # a disabled scrape is left out
    assert "Proxmox" not in text  # the display name never reaches the config
    assert 'metrics_path    = "/pve"' in text  # the exporter's own path


def test_a_quote_or_backslash_in_a_probe_url_is_escaped():
    text = ac.render(ObserveAgent.model_validate(NODE), HUB)
    assert r'address = "https://example.com/a?b=\"c\\d"' in text
    # every line holds balanced (unescaped) double quotes: nothing broke out of a string
    for line in text.splitlines():
        assert len(re.findall(r'(?<!\\)(?:\\\\)*"', line)) % 2 == 0, line


@pytest.mark.parametrize("value", ["a\nb", "a\rb", "a\x00b", "a\x1bb", "a\x85b", 3, None])
def test_river_string_refuses_control_characters_and_non_strings(value):
    with pytest.raises(ValueError):
        ac.river_string(value)


def test_river_string_escapes():
    assert ac.river_string('x"y\\z') == '"x\\"y\\\\z"'
    assert ac.river_string("caf\u00e9") == '"caf\u00e9"'


def _bad_scrape(**over):
    base = {"id": "s", "kind": "node_exporter", "address": "10.0.0.5:9100", "name": None, "enabled": True,
            "host": None, "role": None, "alerts": True, "interval_s": None, "scheme": "http", "tls_verify": True,
            "metrics_path": None, "auth": "none", "auth_user": None, "module": None}  # fmt: skip
    return AgentScrape.model_construct(**{**base, **over})


@pytest.mark.parametrize("over", [
    {"id": 'a"b'}, {"id": "a_b"}, {"id": "A"}, {"host": 'x" }\nfoo {'}, {"role": "a b"},
    {"address": '10.0.0.5"}'}, {"address": "10.0.0.5:9100/x"}, {"metrics_path": '/m"'},
    {"metrics_path": "/m\nx"}, {"auth": "basic", "auth_user": 'u"'}, {"interval_s": 5}, {"scheme": "ftp"},
    {"kind": "snmp", "module": 'if"mib'},
])  # fmt: skip
def test_a_stored_value_that_skipped_validation_cannot_shape_the_config(over):
    agent = ObserveAgent.model_construct(id="pve-a", name="n", kind="node", site="home", ingest_url=None,
                                         expected=True, scrape=[_bad_scrape(**over)], probes=[])  # fmt: skip
    with pytest.raises(ValueError):
        ac.render(agent, HUB)


def test_a_probe_or_agent_id_that_skipped_validation_is_refused():
    probe = AgentProbe.model_construct(id="p\"", module="http", target="https://example.com/", name=None,
                                       enabled=True, alerts=True, interval_s=None)  # fmt: skip
    agent = ObserveAgent.model_construct(id="pve-a", name="n", kind="node", site="home", ingest_url=None,
                                         expected=True, scrape=[], probes=[probe])  # fmt: skip
    with pytest.raises(ValueError):
        ac.render(agent, HUB)
    bad = ObserveAgent.model_construct(id='x"', name="n", kind="node", site="home", ingest_url=None,
                                       expected=True, scrape=[], probes=[])  # fmt: skip
    with pytest.raises(ValueError):
        ac.render(bad, HUB)


@pytest.mark.parametrize("base", ["http://hub.example.com", "https://hub.example.com/x", "https://u:p@hub.example.com",
                                  "https://hub.example.com?q", 'https://hub.example.com"'])  # fmt: skip
def test_an_ingest_base_that_is_not_a_bare_https_url_is_refused(base):
    with pytest.raises(ValueError):
        ac.render(ObserveAgent.model_validate(SITE), base)


def test_a_site_daemon_address_is_checked():
    with pytest.raises(ValueError):
        ac.render(ObserveAgent.model_validate(SITE), HUB, daemon='192.0.2.4"} x {')


def _settings(ingest_hosts=(), domain=None):
    return SimpleNamespace(observe=SimpleNamespace(ingest_hosts=list(ingest_hosts)),
                           edge=SimpleNamespace(domain=domain, panel_host="stackhull"))  # fmt: skip


def test_ingest_base_prefers_the_agent_then_an_ingest_host_then_the_panel():
    agent = ObserveAgent.model_validate({**SITE, "ingest_url": "https://in.example.com:8443"})
    plain = ObserveAgent.model_validate(SITE)
    assert ac.ingest_base(_settings(["ingest.example.com"], "example.com"), agent) == "https://in.example.com:8443"
    assert ac.ingest_base(_settings(["ingest.example.com"], "example.com"), plain) == "https://ingest.example.com"
    assert ac.ingest_base(_settings((), "example.com"), plain) == "https://stackhull.example.com"
    with pytest.raises(ac.NoIngestUrl):
        ac.ingest_base(_settings(), plain)


def test_bundle_files_modes_and_env_template_hold_no_value():
    files = {f.name: f for f in ac.bundle(ObserveAgent.model_validate(NODE), HUB)}
    assert set(files) == {"config.alloy", "hull.env", "alloy.service.d/hull.conf", "hull-backup-metrics",
                          "hull-backup-metrics.service", "hull-backup-metrics.timer", "README.md"}  # fmt: skip
    assert files["hull.env"].mode == 0o600 and files["hull-backup-metrics"].mode == 0o755
    env_lines = [ln for ln in files["hull.env"].content.splitlines() if ln and not ln.startswith("#")]
    assert env_lines == ["HULL_INGEST_TOKEN=", "HULL_SCRAPE_HA_TOKEN=", "HULL_SCRAPE_CHR_COMMUNITY=",
                         "HULL_SCRAPE_GEN_PASSWORD="]  # fmt: skip
    assert f"EnvironmentFile={ac.ENV_FILE}" in files["alloy.service.d/hull.conf"].content
    assert "CAP_NET_RAW" in files["alloy.service.d/hull.conf"].content  # an icmp probe
    assert ac.TEXTFILE_DIR in files["hull-backup-metrics"].content and "@" + "TEXTFILE_DIR@" not in "".join(
        f.content for f in files.values())  # fmt: skip
    site = {f.name for f in ac.bundle(ObserveAgent.model_validate(SITE), HUB)}
    assert site == {"config.alloy", "hull.env", "README.md"}


def test_bundle_install_steps_enable_every_unit_at_boot():
    # the Alloy deb leaves its unit disabled: an install step that only restarts it loses the agent at the next reboot
    files = {f.name: f.content for f in ac.bundle(ObserveAgent.model_validate(NODE), HUB)}
    for text in (files["README.md"], files["alloy.service.d/hull.conf"]):
        assert "systemctl enable alloy && systemctl restart alloy" in text
        assert "&& systemctl restart alloy`" not in text.replace("enable alloy && systemctl restart alloy", "")
    assert "systemctl enable --now hull-backup-metrics.timer" in files["README.md"]
    assert "systemctl enable --now prometheus-pve-exporter" in files["README.md"]
    assert "127.0.0.1:9221" in files["README.md"]


def test_no_secret_in_any_output(monkeypatch):
    secret = "hullpush_Synthetic-Secret-Never-Rendered-7c1e"
    for name in ("HULL_INGEST_TOKEN", "HULL_SCRAPE_HA_TOKEN", "HULL_METRICS_TOKEN"):
        monkeypatch.setenv(name, secret)  # the renderer never reads the environment
    out = "".join(f.content for f in ac.bundle(ObserveAgent.model_validate(NODE), HUB))
    out += "".join(f.content for f in ac.bundle(ObserveAgent.model_validate(SITE), HUB))
    assert secret not in out


def _backup_script():
    spec = importlib.util.spec_from_file_location("hull_backup_metrics", ac.FILES_DIR / "hull-backup-metrics.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize(("schedule", "seconds"), [
    ("mon 04:00", 7 * 86400), ("02:00", 86400), ("sat,sun 02:30", 6 * 86400), ("mon..fri 21:00", 3 * 86400),
    ("*/6:00", 6 * 3600), ("0/12:00", 12 * 3600), ("daily", 86400), ("weekly", 7 * 86400), ("sun 01:00", 7 * 86400),
    ("mon,wed,fri 03:00", 3 * 86400), ("tue 01:00 garbage", None), ("nonsense", None),
    ("2026-*-01 00:00", None),  # unreadable: no expected interval, never a guessed week
])  # fmt: skip
def test_backup_interval_follows_the_job_schedule(schedule, seconds):
    assert _backup_script().interval(schedule) == seconds
