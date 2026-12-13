"""A p2p port can follow an int setting: the container, advertised and host ports move together.

Only a ``p2p`` port may name a setting. Off the shared VPN the resolved value seeds the host bind; on it the
port is never host-published, but the resolved number is what sibling apps' clash detection sees.
"""

from __future__ import annotations

import textwrap

import pytest
import yaml
from _render_helpers import SETTINGS

from stackhull.apps import vpn
from stackhull.apps.manifest import (
    ManifestError,
    PortSpec,
    VpnSharedSpec,
    parse_manifest,
    resolved_port,
)
from stackhull.apps.registry import Registry
from stackhull.core.settings import Settings
from stackhull.lifecycle import alloc
from stackhull.lifecycle.alloc import desired_binds, p2p_ports
from stackhull.render.compose import RenderContext, render_app
from test_render_vpn import DIGEST, STATE

QBT = Registry.load().get("qbittorrent")
S = Settings.model_validate(SETTINGS)
INNER = ("10.98.7.0/24", "fd00:1:2:3::/80")  # a stored sidecar-network subnet, documentation-style

BASE = """
id: demo
name: Demo
manifest_version: 1
group: manage
containers:
  main:
    image: lscr.io/linuxserver/demo
    runs_as: lsio
    web_port: 80
    mounts:
      - { kind: config, subpath: config, target: /config }
    ports:
      - { setting: torrent_port, proto: tcp, p2p: true }
      - { setting: torrent_port, proto: udp, p2p: true }
settings:
  - { key: torrent_port, env: TORRENTING_PORT, type: int, default: 42069, min: 1024, max: 65535, label: Port }
capabilities: [vpn]
exposure: { default: lan, allowed: [lan] }
health: { http: { container: main, port: 80, path: / }, timeout: 30 }
"""


def make(**over):
    """Return the base manifest dict with ``over`` applied to main's first port / settings."""
    data = yaml.safe_load(textwrap.dedent(BASE))
    data["containers"]["main"]["ports"] = over.pop("ports", data["containers"]["main"]["ports"])
    data["settings"] = over.pop("settings", data["settings"])
    data.update(over)
    return data


def bad(data, needle):
    with pytest.raises(ManifestError) as exc:
        parse_manifest(yaml.safe_dump(data), "demo/app.yml")
    assert needle in str(exc.value)
    return exc.value


def ok(data):
    return parse_manifest(yaml.safe_dump(data))


# -- schema ----------------------------------------------------------------------------------------


def test_the_base_manifest_is_valid():
    m = ok(make())
    assert [(p.setting, p.container, p.proto) for p in m.containers.main.ports] == [
        ("torrent_port", None, "tcp"), ("torrent_port", None, "udp")]


def test_a_port_needs_exactly_one_of_container_or_setting():
    bad(make(ports=[{"container": 42069, "setting": "torrent_port", "proto": "tcp", "p2p": True}]),
        "exactly one of container / setting")
    bad(make(ports=[{"proto": "tcp", "p2p": True}]), "exactly one of container / setting")


def test_a_setting_linked_port_must_be_p2p_and_takes_no_default_host_or_forward():
    bad(make(ports=[{"setting": "torrent_port", "proto": "tcp"}]), "must be p2p")
    bad(make(ports=[{"setting": "torrent_port", "proto": "tcp", "p2p": True, "default_host": 42069}]),
        "drop default_host")
    bad(make(ports=[{"setting": "torrent_port", "proto": "tcp", "p2p": True, "forward": "optional"}]),
        "drop forward / probe")


def test_the_named_setting_must_exist_on_the_same_container_and_be_an_int():
    bad(make(settings=[]), "not a declared setting")
    other = [{"key": "torrent_port", "env": "TORRENTING_PORT", "type": "string", "default": "42069",
              "label": "Port"}]
    bad(make(settings=other), "must be an int setting")
    sidecar = [{"key": "torrent_port", "env": "TORRENTING_PORT", "type": "int", "default": 42069,
                "min": 1024, "max": 65535, "label": "Port", "container": "worker"}]
    bad(make(settings=sidecar), "lives on container")


