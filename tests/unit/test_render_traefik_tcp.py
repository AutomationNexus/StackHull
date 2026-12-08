"""WP-22b: TCP routers, services and entrypoints, the ``tcp`` edge provider, settings and the install preflight."""

from __future__ import annotations

import difflib
import ipaddress
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from _lifecycle_helpers import StubCtx
from pydantic import ValidationError

from stackhull.apps.manifest import load_manifest
from stackhull.apps.registry import Registry
from stackhull.core.settings import Settings
from stackhull.lifecycle import alloc, edge, records
from stackhull.net.ports import Listener
from stackhull.render.traefik import AppEdge, EdgeRenderError, render_edge, render_tcp, tcp_in_use

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "golden" / "fixtures" / "traefik"
EXPECTED = ROOT / "tests" / "golden" / "traefik"
NET = {
    "v4_subnet": "172.30.0.0/24", "v4_gateway": "172.30.0.1",
    "v6_subnet": "2001:db8:30::/64", "v6_gateway": "2001:db8:30::1",
}  # fmt: skip
PORTS = {"imaps": 993, "submission": 587, "sftp": 2022}


def settings(**edge_kw) -> Settings:
    edge_kw.setdefault("tcp_entrypoints", PORTS)
    return Settings.model_validate({"network": NET, "edge": {"domain": "example.com", **edge_kw}})


def apps(*ids: str, exposure="domain") -> list[AppEdge]:
    return [AppEdge(load_manifest(FIXTURES / i / "app.yml"), exposure, "sso") for i in ids]


def doc(data: bytes | None) -> dict:
    return yaml.safe_load(data)


def test_goldens():
    both = apps("apptcp", "apptcponly")
    actual = {
        "tcp-static.yml": render_edge(settings(), both, ("172.30.0.1", 8800)).files["static.yml"],
        "tcp-dynamic.yml": render_tcp(settings(), both),
    }
    if os.environ.get("CS_UPDATE_GOLDENS") == "1":
        assert not os.environ.get("CI"), "CS_UPDATE_GOLDENS is refused when CI is set"
        for name, data in actual.items():
            (EXPECTED / name).write_bytes(data)
        return
    for name, data in actual.items():
        want = (EXPECTED / name).read_bytes()
        if want != data:
            diff = difflib.unified_diff(want.decode().splitlines(), data.decode().splitlines(), name, "actual", lineterm="")
            pytest.fail("\n".join(diff))


def test_a_passthrough_proxy_v2_route_uses_a_servers_transport():
    out = doc(render_tcp(settings(), apps("apptcp")))["tcp"]
    router, service = out["routers"]["apptcp-tcp-imaps"], out["services"]["apptcp-tcp-imaps"]["loadBalancer"]
    assert router["tls"] == {"passthrough": True} and router["rule"] == "HostSNI(`mail.example.com`)"
    assert service["serversTransport"] == "apptcp-tcp-imaps@file" and service["servers"] == [{"address": "apptcp:993"}]
    assert out["serversTransports"]["apptcp-tcp-imaps"] == {"proxyProtocol": {"version": 2}}


def test_terminate_has_an_empty_tls_block_and_no_transport():
    out = doc(render_tcp(settings(), apps("apptcp")))["tcp"]
    assert out["routers"]["apptcp-tcp-submission"]["tls"] == {}
    assert "serversTransport" not in out["services"]["apptcp-tcp-submission"]["loadBalancer"]
    assert list(out["serversTransports"]) == ["apptcp-tcp-imaps"]


def test_tls_none_is_a_catch_all_with_no_tls_block():
    router = doc(render_tcp(settings(), apps("apptcponly")))["tcp"]["routers"]["apptcponly-tcp-sftp"]
    assert router["rule"] == "HostSNI(`*`)" and "tls" not in router


def test_only_entrypoints_in_use_are_opened_and_http_entrypoints_stay():
    entry = doc(render_edge(settings(), apps("apptcponly"), ("172.30.0.1", 8800)).files["static.yml"])["entryPoints"]
    assert entry["sftp"] == {"address": ":2022"} and "imaps" not in entry
    assert {"web", "websecure", "ping"} <= set(entry)
    assert tcp_in_use(settings(), apps("apptcp")) == {"imaps": 993, "submission": 587}


