"""Facts the DNS desired state is built from: the NAT's public IPv4, the host's global IPv6, the v4 proof.

Nothing here writes to the zone. The only outside call is ``GET https://<v4 resolver>/cdn-cgi/trace``; no
domain, token or header is sent. Logs carry ports and counts only, never an address or a name.
"""

from __future__ import annotations

import ipaddress
import logging
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from stackhull.core.db import now_iso
from stackhull.dns import store
from stackhull.net import forward, preflight

log = logging.getLogger(__name__)

TRACE_TIMEOUT = 5.0
PROOF_VALID_S = 24 * 3600  # an ``ok`` proof stays valid this long
STREAK = 3  # counted runs without a success before a port reads ``no``
FAIL_GAP_S = 3600  # a run counts toward the streak only this long after the last counted one
PortKey = tuple[int, str]
BRIDGE_PREFIXES = ("docker", "br-", "veth", "cni", "flannel", "virbr")


@dataclass(frozen=True)
class Fact:
    """A learned value: ``stale`` means the last fetch failed and ``value`` is the cached one."""

    value: str | None
    stale: bool = False
    at: str | None = None

    @property
    def fresh(self) -> bool:
        """Known and fetched on this run."""
        return self.value is not None and not self.stale


@dataclass(frozen=True)
class Facts:
    """Everything ``desired_records`` needs; ``nat4`` maps ``(port, proto)`` to ok | no | unknown."""

    public_v4: Fact = field(default_factory=lambda: Fact(None))
    host_v6: ipaddress.IPv6Address | None = None
    nat4: dict[PortKey, str] = field(default_factory=dict)


def trace_url() -> str:
    """Return the v4 echo URL, built from the IPv4 entry of ``TUNNEL_PROBE_HOSTS`` (no new address literal)."""
    return f"https://{preflight.TUNNEL_PROBE_HOSTS[0]}/cdn-cgi/trace"


def _fetch_trace(url: str) -> str:
    with urllib.request.urlopen(url, timeout=TRACE_TIMEOUT) as resp:  # noqa: S310  # nosec B310 - fixed https URL
        return resp.read(4096).decode("ascii", "replace")


def parse_trace(text: str) -> str | None:
    """Return the ``ip=`` value when it is a global unicast IPv4, else ``None``."""
    for line in text.splitlines():
        k, _, v = line.partition("=")
        if k.strip() == "ip":
            try:
                ip = ipaddress.IPv4Address(v.strip())
            except ValueError:
                return None
            return str(ip) if forward.routable(ip) else None
    return None


def public_v4(rt: Any, fetch: Callable[[str], str] | None = None) -> Fact:
    """Learn the NAT's public IPv4; on any failure return the cached value marked stale."""
    try:
        got = parse_trace((fetch or _fetch_trace)(trace_url()))
    except Exception:  # a failed fetch keeps the cached address
        got = None
    if got is not None:
        stamp = now_iso()
        store.set_state(rt.db, "public_v4", got)
        store.set_state(rt.db, "public_v4_at", stamp)
        store.set_state(rt.db, "public_v4_stale", "0")
        return Fact(got, False, stamp)
    log.info("dns: the public IPv4 could not be learned this run")
    store.set_state(rt.db, "public_v4_stale", "1")  # for the status page: the cached value is stale
    return Fact(store.get_state(rt.db, "public_v4"), True, store.get_state(rt.db, "public_v4_at"))


def host_v6(rt: Any) -> ipaddress.IPv6Address | None:
    """Return the host's stable global IPv6, or ``None`` (v6 off, or none exists).

    Same interface query as ``certs.preflight.host_addresses`` (``ip -j -6 addr show``), kept with its flags so
    temporary (privacy), deprecated and non-global (ULA, link-local) addresses are skipped.
    """
    if rt.settings.network.v6_mode == "off":
        return None
    rows = rt.host.ip_json("-6", "addr", "show") or []
    cs_net = rt.settings.network.v6_subnet
    found: list[ipaddress.IPv6Address] = []
    for row in rows:
        if str(row.get("ifname", "")).startswith(BRIDGE_PREFIXES):
            continue  # a Docker bridge (routed v6 mode gives it a global address), never the host's own
        for a in row.get("addr_info", []):
            if not a.get("local") or a.get("temporary") or a.get("deprecated") or a.get("scope", "global") != "global":
                continue
            try:
                ip = ipaddress.IPv6Address(a["local"])
            except ValueError:
                continue
            if cs_net is not None and ip in ipaddress.IPv6Network(str(cs_net)):
                continue  # the StackHull Docker network's gateway, not the host
            if forward.routable(ip):
                found.append(ip)
    return min(found) if found else None


def prefix64(addr: ipaddress.IPv6Address) -> ipaddress.IPv6Network:
    """Return the /64 an address sits in."""
    return ipaddress.IPv6Network((int(addr) >> 64 << 64, 64))


def from_suffix(prefix: ipaddress.IPv6Network | ipaddress.IPv6Address, suffix: str) -> ipaddress.IPv6Address:
    """Join a /64 (or an address in it) with an interface id: ``::1`` becomes ``<prefix>::1``."""
    net = prefix if isinstance(prefix, ipaddress.IPv6Network) else prefix64(prefix)
    low = int(ipaddress.IPv6Address(suffix)) & ((1 << 64) - 1)
    return ipaddress.IPv6Address(int(net.network_address) | low)


