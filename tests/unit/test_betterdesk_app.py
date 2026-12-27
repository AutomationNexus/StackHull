"""BetterDesk's published ports against the ports the pinned upstream release itself publishes."""

from __future__ import annotations

from pathlib import Path

import pytest

from stackhull.api.routers import updates
from stackhull.apps.registry import Registry
from stackhull.core.settings import Settings
from stackhull.lifecycle import alloc

M = Registry.load().get("betterdesk")
DOCS = Path(__file__).parents[2] / "docs"

# the host ports the upstream compose file of the pinned release publishes, as (port, proto) per container
UPSTREAM_RELEASE = "3.6.80"
UPSTREAM_SERVER = {
    (21114, "tcp"),
    (21115, "tcp"),
    (21116, "tcp"),
    (21116, "udp"),
    (21117, "tcp"),
    (21118, "tcp"),
    (21119, "tcp"),
}
UPSTREAM_CONSOLE = {(5000, "tcp"), (21121, "tcp")}

# upstream declares these but this bundle deliberately keeps them off the host, with the reason
KEPT_OFF_THE_HOST = {
    (21114, "tcp"): "the admin API: upstream says never to expose it to the internet; the console reaches it by alias",
    (5000, "tcp"): "the web console: served through the edge, never as a host port",
}
# the bundle declares these beyond the upstream list
PUBLISHED_BEYOND_UPSTREAM = {(21122, "tcp"): "CDAP, the Support Agent / device bridge port"}


def declared(container: str) -> set[tuple[int, str]]:
    # every port row the bundle declares; a null default_host row is declared but binds nothing
    spec = M.sidecars["server"] if container == "server" else M.containers.main
    return {(p.container, p.proto) for p in spec.ports}


def test_the_comparison_below_is_for_the_release_the_bundle_pins():
    # move the pin and this file together: re-read the upstream compose file's ports first
    assert M.containers.main.tag == M.sidecars["server"].tag == UPSTREAM_RELEASE


@pytest.mark.parametrize("container", ["main", "server"])
def test_the_schedule_moves_neither_container_and_the_offer_shows_both_warnings(monkeypatch, container):
    spec = M.all_containers[container]
    assert spec.auto_update is False
    monkeypatch.setattr(updates, "manifest_for", lambda rt, app_id: M)

    def shown(current: str) -> str:
        """The warning beside the offer, as the panel and ``hull updates`` get it."""
        risk = updates.offer_risk(None, {"app_id": "betterdesk", "container": container, "current_tag": current,
                                         "available_tag": UPSTREAM_RELEASE, "available_version": UPSTREAM_RELEASE})  # fmt: skip
        assert risk["kind"] == "breaking"
        return risk["note"]

    both = shown("3.6.20")
    assert "API key" in both and "ID does not exist" in both
    later = shown("3.6.56")  # the keys are behind this install, the refused calls are not
    assert "API key" not in later and "ID does not exist" in later
    (setting,) = [s for s in M.settings if s.key == "allow_shared_nat_initiator"]
    assert f'"{setting.label}"' in later


def test_the_warnings_send_the_operator_to_a_section_that_helps():
    section = (DOCS / "apps.md").read_text(encoding="utf-8").split("## Remote desktop", 1)[1].split("\n## ", 1)[0]
    assert "docker exec hull-betterdesk-server" in section and "/bind" in section
    assert "ID does not exist" in section and "Calls from devices that share an address" in section


def test_calls_from_a_shared_address_are_the_operators_choice():
    # on, the server lets such a caller in without its checks for banned and unapproved devices: never by default
    (setting,) = [s for s in M.settings if s.key == "allow_shared_nat_initiator"]
    assert (setting.env, setting.container, setting.type, setting.default) == (
        "ALLOW_SHARED_NAT_INITIATOR", "server", "bool", False)  # fmt: skip
    # the server reads TRUE and FALSE in any case (config.go at v3.6.80)
    assert [setting.render(v) for v in (True, False)] == ["true", "false"]


def test_every_upstream_port_is_published_or_kept_off_on_purpose():
    ours = declared("server") | declared("main")
    upstream = UPSTREAM_SERVER | UPSTREAM_CONSOLE
    assert upstream - ours == set(KEPT_OFF_THE_HOST)
    assert ours - upstream == set(PUBLISHED_BEYOND_UPSTREAM)


def test_the_console_declares_the_client_api_and_the_server_the_signal_and_relay_ports():
    assert declared("main") == {(21121, "tcp")}
    assert declared("server") == (UPSTREAM_SERVER - {(21114, "tcp")}) | {(21122, "tcp")}


def test_the_client_api_is_an_optional_forward_and_the_rest_are_required():
    forwards = {(p.container, p.proto): p.forward for c in (M.containers.main, M.sidecars["server"]) for p in c.ports}
    assert forwards[(21121, "tcp")] == "optional"
    assert {k for k, v in forwards.items() if v == "required"} == (
        (UPSTREAM_SERVER - {(21114, "tcp")}) | {(21122, "tcp")}
    )


def test_the_console_publishes_no_host_port_until_an_operator_binds_one():
    # the console's API proxy is a compatibility surface, not a default: a domain install must gain no new host port
    assert ("main", 21121, "tcp") in alloc.forward_ports(M)  # a bind of it keeps the wildcard, like the edge
    assert ("main", 21121, "tcp") not in alloc.default_ports(M, "domain")
    assert all(b.container_port != 21121 for b in alloc.desired_binds(M, {}, "domain", Settings()))
    assert any(p.container == 21121 and p.default_host is None for p in M.containers.main.ports)  # still bindable


def test_the_checklist_and_the_group_note_name_the_client_api_port():
    title = {c.id: c.title for c in M.checklist}["forward-ports"]
    assert "21121" in title and len(title) <= 300
    docs = (DOCS / "apps.md").read_text(encoding="utf-8")
    assert "21121" in docs and "21114" in docs
    assert "not published by default" in docs


def test_the_console_trusts_only_the_networks_the_proxy_is_on_and_never_a_hop_count():
    assert M.containers.main.env["TRUST_PROXY"] == "{{ network.trusted_cidrs }}"


def test_the_backup_snapshots_both_containers_databases_without_a_stop():
    # one database per container plus the console's sign-in database; declaring them keeps the app running
    assert M.snapshot.sqlite == ("console/auth.db", "console/db_v2.sqlite3", "server/db_v2.sqlite3")
    assert M.snapshot.stop is False