def test_the_setting_range_must_stay_inside_1024_to_65535_and_have_an_int_default():
    low = [{"key": "torrent_port", "env": "TORRENTING_PORT", "type": "int", "default": 42069,
            "min": 80, "max": 65535, "label": "Port"}]
    bad(make(settings=low), "needs min: 1024")
    high = [{"key": "torrent_port", "env": "TORRENTING_PORT", "type": "int", "default": 42069,
             "min": 1024, "max": 70000, "label": "Port"}]
    bad(make(settings=high), "needs max: 65535")
    out_of_range = [{"key": "torrent_port", "env": "TORRENTING_PORT", "type": "int", "default": 80,
                     "min": 1024, "max": 65535, "label": "Port"}]
    bad(make(settings=out_of_range), "at least 1024")
    no_default = [{"key": "torrent_port", "env": "TORRENTING_PORT", "type": "int",
                   "min": 1024, "max": 65535, "label": "Port"}]
    bad(make(settings=no_default), "needs an int default")


def test_a_setting_cannot_resolve_onto_a_fixed_port_on_the_same_container():
    ports = [{"setting": "torrent_port", "proto": "tcp", "p2p": True},
             {"container": 9000, "proto": "tcp"}]
    bad(make(ports=ports), "can resolve onto the fixed 9000/tcp port")
    narrow = [{"key": "torrent_port", "env": "TORRENTING_PORT", "type": "int", "default": 42069,
               "min": 42069, "max": 42070, "label": "Port"}]
    ok(make(ports=ports, settings=narrow))  # a range that cannot reach the fixed port is fine


def test_a_port_setting_may_not_default_to_the_web_port():
    data = make()
    data["containers"]["main"]["web_port"] = 42069
    bad(data, "defaults to the web port 42069")


def test_one_setting_drives_one_port_per_proto():
    bad(make(ports=[{"setting": "torrent_port", "proto": "tcp", "p2p": True},
                    {"setting": "torrent_port", "proto": "tcp", "p2p": True}]), "duplicate")
    assert len(ok(make()).containers.main.ports) == 2  # tcp and udp together are the supported shape


# -- resolution ------------------------------------------------------------------------------------


def _setting_port():
    return next(p for p in QBT.containers.main.ports if p.setting is not None)


def test_a_setting_linked_port_resolves_the_stored_value_else_the_default():
    p = _setting_port()
    assert resolved_port(QBT, "main", p, None) == 42069
    assert resolved_port(QBT, "main", p, {"settings": {"torrent_port": 50000}}) == 50000


def test_a_stale_or_invalid_stored_value_falls_back_to_the_default():
    p = _setting_port()
    assert resolved_port(QBT, "main", p, {"settings": {"torrent_port": 80}}) == 42069  # below min
    assert resolved_port(QBT, "main", p, {"settings": {"torrent_port": "nope"}}) == 42069
    assert resolved_port(QBT, "main", p, {"settings": {"torrent_port": True}}) == 42069


def test_a_plain_container_port_resolves_to_itself():
    p = PortSpec(container=6881, proto="tcp", default_host=6881)
    assert resolved_port(QBT, "main", p, {"settings": {"torrent_port": 50000}}) == 6881


def test_a_port_setting_cannot_take_the_containers_web_port():
    from stackhull.lifecycle import app_env

    errs: dict[str, list[str]] = {}
    app_env.check_settings(QBT, {"torrent_port": 8080}, lambda p, msg: errs.setdefault(p, []).append(msg))
    assert "8080 is the web port" in " ".join(errs["settings.torrent_port"])
    errs.clear()
    app_env.check_settings(QBT, {"torrent_port": 50000}, lambda p, msg: errs.setdefault(p, []).append(msg))
    assert not errs


# -- binds -----------------------------------------------------------------------------------------


def test_off_the_shared_vpn_a_changed_port_moves_the_host_bind():
    binds = desired_binds(QBT, {"settings": {"torrent_port": 50000}}, "lan", S)
    got = {(b.container, b.container_port, b.proto, b.host_port) for b in binds}
    assert ("main", 50000, "tcp", 50000) in got and ("main", 50000, "udp", 50000) in got
    assert not {b for b in got if b[1] == 42069}


def test_on_the_shared_vpn_the_port_is_never_host_published():
    opts = {"settings": {"torrent_port": 50000}, "vpn": {"enabled": True}}
    binds = desired_binds(QBT, opts, "lan", S)
    assert not {b for b in binds if b.container_port in (50000, 42069)}
    assert p2p_ports(QBT, opts) == {("main", 50000, "tcp"), ("main", 50000, "udp")}


