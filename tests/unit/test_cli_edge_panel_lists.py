"""``hull edge panel-proxy`` and ``hull edge panel-host``: list, idempotent add and rm, clean errors."""

from __future__ import annotations

import json

import pytest


@pytest.fixture
def run(cli, cheap_hash):
    cli.build()
    return cli


def proxies(cli):
    return [str(a) for a in cli.rt.settings.edge.panel_proxies]


def test_panel_proxy_add_list_rm_round_trip(run, capsys):
    assert run.run("edge", "panel-proxy", "list") == 0
    assert "no panel proxy is configured" in capsys.readouterr().out
    assert run.run("edge", "panel-proxy", "add", "192.168.1.100") == 0
    assert "panel proxy 192.168.1.100 added" in capsys.readouterr().out
    assert proxies(run) == ["192.168.1.100"]
    assert run.run("edge", "panel-proxy", "add", " 192.168.1.100 ") == 0  # idempotent; spaces trimmed
    assert "already a panel proxy" in capsys.readouterr().out
    assert run.run("edge", "panel-proxy", "add", "192.168.1.20") == 0
    capsys.readouterr()
    assert run.run("edge", "panel-proxy", "list", "--json") == 0
    assert json.loads(capsys.readouterr().out) == {"panel_proxies": ["192.168.1.100", "192.168.1.20"]}
    assert run.run("edge", "panel-proxy", "rm", "192.168.1.100") == 0
    assert proxies(run) == ["192.168.1.20"]
    capsys.readouterr()
    assert run.run("edge", "panel-proxy", "rm", "192.168.1.100") == 0  # idempotent
    assert "nothing to remove" in capsys.readouterr().out
    assert proxies(run) == ["192.168.1.20"]


@pytest.mark.parametrize("bad", ["192.168.1", "300.1.1.1", "2001:db8::1", "proxy.example.com", "010.1.1.1"])
def test_panel_proxy_add_refuses_a_non_ipv4_before_calling_the_api(run, capsys, bad):
    assert run.run("edge", "panel-proxy", "add", bad) == 2
    assert "is not an IPv4 address" in capsys.readouterr().err
    assert proxies(run) == []


def test_panel_proxy_add_surfaces_the_api_validation_error(run, capsys):
    assert run.run("edge", "panel-proxy", "add", "127.0.0.1") == 2  # a valid IPv4 the settings model refuses
    err = capsys.readouterr().err
    assert "invalid edge settings" in err and "not a unicast, non-loopback address" in err
    assert proxies(run) == []


def test_panel_proxy_add_keeps_the_other_edge_settings(run):
    run.rt.store.update("edge", {"panel_hosts": ["panel.example.com"], "raw_tcp": True}, actor="operator")
    assert run.run("edge", "panel-proxy", "add", "192.168.1.100") == 0
    edge = run.rt.settings.edge
    assert edge.panel_hosts == ["panel.example.com"] and edge.raw_tcp is True


def test_panel_host_add_normalises_and_rm(run, capsys):
    assert run.run("edge", "panel-host", "add", "Panel.Example.COM.") == 0
    assert run.rt.settings.edge.panel_hosts == ["panel.example.com"]
    assert run.run("edge", "panel-host", "add", "panel.example.com") == 0
    assert "already a panel host" in capsys.readouterr().out
    assert run.run("edge", "panel-host", "add", "nodots") == 2
    assert "not a fully qualified host name" in capsys.readouterr().err
    assert run.run("edge", "panel-host", "rm", "panel.example.com") == 0
    assert run.rt.settings.edge.panel_hosts == []


def test_panel_proxy_needs_an_operation(run, capsys):
    assert run.run("edge", "panel-proxy") == 2
    assert "required: op" in capsys.readouterr().err