def test_a_tcp_only_app_has_no_http_file_and_no_tcp_means_no_file():
    files = render_edge(settings(), apps("apptcponly"), ("172.30.0.1", 8800)).files
    assert "dynamic/apptcponly.yml" not in files and "dynamic/_tcp.yml" not in files
    assert render_tcp(settings(), apps("appsso")) is None
    assert render_tcp(settings(), apps("apptcp", exposure="lan")) is None


def test_the_static_config_without_tcp_is_unchanged():
    out = doc(render_edge(settings(), apps("appsso"), ("172.30.0.1", 8800)).files["static.yml"])
    assert sorted(out["entryPoints"]) == ["ping", "web", "websecure"]


@pytest.mark.parametrize(
    ("route", "message"),
    [
        ('{ entrypoint: nope, port: 1, tls: none, host_sni: "*" }', "unknown entrypoint"),
        ('{ entrypoint: websecure, port: 1, tls: none, host_sni: "*" }', "HostSNI"),
        ("{ entrypoint: sftp, port: 1, tls: none, host_sni: mail }", "tls none"),
        ('{ entrypoint: sftp, port: 1, tls: terminate, host_sni: "Bad Host" }', "host_sni"),
    ],
)
def test_a_misrouting_route_is_refused(tmp_path, route, message):
    text = (FIXTURES / "apptcponly" / "app.yml").read_text(encoding="utf-8").splitlines()
    path = tmp_path / "app.yml"
    path.write_text("\n".join([*text[:-1], f"    - {route}"]) + "\n", encoding="utf-8")
    with pytest.raises(EdgeRenderError, match=message):
        render_tcp(settings(), [AppEdge(load_manifest(path), "domain", "sso")])


def test_two_apps_on_one_entrypoint_and_sni_are_refused(tmp_path):
    text = (FIXTURES / "apptcponly" / "app.yml").read_text(encoding="utf-8").replace("apptcponly", "apptcptwo")
    path = tmp_path / "app.yml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(EdgeRenderError, match="already claimed"):
        render_tcp(settings(), [*apps("apptcponly"), AppEdge(load_manifest(path), "domain", "sso")])


def test_a_catch_all_shares_no_entrypoint_with_an_sni_route(tmp_path):
    text = (FIXTURES / "apptcponly" / "app.yml").read_text(encoding="utf-8").replace("apptcponly", "apptcptwo")
    text = text.replace('{ entrypoint: sftp, port: 2022, tls: none, host_sni: "*" }',
                        "{ entrypoint: sftp, port: 22, tls: passthrough, host_sni: files }")  # fmt: skip
    path = tmp_path / "app.yml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(EdgeRenderError, match=r"apptcponly: routes.tcp sftp: HostSNI\(\*\) must be alone.*apptcptwo"):
        render_tcp(settings(), [*apps("apptcponly"), AppEdge(load_manifest(path), "domain", "sso")])


@pytest.mark.parametrize(
    "entry",
    [{"ping": 9000}, {"web": 9000}, {"Bad_Name": 9000}, {"x": 80}, {"x": 443}, {"x": 8082}, {"a": 9000, "b": 9000}],
)
def test_tcp_entrypoints_validation_refuses(entry):
    with pytest.raises(ValidationError):
        settings(tcp_entrypoints=entry)


def test_tcp_entrypoints_validation_accepts_distinct_ports():
    assert settings(tcp_entrypoints={"imaps": 993, "sftp-2": 2022}).edge.tcp_entrypoints == {"imaps": 993, "sftp-2": 2022}


# -- the ``tcp`` edge provider and the install preflight


@pytest.fixture
def env(life, tmp_path):
    root = tmp_path / "apps"
    root.mkdir()
    for i in ("apptcp", "apptcponly"):
        (root / i).mkdir()
        (root / i / "app.yml").write_bytes((FIXTURES / i / "app.yml").read_bytes())
    rt = life.build()
    rt.registry = Registry.load(root)
    rt.bootstrap = SimpleNamespace(port=8800)
    rt.settings = settings()
    return rt


def add(rt, app_id):
    records.upsert_app(rt.db, app_id, options={}, exposure="domain", auth_mode="sso")
    records.mark_installed(rt.db, app_id, 1)


