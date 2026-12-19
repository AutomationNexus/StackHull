"""The addresses the bridge listener refused, and a doctor check that names a refused panel proxy.

Notes
-----
A reverse proxy that forwards the panel to the bridge listener must be a trusted peer (``hull-traefik`` or
``edge.panel_proxies``); anyone else gets a 403 outside the bridge allowlist. Docker can rewrite a host-local
proxy's traffic to the host's own LAN address (a nat MASQUERADE on the core subnet), so the peer the panel sees
is not always the address an operator expects. The bridge middleware notes each refused non-public IPv4 peer in
memory and writes a small summary to ``runtime_state`` at most once per ``FLUSH_SECONDS`` (``hull doctor`` runs
in its own process, so it reads the stored summary). The check only reports; it never trusts an address.
"""

from __future__ import annotations

import ipaddress
import logging
import threading
import time
from typing import Any

from stackhull.core import naming, runtime_state
from stackhull.core.checks import CheckContext, CheckResult, register_check

log = logging.getLogger(__name__)

KEY = "bridge.refused_peers"
CHECK_ID = "edge.panel_proxy_refused"
FLUSH_SECONDS = 30.0  # at most one runtime_state write per window, however many requests are refused
RECENT_SECONDS = 3600.0  # the doctor reports a refusal seen in the last hour
KEEP_SECONDS = 86400.0  # a stored peer older than this is dropped on the next write
MAX_PEERS = 16  # stored and pending peers are capped: a noisy container cannot grow the record

_lock = threading.Lock()
_pending: dict[str, int] = {}
_last_flush = float("-inf")


def _usable(peer: str) -> bool:
    """Return whether ``peer`` is a non-public, unicast, non-loopback IPv4 address (the only kind worth naming).

    Non-public covers RFC 1918 and the shared 100.64.0.0/10 range a VPN mesh between two machines often uses.
    """
    try:
        addr = ipaddress.IPv4Address(peer)
    except ValueError:
        return False
    return not addr.is_global and not (addr.is_loopback or addr.is_link_local or addr.is_unspecified
                                    or addr.is_multicast or addr.is_reserved)


def note(peer: str) -> bool:
    """Count one refused request from ``peer``; return True when a ``flush`` is due."""
    if not _usable(peer):
        return False
    with _lock:
        if peer in _pending or len(_pending) < MAX_PEERS:
            _pending[peer] = _pending.get(peer, 0) + 1
        return bool(_pending) and time.monotonic() - _last_flush >= FLUSH_SECONDS


def flush(db: Any, *, now: float | None = None) -> None:
    """Merge the pending counts into the stored record (blocking: call it off the event loop)."""
    global _last_flush
    with _lock:
        if not _pending or time.monotonic() - _last_flush < FLUSH_SECONDS:
            return
        taken = dict(_pending)
        _pending.clear()
        _last_flush = time.monotonic()
    stamp = time.time() if now is None else now
    try:
        stored = runtime_state.get(db, KEY)
        record = {k: v for k, v in (stored or {}).items()
                  if isinstance(v, dict) and stamp - float(v.get("last", 0)) < KEEP_SECONDS}
        for peer, count in taken.items():
            old = record.get(peer) or {}
            record[peer] = {"count": int(old.get("count", 0)) + count, "last": stamp}
        newest = sorted(record.items(), key=lambda kv: kv[1]["last"], reverse=True)[:MAX_PEERS]
        runtime_state.put(db, KEY, dict(newest))
    except Exception as exc:  # a locked database must never break the 403; the next window retries
        log.warning("could not record a refused bridge peer: %s", type(exc).__name__)


def reset() -> None:
    """Forget the pending counts (tests)."""
    global _last_flush
    with _lock:
        _pending.clear()
        _last_flush = float("-inf")


def _container_nets(settings: Any) -> tuple[list[Any], set[str]]:
    """Return the StackHull Docker subnets (their addresses are containers) and their gateways (the host)."""
    nets, gateways = [], set()
    network = getattr(settings, "network", None)
    for item in [network, *(getattr(network, "extra_networks", None) or [])]:
        subnet = getattr(item, "v4_subnet", None)
        if subnet is not None:
            nets.append(ipaddress.ip_network(str(subnet), strict=False))
            gateway = getattr(item, "v4_gateway", None)
            gateways.add(str(gateway) if gateway is not None else str(next(nets[-1].hosts(), "")))
    return nets, gateways


def refused_proxies(settings: Any, record: dict[str, Any] | None, *, now: float | None = None) -> list[tuple[str, int]]:
    """Return ``(address, count)`` for recent refusals from an untrusted, non-container, non-public peer."""
    stamp = time.time() if now is None else now
    trusted = {str(a) for a in getattr(settings.edge, "panel_proxies", None) or ()}
    nets, gateways = _container_nets(settings)
    out = []
    for peer, row in (record or {}).items():
        if not isinstance(row, dict) or stamp - float(row.get("last", 0)) >= RECENT_SECONDS:
            continue
        if peer in trusted or not _usable(peer):
            continue
        addr = ipaddress.IPv4Address(peer)
        if peer not in gateways and any(addr in net for net in nets):
            continue  # an app container: the allowlist is for it, never suggest trusting it
        out.append((peer, int(row.get("count", 0))))
    return sorted(out, key=lambda pc: (-pc[1], pc[0]))


def check_panel_proxy_refused(ctx: CheckContext) -> CheckResult | None:
    """Warn when the panel is served through a reverse proxy and the bridge listener refused a private peer."""
    if not getattr(ctx.settings.edge, "panel_hosts", None) or ctx.db is None:
        return None  # no forwarded panel host: a refused peer is not a panel proxy
    found = refused_proxies(ctx.settings, runtime_state.get(ctx.db, KEY))
    if not found:
        return CheckResult(CHECK_ID, "ok", "the bridge listener refused no proxy address in the last hour")
    addr, count = found[0]
    others = f" (also {', '.join(a for a, _ in found[1:4])})" if len(found) > 1 else ""
    return CheckResult(
        CHECK_ID, "warn",
        f"the bridge listener refused {count} panel request(s) from {addr} in the last hour{others}; "
        "a reverse proxy forwarding a panel host from there gets 403",
        hint=(f"if {addr} is your panel's reverse proxy (or the host address Docker rewrites a local proxy's "
              f"traffic to), trust it: `{naming.cmd('edge', 'panel-proxy', 'add', addr)}`. "
              "Never add an address you do not control: its forwarded headers are believed."),
        data={"addresses": [a for a, _ in found]},
    )


register_check(CHECK_ID, check_panel_proxy_refused, order=63, phases=["doctor"])
