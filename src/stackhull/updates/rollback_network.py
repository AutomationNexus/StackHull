"""Compare the network part of a snapshot's compose file with the app's present settings.

A rollback by hand puts the whole old compose file back. The VPN, a port, a network or an address can have changed
since, so the old file could start the app outside its VPN or open a port the operator closed. ``check`` finds that
before anything is stopped. Only what the old file would open *more* is a refusal; what it lacks is a warning,
because a redeploy adds it.
"""

from __future__ import annotations

import ipaddress
from pathlib import Path
from typing import Any

import yaml

from stackhull.apps import linknet, vpn
from stackhull.lifecycle import alloc, records, stack_net

# where a refusal sends the operator when no setting helps; the docs section of that name says what to do
BY_HAND = 'see "When a rollback is not possible" in docs/updates-and-backups.md'


def _address(value: Any) -> str:
    try:
        return str(ipaddress.ip_address(str(value).strip()))
    except ValueError:
        return str(value)


def _old(compose: Path, app_id: str) -> tuple[str, set[str], set[str], set[str]]:
    """Return main's network mode, then the published ports, networks and fixed addresses of the snapshot."""
    services = yaml.safe_load(compose.read_text(encoding="utf-8"))["services"]
    ports, nets, fixed = set(), set(), set()
    for svc in services.values():
        for p in svc.get("ports") or []:
            ports.add(_port(p["host_ip"], p["published"], p["protocol"]))
        for net, att in (svc.get("networks") or {}).items():
            nets.add(net)
            fixed |= {f"{_address(att[k])} on {net}" for k in ("ipv4_address", "ipv6_address") if (att or {}).get(k)}
    return str(services[app_id].get("network_mode") or ""), ports, nets, fixed


def _port(ip: Any, port: Any, proto: str) -> str:
    ip = _address(ip)
    return f"{f'[{ip}]' if ':' in ip else ip}:{port}/{proto}"


def _present(rt: Any, m: Any, app: Any, shared: bool) -> tuple[set[str], set[str], set[str]]:
    """Return the published ports, networks and fixed addresses a redeploy would render now."""
    plan = alloc.rendered_plan(rt, m, app.options, app.exposure)
    core = rt.settings.network.name
    home, edge = stack_net.app_network(rt.db, m) or core, stack_net.edge_nets(rt.db, m)
    nets = {home, *edge, vpn.sidecar_network(m.id), *(a.network for a in plan.attachments)}
    if edge:
        nets.add(core)
    for key in m.all_containers:
        nets |= {linknet.docker_name(n) for n in linknet.container_networks(m, key, app.exposure) - {linknet.CORE}}
    for joined in stack_net.extra_nets_by_container(rt, m).values():
        nets |= set(joined)
    fixed = {f"{_address(a)} on {home}" for by_family in plan.addresses.values() for a in by_family.values()}
    fixed |= {f"{_address(ip)} on {a.network}" for a in plan.attachments for ip in (a.ipv4, a.ipv6) if ip}
    # on the shared tunnel the tunnel publishes the app's ports, never the app's own file
    return set() if shared else {_port(b.host_ip, b.host_port, b.proto) for b in plan.binds}, nets, fixed


def check(rt: Any, m: Any, compose: Path) -> tuple[list[str], str | None]:
    """Return warnings, and why the snapshot at ``compose`` must not be put back now (``None``: it may)."""
    app = records.get_app(rt.db, m.id)
    group = app.options.get("vpn")
    on = vpn.is_shared(group if isinstance(group, dict) else None)
    try:
        mode, *old = _old(compose, m.id)
    except (OSError, yaml.YAMLError, KeyError, TypeError, AttributeError, UnicodeDecodeError):
        return [], f"the snapshot of {m.id} cannot be read ({compose}); nothing was changed. To go on without it, {BY_HAND}."
    was_on = mode.startswith(("container:", "service:"))
    if on and not was_on:
        return [], (f"the VPN of {m.id} is on, but it was off when this snapshot was taken: the old version would run "
                    f"outside the VPN. To use the snapshot anyway, turn the VPN of {m.id} off (it then runs without "
                    "it), roll back, and turn the VPN on again.")  # fmt: skip
    if was_on and not on:
        return [], (f"the VPN of {m.id} is off, but it was on when this snapshot was taken. Turn the VPN of {m.id} on, "
                    "roll back, and turn it off again.")  # fmt: skip
    if mode == "host" and m.all_containers["main"].network_mode != "host":
        return [], (f"{m.id} ran on the host's own network when this snapshot was taken, and its app pack no longer "
                    f"allows it. No setting changes that: {BY_HAND}.")  # fmt: skip
    try:
        new = _present(rt, m, app, on)
    except (alloc.AllocationError, alloc.PortError) as exc:
        return [], f"the present network settings of {m.id} are not valid ({exc}); correct them first"
    names = ("port", "network", "fixed address")
    more = [f"{n} {v}" for n, a, b in zip(names, old, new, strict=True) for v in sorted(a - b)]
    if more:
        return [], (f"the network settings of {m.id} changed since this snapshot was taken; it would bring back "
                    f"{', '.join(more)}. If you changed this yourself, set it back in the settings of {m.id}, roll "
                    "back, and change it again. If you did not, StackHull moved the app to another network or a newer "
                    f"app pack no longer has it, and no setting brings it back: {BY_HAND}.")  # fmt: skip
    less = [f"{n} {v}" for n, a, b in ((names[0], old[0], new[0]), (names[2], old[2], new[2])) for v in sorted(b - a)]
    if less:
        return [f"The snapshot does not have {', '.join(less)}; redeploy {m.id} after the rollback to add it."], None
    return [], None