def test_the_tcp_provider_is_registered_and_apply_edge_keeps_its_file(env, monkeypatch):
    assert edge._PROVIDERS["tcp"] is edge.tcp_provider
    for name in ("install_app", "start_app", "redeploy_app", "restart_app"):
        monkeypatch.setattr(edge, name, lambda ctx, app_id: None)
    add(env, "apptcp")
    edge.apply_edge(StubCtx(env))
    tcp = env.paths.root / "traefik" / "dynamic" / "_tcp.yml"
    assert "apptcp-tcp-imaps" in doc(tcp.read_bytes())["tcp"]["routers"]
    edge.apply_edge(StubCtx(env))  # a second run must not delete the provider's file as unclaimed
    assert tcp.exists()


def test_the_first_tcp_app_changes_the_static_config_and_restarts_traefik(env, monkeypatch):
    acts = []
    for name in ("install_app", "start_app", "redeploy_app", "restart_app"):
        monkeypatch.setattr(edge, name, lambda ctx, app_id, _n=name: acts.append((_n, app_id)))
    env.docker.add_container("cs-traefik", networks=[env.settings.network.name])
    edge.apply_edge(StubCtx(env))  # first write: no routed app yet
    acts.clear()
    add(env, "apptcp")
    result = edge.apply_edge(StubCtx(env))
    assert "static.yml" in result.written and result.restarted is True and ("restart_app", "traefik") in acts


def test_traefik_binds_the_in_use_entrypoint_ports_only(env):
    traefik = load_manifest(ROOT / "src" / "stackhull" / "apps" / "traefik" / "app.yml")
    tcp = tcp_in_use(env.settings, apps("apptcp"))
    ports = {b.host_port for b in alloc.desired_binds(traefik, {}, "lan", env.settings, tcp)}
    assert {993, 587} <= ports and 2022 not in ports
    assert 993 not in {b.host_port for b in alloc.desired_binds(traefik, {}, "lan", env.settings)}


def _listening(monkeypatch, port):
    found = Listener("tcp", port, ipaddress.ip_address("0.0.0.0"), process="other")
    monkeypatch.setattr(alloc.HostListenerProbe, "listeners", lambda self: [found])


def test_a_taken_entrypoint_port_fails_the_using_apps_preflight(env, monkeypatch):
    _listening(monkeypatch, 993)
    with pytest.raises(alloc.AllocationError, match="993"):
        alloc.allocate_app(env, env.registry.get("apptcp"), {}, "domain")


def test_a_free_entrypoint_port_passes_and_a_non_domain_app_is_not_checked(env, monkeypatch):
    _listening(monkeypatch, 993)
    alloc.allocate_app(env, env.registry.get("apptcponly"), {}, "domain")  # sftp 2022 is free
    alloc.allocate_app(env, env.registry.get("apptcp"), {}, "lan")  # not routed through Traefik


def _proxy_paths(node, path=()):
    """Every key path in a rendered document that ends in ``proxyProtocol``."""
    items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
    for key, value in items:
        if key == "proxyProtocol":
            yield (*path, key)
        yield from _proxy_paths(value, (*path, key))


def test_proxy_protocol_is_never_on_an_entrypoint_and_only_on_stalwart_transports():
    # regression guard (WP-42): PROXY v2 on a server-first TCP entrypoint (smtp) makes Traefik wait for a
    # header no client sends, so it may only ever be a backend serversTransport
    declared = {p.parent.name for p in (ROOT / "src" / "stackhull" / "apps").glob("*/app.yml")
                if any(r.proxy_protocol for r in (load_manifest(p).routes.tcp or ()))}  # fmt: skip
    assert declared == {"stalwart"}
    goldens = sorted((ROOT / "tests" / "golden").glob("traefik/*.yml")) + sorted((ROOT / "tests" / "golden").glob("stalwart/*.yml"))
    rendered = [render_edge(settings(), apps("apptcp", "apptcponly"), ("172.30.0.1", 8800)).files["static.yml"],
                render_tcp(settings(), apps("apptcp", "apptcponly"))] + [p.read_bytes() for p in goldens]  # fmt: skip
    paths = [p for data in rendered for p in _proxy_paths(doc(data) or {})]
    assert paths and not [p for p in paths if "entryPoints" in p]
    assert all(p[:2] == ("tcp", "serversTransports") and len(p) == 4 for p in paths), paths
