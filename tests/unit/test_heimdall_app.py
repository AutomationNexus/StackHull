"""Heimdall believes forwarded headers only from the proxies it is told about (``TRUSTED_PROXIES``)."""

from __future__ import annotations

import pytest
import yaml
from _render_helpers import ctx, heimdall, settings

from stackhull.render.compose import render_app
from stackhull.render.files import app_trusted_cidrs

OWN = ("198.51.100.0/24",)  # the app's own stack network


@pytest.mark.parametrize("exposure", ["internal", "domain"])
@pytest.mark.parametrize("options", [{}, {"vpn": {"enabled": True, "mode": "shared"}}], ids=["direct", "vpn"])
def test_the_app_trusts_exactly_the_networks_the_proxy_is_on(exposure, options):
    out = render_app(heimdall(), ctx(exposure=exposure, options=options, trusted_subnets=OWN), {})
    env = yaml.safe_load(out.compose_yaml)["services"]["heimdall"]["environment"]
    assert env["TRUSTED_PROXIES"] == ",".join(app_trusted_cidrs(settings(), OWN))