def test_a_changed_setting_that_collides_is_refused_at_allocation(life, tmp_path):
    root = tmp_path / "apps" / "peer"
    root.mkdir(parents=True)
    (root / "app.yml").write_text(textwrap.dedent(BASE).replace("id: demo", "id: peer").replace(
        "name: Demo", "name: Peer"), encoding="utf-8")  # fmt: skip
    rt = life.build()
    m = rt.registry.get("peer")
    with rt.db.transaction() as conn:
        for fam, ip in (("v4", "0.0.0.0"), ("v6", "::")):
            conn.execute(
                "INSERT INTO ports(app_id, container, container_port, proto, family, host_ip, host_port, created_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                ("other", "main", 1234, "tcp", fam, ip, 50000, "2026-01-01T00:00:00Z"))  # fmt: skip
    with pytest.raises(alloc.AllocationError, match="50000"):
        alloc.allocate_app(rt, m, {"settings": {"torrent_port": 50000}}, "lan")


def _seed_stored_port(life, tmp_path, port):
    from stackhull.lifecycle import records

    (tmp_path / "apps").mkdir(exist_ok=True)  # an empty registry root: the bundled apps are looked up by id
    rt = life.build()
    records.upsert_app(rt.db, "qbittorrent", options={"settings": {"torrent_port": port}},
                       exposure="lan", auth_mode="app")  # fmt: skip
    with rt.db.transaction() as conn:
        for fam, ip in (("v4", "0.0.0.0"), ("v6", "::")):
            conn.execute(
                "INSERT INTO ports(app_id, container, container_port, proto, family, host_ip, host_port, created_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                ("other", "main", 1234, "tcp", fam, ip, port, "2026-01-01T00:00:00Z"))  # fmt: skip
    return rt


def test_the_bind_preview_resolves_the_stored_port_setting(life, tmp_path):
    rt = _seed_stored_port(life, tmp_path, 50000)
    text = "\n".join(alloc.preview_lines(rt, QBT, {}))
    assert "main 50000/tcp -> 0.0.0.0:50000 (v4)" in text
    assert "42069" not in text


def test_network_validation_sees_the_stored_port_setting(life, tmp_path):
    rt = _seed_stored_port(life, tmp_path, 50000)
    assert "50000" in str(alloc.validate_network_options(rt, QBT, {}))


def test_a_combined_put_judges_binds_on_the_merged_settings(life, tmp_path):
    from stackhull.lifecycle import options as options_module

    rt = _seed_stored_port(life, tmp_path, 50000)
    # a settings patch that does not name the port key still leaves the stored 50000 in force
    errs = options_module.validate(rt, QBT, {"network": {}, "settings": {}})
    assert "50000" in str(errs)


# -- rendering -------------------------------------------------------------------------------------


def rendered(options, exposure="lan"):
    binds = desired_binds(QBT, options, exposure, S)
    ctx = RenderContext(settings=S, state=STATE, digests=dict.fromkeys(QBT.all_containers, DIGEST), rev=1,
                        options=options, exposure=exposure, binds=binds, vpn_subnets=INNER)  # fmt: skip
    return render_app(QBT, ctx, {})


def compose_ports(result):
    doc = yaml.safe_load(result.compose_yaml)
    return {(p["target"], p["published"], p["protocol"]) for p in doc["services"]["qbittorrent"].get("ports", [])}


def test_the_default_render_is_unchanged():
    r = rendered({})
    assert compose_ports(r) == {(8080, "8080", "tcp"), (42069, "42069", "tcp"), (42069, "42069", "udp")}
    assert yaml.safe_load(r.compose_yaml)["services"]["qbittorrent"]["environment"]["TORRENTING_PORT"] == "42069"
    assert dict(r.file_context["ports"]) == {"8080/tcp": 8080, "42069/tcp": 42069, "42069/udp": 42069}


def test_a_stored_setting_moves_the_ports_map_the_env_and_the_template_map():
    r = rendered({"settings": {"torrent_port": 50000}})
    assert compose_ports(r) == {(8080, "8080", "tcp"), (50000, "50000", "tcp"), (50000, "50000", "udp")}
    assert yaml.safe_load(r.compose_yaml)["services"]["qbittorrent"]["environment"]["TORRENTING_PORT"] == "50000"
    assert r.file_context["ports"]["50000/tcp"] == 50000 and "42069/tcp" not in r.file_context["ports"]


def test_a_setting_linked_port_is_not_moved_by_the_shared_vpn_alternate_ports():
    m = QBT.model_copy(update={"vpn_shared": VpnSharedSpec(ports={8080: 8090}, env={"WEBUI_PORT": "8090"})})
    opts = {"settings": {"torrent_port": 50000}, "vpn": {"enabled": True}}
    e = vpn.effective(m, opts)
    assert e.http_port == 8090  # the web port still moves
    assert {p.container for p in e.containers.main.ports if p.setting is not None} == {50000}  # the p2p port does not
