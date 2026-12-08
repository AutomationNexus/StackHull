"""WP-261i: every servarr hook turns on the forms login for all addresses, never only for local ones.

``DisabledForLocalAddresses`` lets any request from a proxy-like source address in without a login, which is what the
Stackhull sign-in hands it. The configure hook of each app must therefore leave ``authenticationRequired`` at ``enabled``.
Every fake starts from the app's own default (``none``/``disabledForLocalAddresses``), so each run proves the change.
"""

from __future__ import annotations

import pytest
from _links_helpers import LinkCtx

from stackhull.lifecycle import hookctx

SERVARR = ("sonarr", "radarr", "whisparr", "lidarr", "prowlarr")


@pytest.mark.parametrize("app", SERVARR)
def test_configure_requires_the_forms_login_for_every_address(pilot, app):
    env = pilot(app)
    fake = getattr(env, app)
    assert fake.host["authenticationRequired"] == "disabledForLocalAddresses"  # the app's own default
    res = hookctx.run_phase(LinkCtx(env.rt), app, "configure", mode="install")
    assert res.ok, res.message
    assert fake.host["authenticationRequired"] == "enabled"
    assert fake.host["authenticationMethod"] == "forms" and fake.host["username"] == "admin"


@pytest.mark.parametrize("app", SERVARR)
def test_an_operator_login_already_on_is_kept_but_the_required_flag_stays_enabled(pilot, app):
    env = pilot(app)
    fake = getattr(env, app)
    fake.host.update(authenticationMethod="forms", authenticationRequired="enabled", username="operator")
    res = hookctx.run_phase(LinkCtx(env.rt), app, "configure", mode="install")
    assert res.ok, res.message
    assert fake.host["authenticationRequired"] == "enabled" and fake.host["username"] == "operator"
    assert fake.host_puts == []  # its own login stays: nothing was written
