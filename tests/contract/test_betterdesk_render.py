"""What StackHull writes into the environment of BetterDesk's two containers."""

from __future__ import annotations

from pathlib import PurePosixPath

import pytest
import yaml

from stackhull.apps.registry import Registry
from stackhull.core.paths import StatePaths
from stackhull.core.settings import Settings
from stackhull.render.compose import RenderContext, render_app

M = Registry.load().get("betterdesk")
DIGEST = "sha256:" + "a" * 64


def environments(**chosen) -> dict[str, dict[str, str]]:
    ctx = RenderContext(
        settings=Settings.model_validate({"edge": {"domain": "example.com"}}),
        state=StatePaths(PurePosixPath("/var/lib/stackhull")),  # type: ignore[arg-type]
        digests=dict.fromkeys(M.all_containers, DIGEST), rev=1, options={"settings": chosen},
    )  # fmt: skip
    services = yaml.safe_load(render_app(M, ctx, {}).compose_yaml)["services"]
    return {name: service["environment"] for name, service in services.items()}


def test_the_console_is_not_told_that_it_is_a_split_install():
    """Do not add ``BETTERDESK_DOCKER_LAYOUT``, although the console then could save its "Connection strategy" page.

    With ``split`` that page saves through the server, which keeps mode, fallback time, same-address relay and the
    switch for shared addresses in its database and reads them from there at every start. From then on StackHull's
    settings always_use_relay, p2p_first and allow_shared_nat_initiator do nothing, and nobody sees why. Without it
    the console refuses to save, so StackHull stays the only place and its settings count.
    """
    found = environments()
    assert len(found) == 2
    assert [name for name, env in found.items() if "BETTERDESK_DOCKER_LAYOUT" in env] == []


@pytest.mark.parametrize(("chosen", "value"), [({}, "false"), ({"allow_shared_nat_initiator": True}, "true")])
def test_the_switch_for_shared_addresses_reaches_the_server_only(chosen, value):
    found = [env["ALLOW_SHARED_NAT_INITIATOR"] for env in environments(**chosen).values() if "ALLOW_SHARED_NAT_INITIATOR" in env]
    assert found == [value]
