"""The apps that sit behind the edge trust forwarded client addresses from the edge network, never from every peer."""

from __future__ import annotations

from pathlib import Path, PurePosixPath

import pytest
import yaml
from _render_helpers import settings

from stackhull.apps.manifest import load_manifest
from stackhull.core.paths import StatePaths
from stackhull.lifecycle.alloc import desired_binds
from stackhull.render.compose import RenderContext, render_app
from stackhull.render.files import load_templates, open_subnets

BUNDLED = Path(__file__).parents[2] / "src" / "stackhull" / "apps"
STATE = StatePaths(PurePosixPath("/var/lib/stackhull"))  # type: ignore[arg-type]
CORE = ",".join(open_subnets("172.30.0.0/24", "172.30.0.1") + open_subnets("2001:db8:30::/64", "2001:db8:30::1"))
OWN = ("198.51.100.0/24", "2001:db8:89:5::/64")
OWN_CIDRS = ",".join(open_subnets("198.51.100.0/24", "198.51.100.1") + open_subnets("2001:db8:89:5::/64", "2001:db8:89:5::1"))
KEYS = {
    "sftpgo": "SFTPGO_HTTPD__BINDINGS__0__PROXY_ALLOWED",
    "immich": "IMMICH_TRUSTED_PROXIES",
    "autobrr": "AUTOBRR__TRUSTED_PROXIES",
}


def _env(app_id: str, exposure: str = "internal", **over) -> dict:
    s = settings()
    m = load_manifest(BUNDLED / app_id / "app.yml")
    ctx = RenderContext(settings=s, state=STATE, digests=dict.fromkeys(m.all_containers, "sha256:" + "a" * 64),
                        rev=1, options={}, exposure=exposure, binds=desired_binds(m, {}, exposure, s), **over)
    out = render_app(m, ctx, load_templates(app_id, BUNDLED))
    return yaml.safe_load(out.compose_yaml)["services"][app_id]["environment"]


@pytest.mark.parametrize("app_id", sorted(KEYS))
def test_an_app_on_the_core_network_trusts_the_core_subnets(app_id):
    assert _env(app_id)[KEYS[app_id]] == CORE


@pytest.mark.parametrize("app_id", sorted(KEYS))
def test_a_segmented_app_trusts_its_stack_network_first(app_id):
    assert _env(app_id, trusted_subnets=OWN)[KEYS[app_id]] == f"{OWN_CIDRS},{CORE}"


def test_sftpgo_reads_the_client_address_from_the_proxy_header_from_the_rightmost_entry():
    env = _env("sftpgo")
    assert env["SFTPGO_HTTPD__BINDINGS__0__CLIENT_IP_PROXY_HEADER"] == "X-Forwarded-For"
    assert env["SFTPGO_HTTPD__BINDINGS__0__CLIENT_IP_HEADER_DEPTH"] == "0"
    assert not any(k.startswith("SFTPGO_SFTPD__BINDINGS__0__PROXY") for k in env)  # the SFTP port is no proxy path


@pytest.mark.parametrize(("exposure", "hops"), [("domain", "1"), ("lan", "0"), ("internal", "0")])
def test_paperless_counts_the_edge_hop_only_when_the_edge_is_its_only_path(exposure, hops):
    # on lan a client reaches the host port directly: a hop count would take its own X-Forwarded-For entry
    env = _env("paperless", exposure)
    assert env["PAPERLESS_ALLAUTH_TRUSTED_PROXY_COUNT"] == hops
    assert "PAPERLESS_TRUSTED_PROXIES" not in env  # a CIDR list would never match the login log's per-hop prefix check
    assert "PAPERLESS_ALLAUTH_TRUSTED_CLIENT_IP_HEADER" not in env
