"""The bundled Alloy pushing to its hub: the site section appended to ``config.alloy``, read back, byte-identical without it."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import stackhull.links.observe as obs
from stackhull.core import naming
from stackhull.core.settings import ObserveAgent
from stackhull.observe import agent_config as ac

GOLDEN = Path(__file__).parent / "golden_observe_agent"
HUB = "https://hub.example.com"
LOCAL = "http://loki:3100/loki/api/v1/push"
DAEMON = "172.30.0.1:8443"
SITE = {"id": "site-b", "name": "Site B", "kind": "site", "site": "site-b",
        "probes": [{"id": "panel", "module": "http", "target": "https://panel.example.com/"}]}  # fmt: skip
NODE = {"id": "pve-a", "name": "A", "kind": "node", "site": "home"}
BOTH = f"forward_to    = [loki.write.{naming.ALLOY_COMPONENT}.receiver, loki.write.hub.receiver]"


def _golden(name: str, text: str) -> None:
    path = GOLDEN / name
    if os.environ.get("HULL_UPDATE_GOLDENS") == "1":
        assert not os.environ.get("CI"), "HULL_UPDATE_GOLDENS is refused when CI is set"
        path.write_text(text, encoding="utf-8", newline="\n")
    assert text == path.read_text(encoding="utf-8")


def _site(**kw) -> str:
    return ac.section(ObserveAgent.model_validate(SITE), HUB, secrets="file", daemon=DAEMON, **kw)


def _hub() -> str:
    agent = ObserveAgent.model_validate({**SITE, "id": "hub", "site": "hub"})
    return ac.section(agent, ac.ingest_base(None, agent, bridge=DAEMON), secrets="file", daemon=DAEMON, logs=False,
                      bridge=True)  # fmt: skip


def test_a_spoke_pushing_to_its_hub_matches_its_golden():
    _golden("bundled-site.alloy", obs.alloy_config(LOCAL, _site()))


def test_the_hub_pushing_to_itself_over_the_bridge_matches_its_golden():
    text = obs.alloy_config(LOCAL, _hub())
    _golden("bundled-hub.alloy", text)
    assert f'url = "http://{DAEMON}/api/observe/ingest/metrics"' in text
    assert 'loki.write "hub"' not in text and BOTH not in text  # its logs are in its own Loki already


def test_without_a_push_section_the_bytes_are_todays():
    assert obs.alloy_config(LOCAL, None) == obs.alloy_config(LOCAL)
    assert obs.alloy_config(None, None) == obs.alloy_config(None)
    assert obs.ALLOY_PUSH_MARKER not in obs.alloy_config(LOCAL) and "hub" not in obs.alloy_config(LOCAL)


def test_container_logs_go_to_both_stores_only_when_the_section_pushes_logs():
    with_logs = obs.alloy_config(LOCAL, _site())
    assert with_logs.count(BOTH) == 1
    assert BOTH not in obs.alloy_config(LOCAL, _site(logs=False))
    assert BOTH not in obs.alloy_config(None, _site())  # unlinked: no container is read at all
    # the rest of the local pipeline is untouched
    assert with_logs.partition(obs.ALLOY_PUSH_MARKER)[0].replace(
        BOTH, f"forward_to    = [loki.write.{naming.ALLOY_COMPONENT}.receiver]") == obs.alloy_config(LOCAL)


def test_the_section_is_render_without_its_header_and_names_only_credential_files():
    agent = ObserveAgent.model_validate(SITE)
    assert ac.HEADER + ac.section(agent, HUB) == ac.render(agent, HUB)
    text = _site()
    assert "sys.env" not in text and 'filename  = "/etc/alloy/observe-push.cred"' in text
    assert 'filename  = "/etc/alloy/metrics-scrape.cred"' in text


@pytest.mark.parametrize("url,push", [(LOCAL, None), (None, None), (LOCAL, "x"), (None, "y")])
def test_parse_reads_back_exactly_what_was_written(url, push):
    push = _site() if push == "x" else _hub() if push == "y" else None
    assert obs.alloy_parse(obs.alloy_config(url, push)) == (url, push)
    assert obs.alloy_parse(obs.alloy_config(url, push).encode()) == (url, push)


@pytest.mark.parametrize("text", [None, b"\xff\xfe", "", "// hand written\n",
                                  obs.alloy_config(LOCAL).replace("loki:3100", "loki:3101 "),
                                  obs.alloy_config(LOCAL) + "\n// extra\n"])  # fmt: skip
def test_parse_refuses_a_file_it_did_not_write(text):
    assert obs.alloy_parse(text) is None


def test_a_section_holding_the_marker_is_refused():
    with pytest.raises(ValueError):
        obs.alloy_config(LOCAL, "x" + obs.ALLOY_PUSH_MARKER)


def test_a_plain_http_base_needs_the_bridge_flag_and_its_exact_form():
    agent = ObserveAgent.model_validate(SITE)
    with pytest.raises(ValueError):
        ac.section(agent, f"http://{DAEMON}")
    for bad in ("http://a b", f"http://{DAEMON}/x", f"http://user@{DAEMON}"):
        with pytest.raises(ValueError):
            ac.section(agent, bad, bridge=True)
    assert ac.section(agent, HUB, bridge=True) == ac.section(agent, HUB)  # https is still fine


def test_a_node_agent_always_pushes_its_journal():
    with pytest.raises(ValueError):
        ac.section(ObserveAgent.model_validate(NODE), HUB, logs=False)


def test_an_internal_alloy_keeps_egress_to_the_hub_and_the_daemon_bridge():
    """The push needs no extra network: hull-observe (link or stack network) is a NATed bridge, never ``internal``.

    An internal Alloy is on hull-observe only. It reaches a hub URL through the bridge's NAT, and this daemon at the
    core gateway through the host's routing table, as Prometheus's own daemon scrape from hull-observe does. Joining
    the StackHull network instead would put the Docker-API reader beside every app.
    """
    from stackhull.apps import linknet, stacknet
    from stackhull.apps.registry import Registry

    m = Registry.load().get("alloy")
    assert linknet.container_networks(m, "main", "internal") == {"observe"}
    assert linknet.spec("observe", "10.250.0.0/24")["internal"] is False
    assert stacknet.spec("observe", v4_subnet="10.251.0.0/24", v6_subnet=None, v6_mode="off").get("internal") is not True
    prom = Registry.load().get("prometheus")
    assert linknet.container_networks(prom, "main", "internal") == {"observe"}  # the daemon scrape's own path
