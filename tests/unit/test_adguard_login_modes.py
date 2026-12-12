"""A new AdGuard install puts the StackHull sign-in in front, and DoH and the Apple profile downloads stay reachable.

AdGuard's own sign-in limiter sees every visitor as the proxy, so failed sign-ins from anyone pause everyone's sign-in.
A new install therefore starts on ``sso+bypass``. DoH clients cannot sign in to the panel, so a plain ``sso`` router (the
sign-in on every path) would break every one of them: the manifest declares the paths that bypass it. An installed
app keeps the mode it has stored; ``app`` mode renders as before.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest
import yaml
from _render_helpers import ROOT
from _render_helpers import settings as make_settings

from stackhull.apps.manifest import load_manifest
from stackhull.apps.registry import LOGIN_DEFAULT_EXCEPTIONS, Registry
from stackhull.lifecycle import exposure_default, exposure_move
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


def test_a_new_install_starts_behind_the_sign_in_with_the_doh_paths_bypassed():
    assert ADGUARD.auth.bypass_paths == ("/dns-query", "/apple")
    assert (ADGUARD.sso_mode, ADGUARD.auth_allowed) == ("sso+bypass", ("sso+bypass", "app"))
    assert ADGUARD.auth.default == ADGUARD.install_auth_mode == "sso+bypass"
    assert ADGUARD.own_login and not ADGUARD.staged_signin  # its own login stays on behind the sign-in, no later switch
    assert ADGUARD.effective_auth_mode("sso") == "sso+bypass"  # a row stored before the paths were declared


def test_an_installed_app_stored_on_its_own_login_keeps_it():
    assert ADGUARD.effective_auth_mode("app") == "app"
    assert ADGUARD.effective_auth_mode("sso+bypass") == "sso+bypass"


def test_a_first_install_is_placed_on_the_sign_in_and_a_stored_row_decides_otherwise():
    settings = make_settings()
    _, mode, _ = exposure_default.placement(ADGUARD, settings, None, None)
    assert mode == "sso+bypass"
    stored = SimpleNamespace(exposure="domain", auth_mode="app", options={})
    assert exposure_default.placement(ADGUARD, settings, stored, None)[1] == "app"  # installed before: unchanged
    assert exposure_default.placement(ADGUARD, settings, None, {"auth_mode": "app"})[1] == "app"  # an explicit choice wins


def test_the_registry_allows_the_sign_in_default_only_as_a_named_exception():
    plain = list(Registry._login_policy_problems({"adguard": ADGUARD}, exceptions={}, lan_exceptions={}))
    assert plain == ["adguard: auth.default must be app (its own login is the default) or an exception"]
    named = list(Registry._login_policy_problems({"adguard": ADGUARD}, exceptions=LOGIN_DEFAULT_EXCEPTIONS,
                                                 lan_exceptions={}))  # fmt: skip
    assert named == []
    assert "sign-in limiter" in LOGIN_DEFAULT_EXCEPTIONS["adguard"] and "DNS client paths" in LOGIN_DEFAULT_EXCEPTIONS["adguard"]


@pytest.mark.parametrize("stored", ["app", "sso+bypass"])
def test_a_move_from_a_lan_port_to_the_domain_lands_behind_the_sign_in(stored):
    """A LAN port runs the app on its own login (``app``); the domain is where the sign-in goes first."""
    rec = SimpleNamespace(exposure="lan", auth_mode=stored, options={}, publish_legacy=False)
    move = exposure_move.plan(ADGUARD, make_settings(), rec, "domain")
    assert (move.auth_to, move.signin) == ("sso+bypass", exposure_move.SIGNIN_CS)


def test_the_sign_in_mode_renders_a_bypass_router_for_dns_query_and_the_apple_profiles():
    rs = routers("sso+bypass")
    main, bypass = rs["app-adguard"], rs["app-adguard-bypass"]
    assert main["middlewares"] == ["hull-hsts@file", "hull-sso@file"]
    assert bypass["middlewares"] == ["hull-hsts@file", "hull-strip@file"]
    assert bypass["priority"] > main["priority"]
    for path in ("/dns-query", "/dns-query/", "/dns-query/phone", "/apple/doh.mobileconfig", "/apple/dot.mobileconfig"):
        assert matches(bypass["rule"], path), path
    for path in ("/", "/login.html", "/control/status", "/dns-queryx", "/applesauce"):
        assert not matches(bypass["rule"], path), path


def test_app_mode_renders_no_bypass_router():
    rs = routers("app")
    assert set(rs) == {"app-adguard"} and rs["app-adguard"]["middlewares"] == ["hull-hsts@file", "hull-strip@file"]


def test_a_fresh_install_renders_the_sign_in_first_with_one_bypass_router_for_the_dns_client_paths():
    rs = routers(ADGUARD.install_auth_mode)
    assert set(rs) == {"app-adguard", "app-adguard-bypass"}
    assert rs["app-adguard"]["middlewares"] == ["hull-hsts@file", "hull-sso@file"]
    assert rs["app-adguard-bypass"]["priority"] == 200
    assert not matches(rs["app-adguard-bypass"]["rule"], "/control/login")


def test_an_installed_app_stored_on_its_own_login_still_renders_that_mode():
    rs = routers(ADGUARD.effective_auth_mode("app"))
    assert set(rs) == {"app-adguard"} and rs["app-adguard"]["middlewares"] == ["hull-hsts@file", "hull-strip@file"]
