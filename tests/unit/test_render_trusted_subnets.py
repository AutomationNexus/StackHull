"""``network.trusted_subnets`` / ``network.trusted_cidrs``: the networks an app trusts forwarded addresses from."""

import ipaddress

import pytest
import yaml
from _render_helpers import ctx, manifest, manifest_text, settings, templates

from stackhull.apps.manifest import parse_manifest
from stackhull.render.compose import render_app
from stackhull.render.files import RenderError, app_trusted_cidrs, open_network, open_subnets, template_context

WIRED = 'PUBLIC_URL: "{{ app.url }}"'


def _render(expr: str = "{{ network.trusted_cidrs }}", **over):
    m = parse_manifest(manifest_text().replace(WIRED, f'{WIRED}\n      TRUSTED: "{expr}"'))
    out = render_app(m, ctx(**over), templates())
    return yaml.safe_load(out.compose_yaml)["services"]["goldenfix"]["environment"]["TRUSTED"]


def _opened(*subnets: tuple[str, str]) -> list[str]:
    return [p for subnet, gateway in subnets for p in open_subnets(subnet, gateway)]


# the core network of the shared render fixture (``_render_helpers.SETTINGS``), which the goldens use too
CORE = _opened(("172.30.0.0/24", "172.30.0.1"), ("2001:db8:30::/64", "2001:db8:30::1"))


def test_core_networks_are_the_default():
    assert _render() == ",".join(CORE)


def test_own_stack_networks_come_first_and_duplicates_drop():
    own = ("198.51.100.0/24", "2001:db8:89:1::/64", "172.30.0.0/24")
    want = _opened(("198.51.100.0/24", "198.51.100.1"), ("2001:db8:89:1::/64", "2001:db8:89:1::1")) + CORE
    assert _render(trusted_subnets=own) == ",".join(want)


def test_a_networks_gateway_is_never_trusted():
    for cidr in _render().split(","):
        net = ipaddress.ip_network(cidr)
        assert net[0] != ipaddress.ip_address("172.30.0.1")
    trusted = app_trusted_cidrs(settings(), ("198.51.100.0/24",))
    assert not any(ipaddress.ip_address("198.51.100.1") in ipaddress.ip_network(c, strict=False) for c in trusted)
    assert any(ipaddress.ip_address("198.51.100.2") in ipaddress.ip_network(c) for c in trusted)


def test_a_core_network_without_a_recorded_gateway_still_leaves_its_gateway_out():
    # `hull setup` records the subnets only; the network is created on each subnet's first address all the same
    s = settings(network={"v4_subnet": "172.30.0.0/24", "v6_subnet": "2001:db8:30::/64"})
    assert s.network.v4_gateway is None and s.network.v6_gateway is None
    assert app_trusted_cidrs(s) == tuple(CORE)
    assert open_network("172.30.0.0/24") == open_subnets("172.30.0.0/24", "172.30.0.1")
    assert open_network("172.30.0.0/24", "172.30.0.1") == open_subnets("172.30.0.0/24", "172.30.0.1")


def test_an_unknown_gateway_keeps_the_subnet_whole():
    assert open_subnets("198.51.100.0/24", None) == ["198.51.100.0/24"]
    assert open_subnets("198.51.100.0/24", "192.0.2.1") == ["198.51.100.0/24"]


def test_the_list_form_matches_the_joined_form():
    assert _render("{{ network.trusted_subnets | join(';') }}") == ";".join(CORE)


def test_without_a_known_network_only_loopback_is_trusted():
    s = settings(network={"v4_subnet": None, "v6_subnet": None})
    assert app_trusted_cidrs(s) == ("127.0.0.1/32", "::1/128")
    c = template_context(manifest(), s, {})
    assert c["network"]["trusted_cidrs"] == "127.0.0.1/32,::1/128"
    assert c["network"]["trusted_subnets"] == ["127.0.0.1/32", "::1/128"]


def test_a_misspelt_variable_still_fails_the_render():
    with pytest.raises(RenderError):
        _render("{{ network.trusted_cidr }}")
