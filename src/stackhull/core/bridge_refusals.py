"""The addresses the bridge listener refused, and a doctor check that names a refused panel proxy.

Notes
-----
A reverse proxy that forwards the panel to the bridge listener must be a trusted peer (``hull-traefik`` or
``edge.panel_proxies``); anyone else gets a 403 outside the bridge allowlist. Docker can rewrite a host-local
proxy's traffic to the host's own LAN address (a nat MASQUERADE on the core subnet), so the peer the panel sees
is not always the address an operator expects. The bridge middleware notes a refused non-public IPv4 peer that
asked for a panel host name, in memory, and a background thread writes a small summary to ``runtime_state`` at
most once per ``FLUSH_SECONDS`` (``hull doctor`` runs in its own process, so it reads the stored summary). The
check only reports; it never trusts an address, and never names one inside any Docker network on the host.
"""

from __future__ import annotations

import ipaddress
import logging
import threading
import time
from types import SimpleNamespace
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
_flushing = False
_thread: threading.Thread | None = None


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
    """Count one refused request from ``peer``; return True (once per window) when a flush should be scheduled."""
    global _flushing
    if not _usable(peer):
        return False
    with _lock:
        if peer in _pending or len(_pending) < MAX_PEERS:
            _pending[peer] = _pending.get(peer, 0) + 1
        if _flushing or not _pending or time.monotonic() - _last_flush < FLUSH_SECONDS:
            return False
        _flushing = True
        return True


def schedule(db: Any) -> None:
    """Write the pending counts on a daemon thread: the refused request never waits for the database."""
    global _thread
    _thread = threading.Thread(target=flush, args=(db,), name="bridge-refusals", daemon=True)
    _thread.start()


def join(timeout: float = 5.0) -> bool:
    """Wait for a scheduled write; return False when it is still running after ``timeout`` seconds."""
    if _thread is None:
        return True
    _thread.join(timeout)
    return not _thread.is_alive()


def _stored(db: Any) -> dict[str, dict[str, float]]:
    """Return the stored record with every malformed row dropped (a corrupt record reads as empty)."""
    try:
        raw = runtime_state.get(db, KEY)
    except ValueError:  # undecodable JSON: start again
        return {}
    out: dict[str, dict[str, float]] = {}
    for peer, row in (raw if isinstance(raw, dict) else {}).items():
        try:
            out[str(peer)] = {"count": int(row["count"]), "last": float(row["last"])}
        except (TypeError, KeyError, ValueError):
            continue
    return out


def flush(db: Any, *, now: float | None = None) -> bool:
    """Merge the pending counts into the stored record; on a failed write they stay pending for the next window."""
    global _last_flush, _flushing
    with _lock:
        taken = dict(_pending)
    stamp = time.time() if now is None else now
    ok = False
    try:
        if taken:
            record = {k: v for k, v in _stored(db).items() if stamp - v["last"] < KEEP_SECONDS}
            for peer, count in taken.items():
                record[peer] = {"count": record.get(peer, {}).get("count", 0) + count, "last": stamp}
            newest = sorted(record.items(), key=lambda kv: kv[1]["last"], reverse=True)[:MAX_PEERS]
            runtime_state.put(db, KEY, dict(newest))
        ok = True
    except Exception as exc:  # a locked database must never break the 403; the next window retries
        log.warning("could not record a refused bridge peer: %s", type(exc).__name__)
    finally:
        with _lock:
            if ok:
                for peer, count in taken.items():  # keep what arrived while writing
                    left = _pending.get(peer, 0) - count
                    if left > 0:
                        _pending[peer] = left
                    else:
                        _pending.pop(peer, None)
            _last_flush, _flushing = time.monotonic(), False
    return ok


def reset() -> None:
    """Forget the pending counts (tests)."""
    global _last_flush, _flushing
    join()
    with _lock:
        _pending.clear()
        _last_flush, _flushing = float("-inf"), False


def unschedule() -> None:
    """Undo a ``note`` that asked for a flush that could not be started: the next request retries."""
    global _last_flush, _flushing
    with _lock:
        _last_flush, _flushing = float("-inf"), False


def _excluded_subnets(settings: Any, db: Any, docker: Any) -> list[Any]:
    """Return every IPv4 subnet whose addresses are containers or gateways, never a panel proxy to suggest.

    The subnets StackHull stores (core, extra, stack, sidecar), every Docker network on the host (link networks,
    ``docker0``, an operator's own compose networks) and the core gateway. A daemon that cannot be asked counts
    as no networks; the stored subnets still count.
    """
    from stackhull.docker.controller import DockerUnavailable
    from stackhull.net.ipam import stored_subnets  # net imports the API-free core

    nets = [n for _, n in stored_subnets(SimpleNamespace(settings=settings), db.connection()) if n.version == 4]
    try:
        live = list(docker.network_subnets()) if docker is not None else []
    except DockerUnavailable:
        live = []
    for subnet in live:
        try:
            net = ipaddress.ip_network(str(subnet), strict=False)
        except ValueError:
            continue
        if net.version == 4:
            nets.append(net)
    gateway = getattr(getattr(settings, "network", None), "v4_gateway", None)
    if gateway is not None:
        nets.append(ipaddress.ip_network(f"{gateway}/32"))
    return nets


def refused_proxies(settings: Any, record: dict[str, Any] | None, subnets: list[Any], *,
                    now: float | None = None) -> list[tuple[str, int]]:  # fmt: skip
    """Return ``(address, count)`` for recent refusals from an untrusted, non-public peer outside ``subnets``."""
    stamp = time.time() if now is None else now
    trusted = {str(a) for a in getattr(settings.edge, "panel_proxies", None) or ()}
    out = []
    for peer, row in (record or {}).items():
        try:
            last, count = float(row["last"]), int(row["count"])
        except (TypeError, KeyError, ValueError):
            continue
        if stamp - last >= RECENT_SECONDS or peer in trusted or not _usable(peer):
            continue
        if any(ipaddress.IPv4Address(peer) in net for net in subnets):
            continue  # a container or a gateway: the allowlist is for it, never suggest trusting it
        out.append((peer, count))
    return sorted(out, key=lambda pc: (-pc[1], pc[0]))


def check_panel_proxy_refused(ctx: CheckContext) -> CheckResult | None:
    """Warn when the panel is served through a reverse proxy and the bridge listener refused a non-public peer."""
    if not getattr(ctx.settings.edge, "panel_hosts", None) or ctx.db is None:
        return None  # no forwarded panel host: a refused peer is not a panel proxy
    found = refused_proxies(ctx.settings, _stored(ctx.db), _excluded_subnets(ctx.settings, ctx.db, ctx.docker))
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