def _age_s(stamp: str | None) -> float | None:
    try:
        return (datetime.now(UTC) - datetime.fromisoformat(str(stamp))).total_seconds()
    except (TypeError, ValueError):
        return None


def _misses(rt: Any, name: str, v4: str | None) -> int:
    """Return the streak of runs without a success for this address; one of another address counts for nothing."""
    if v4 is None or store.get_state(rt.db, f"nat4_fails_v4:{name}") != v4:
        return 0
    return int(store.get_state(rt.db, f"nat4_fails:{name}") or 0)


def _count_miss(rt: Any, name: str, v4: str) -> int:
    """Count one run without a success (spaced ``FAIL_GAP_S`` apart); return the streak for this address."""
    n, new = _misses(rt, name, v4), store.get_state(rt.db, f"nat4_fails_v4:{name}") != v4
    age = _age_s(store.get_state(rt.db, f"nat4_fail_at:{name}"))
    if new or age is None or age >= FAIL_GAP_S:
        n += 1
        store.set_states(rt.db, {f"nat4_fails:{name}": str(n), f"nat4_fails_v4:{name}": v4,
                                 f"nat4_fail_at:{name}": now_iso()})  # fmt: skip
    return n


def _proven(rt: Any, name: str, v4: str | None) -> bool:
    """Whether a proof younger than ``PROOF_VALID_S`` was made for this very address (``ok|<time>|<address>``).

    An entry without an address (written before the address was kept) proves nothing: a live A stays as it is
    until the next good test writes the full form.
    """
    parts = (store.get_state(rt.db, f"nat4:{name}") or "").split("|")
    if v4 is None or len(parts) != 3 or parts[0] != "ok" or parts[2] != v4:
        return False
    age = _age_s(parts[1])
    return age is not None and age < PROOF_VALID_S


def port_state(rt: Any, name: str, v4: str | None) -> str:
    """Return the stored state of one port (``443/tcp``) for an address: ok | no | unknown (nothing is tested)."""
    if _proven(rt, name, v4):
        return "ok"
    return "no" if _misses(rt, name, v4) >= STREAK else "unknown"


def nat4_proof(
    rt: Any, ports: Iterable[PortKey], v4: Fact | None = None, prober: Any = None, *, count: bool = True
) -> dict[PortKey, str]:
    """Prove, per port, that the NAT's public IPv4 reaches this host (hairpin with an identity proof).

    ``ok`` stays valid 24 h, for the address it was made for and no other; the count of misses starts again
    with a new address. One inconclusive run is ``unknown``; ``no`` only after ``STREAK`` counted runs
    without a success while the public v4 is known and fresh. Without a fresh v4 everything is ``unknown``.
    ``count=False`` (a run triggered by an install, a redeploy or an edge apply) may record a success but never
    counts a miss toward the streak (the ``may_break=False`` rule of ``net.forward``).
    """
    v4 = v4 or public_v4(rt)
    wanted = sorted(set(ports))
    out: dict[PortKey, str] = {k: "unknown" for k in wanted}
    if not v4.fresh or not wanted:
        return out
    prober = prober or forward.Prober(rt, rt.host)
    by_port = {(t.port, t.proto): t for t in reversed(forward.targets(rt))}
    mine = forward.host_ips(prober.host)
    leaves = forward.expected_leaves(rt)
    for key in wanted:
        name = f"{key[0]}/{key[1]}"
        t = by_port.get(key)
        if t is None:
            continue  # no live target for this port: nothing was tested, so nothing is counted
        try:
            ok = bool(prober.inside(t, [v4.value], mine, leaves))
        except Exception:  # a probe error says nothing about the NAT
            if _proven(rt, name, v4.value):
                out[key] = "ok"
            continue
        if ok:
            store.set_states(rt.db, {f"nat4:{name}": f"ok|{now_iso()}|{v4.value}", f"nat4_fails:{name}": "0"})
            out[key] = "ok"
            continue
        if count:
            _count_miss(rt, name, str(v4.value))
        out[key] = port_state(rt, name, v4.value)  # a proof of this address younger than 24 h still stands
    return out


def answers(rt: Any, addr: str, ports: Iterable[PortKey], prober: Any = None) -> bool | None:
    """Whether this server still answers at ``addr``, an address a record names but the NAT no longer reports.

    Only TLS ports are asked, by our own certificate: an open port at an address we no longer have may be
    anybody's. ``None``: there is nothing to ask with, or the address is on the host itself or not public.
    """
    prober = prober or forward.Prober(rt, rt.host)
    mine, leaves, wanted = forward.host_ips(prober.host), forward.expected_leaves(rt), set(ports)
    asked = [t for t in forward.targets(rt) if t.probe == "tls" and (t.port, t.proto) in wanted]
    if not asked or not leaves or addr in mine or not forward.routable(ipaddress.ip_address(addr)):
        return None
    return any(prober.inside(t, [addr], mine, leaves) for t in asked)


def gather(
    rt: Any, ports: Iterable[PortKey], fetch: Callable[[str], str] | None = None, prober: Any = None, *,
    count: bool = True,
) -> Facts:
    """Collect all facts for one desired-state run (``count``: see ``nat4_proof``)."""
    v4 = public_v4(rt, fetch)
    return Facts(v4, host_v6(rt), nat4_proof(rt, ports, v4, prober, count=count))
