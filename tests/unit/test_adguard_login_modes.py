"""AdGuard behind the StackHull sign-in keeps DoH and the Apple profile downloads reachable.

DoH clients cannot sign in to the panel, so a plain ``sso`` router (the sign-in on every path) would break every one of
them. The manifest declares the paths and the Login switch lands on ``sso+bypass``; ``app`` mode is unchanged.
"""

from __future__ import annotations

import re

import yaml
from _render_helpers import ROOT
from _render_helpers import settings as make_settings

from stackhull.apps.manifest import load_manifest
from stackhull.render.traefik import AppEdge, render_edge

MANAGER = ("172.30.0.1", 8800)
ADGUARD = load_manifest(ROOT / "src" / "stackhull" / "apps" / "adguard" / "app.yml")


def routers(mode):
    out = render_edge(make_settings(), [AppEdge(ADGUARD, "domain", mode)], MANAGER)
    return {
        name: router
        for key, text in out.files.items()
        if key != "static.yml"
        for name, router in (yaml.safe_load(text)["http"].get("routers") or {}).items()
        if name.startswith("app-adguard")
    }


def matches(rule, path):
    terms = re.findall(r"(PathPrefix|Path)\(`([^`]*)`\)", rule)
    return any(path == p if kind == "Path" else path.startswith(p) for kind, p in terms)


def test_the_sign_in_mode_is_sso_with_the_doh_paths_bypassed():
    assert ADGUARD.auth.bypass_paths == ("/dns-query", "/apple")
    assert (ADGUARD.sso_mode, ADGUARD.auth_allowed) == ("sso+bypass", ("sso+bypass", "app"))
    assert ADGUARD.auth.default == "app" and ADGUARD.install_auth_mode == "app"  # an installed app's own login: unchanged
    assert ADGUARD.effective_auth_mode("sso") == "sso+bypass"  # a row stored before the paths were declared


def test_sso_mode_renders_a_bypass_router_for_dns_query_and_the_apple_profiles():
    rs = routers("sso+bypass")
    main, bypass = rs["app-adguard"], rs["app-adguard-bypass"]
    assert main["middlewares"] == ["cs-hsts@file", "cs-sso@file"]
    assert bypass["middlewares"] == ["cs-hsts@file", "cs-strip@file"]
    assert bypass["priority"] > main["priority"]
    for path in ("/dns-query", "/dns-query/", "/dns-query/phone", "/apple/doh.mobileconfig", "/apple/dot.mobileconfig"):
        assert matches(bypass["rule"], path), path
    for path in ("/", "/login.html", "/control/status", "/dns-queryx", "/applesauce"):
        assert not matches(bypass["rule"], path), path


def test_app_mode_renders_no_bypass_router():
    rs = routers("app")
    assert set(rs) == {"app-adguard"} and rs["app-adguard"]["middlewares"] == ["cs-hsts@file", "cs-strip@file"]
