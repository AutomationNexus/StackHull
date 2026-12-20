"""The built-in remote access listener's shared rules, its recorded state and its doctor check (API-free).

Notes
-----
A site with no public edge of its own (an observe hub, a second site) is reached through another site's edge: that
edge has an external route to this host's LAN address. ``edge.remote_access`` makes the manager listen there itself
(``bind:port``) and serve the panel to the edge addresses in ``allow`` only. The serving process records whether the
listener is bound in ``runtime_state`` (``hull doctor`` runs in its own process and reads that record). The check
only reads: it never stops a unit and never binds a port.
"""

from __future__ import annotations

import ipaddress
import socket
import time
from typing import Any

from stackhull.core import naming, runtime_state
from stackhull.core.checks import CheckContext, CheckResult, register_check
from stackhull.core.settings import is_private_v4

KEY = "edge.remote_access.listener"
CHECK_ID = "edge.remote_access"
LEGACY_UNIT = "hull-panel-proxy.service"  # the hand-made reverse proxy this listener replaces
_PROBE = "192.0.2.1"  # RFC 5737 TEST-NET-1: a UDP connect only asks the kernel which source it would use


def settings_of(settings: Any) -> Any:
    """Return ``edge.remote_access`` (``None`` for settings from before it existed)."""
    return getattr(getattr(settings, "edge", None), "remote_access", None)


def endpoint(settings: Any) -> tuple[str, int] | None:
    """Return ``(bind, port)`` when remote access is enabled, else ``None``."""
    ra = settings_of(settings)
    if ra is None or not ra.enabled or ra.bind is None:
        return None
    return str(ra.bind), int(ra.port)


def allowed(settings: Any) -> frozenset[str]:
    """Return the edge addresses that may connect (empty when remote access is off: fail closed)."""
    ra = settings_of(settings)
    if ra is None or not ra.enabled:
        return frozenset()
    return frozenset(str(a) for a in ra.allow)


_DOCKER_IFACES = ("docker0", "br-", "veth")  # Docker's own bridges: never a LAN address to bind


def host_v4(host: Any) -> dict[str, str]:
    """Return this host's IPv4 addresses mapped to their interface (``ip -j -4 addr``); empty when unknown."""
    try:
        rows = host.ip_json("-4", "addr", "show") or []
    except Exception:  # a host probe that fails checks nothing more
        return {}
    return {a["local"]: str(r.get("ifname") or "") for r in rows if isinstance(r, dict)
            for a in r.get("addr_info") or () if isinstance(a, dict) and a.get("local")}  # fmt: skip


def stackhull_subnets(settings: Any, db: Any) -> list[Any]:
    """Return every IPv4 bridge subnet StackHull has stored (core, bridge extra, stack, sidecar); empty when unknown.

    A ``macvlan``/``ipvlan`` extra network shares the LAN's own subnet, so it is skipped: the LAN address to bind
    and the edge on that LAN live there.
    """
    from types import SimpleNamespace

    from stackhull.net.ipam import stored_subnets  # net imports the API-free core

    extras = getattr(getattr(settings, "network", None), "extra_networks", None) or ()
    lan = {f"extra {e.name}" for e in extras if getattr(e, "driver", "bridge") != "bridge"}
    try:
        rows = stored_subnets(SimpleNamespace(settings=settings), db.connection())
    except Exception:  # an unreadable database checks nothing more
        return []
    return [n for owner, n in rows if n.version == 4 and owner not in lan]


def conflict(settings: Any, manager_port: int, *, nets: Any = (), addrs: dict[str, str] | None = None) -> str | None:
    """Return why the configured listener must not bind or trust what it names, else ``None``.

    Always: the manager's own port, the core gateway and subnet. With ``nets`` (``stackhull_subnets``) and ``addrs``
    (``host_v4``), also a bind inside a StackHull network or on a Docker bridge, and an edge address that is a
    StackHull network address, the core gateway or one of this host's own addresses (every process on this host
    would be trusted as the edge).
    """
    ra = settings_of(settings)
    if ra is None or ra.bind is None:
        return None
    if int(ra.port) == int(manager_port):
        return f"port {ra.port} is the manager's own port"
    addrs = addrs or {}
    net = getattr(settings, "network", None)
    gateway, subnet = getattr(net, "v4_gateway", None), getattr(net, "v4_subnet", None)
    if gateway is not None and ra.bind == gateway:
        return f"{ra.bind} is the StackHull network's gateway (the bridge listener), not a LAN address"
    if subnet is not None and ra.bind in subnet:
        return f"{ra.bind} is inside the StackHull network {subnet}, not a LAN address"
    bind = ipaddress.IPv4Address(str(ra.bind))
    if any(bind in n for n in nets):
        return f"{ra.bind} is inside a StackHull network, not a LAN address"
    if addrs.get(str(ra.bind), "").startswith(_DOCKER_IFACES):
        return f"{ra.bind} is a Docker bridge address ({addrs[str(ra.bind)]}), not a LAN address"
    for edge in ra.allow:
        ip = ipaddress.IPv4Address(str(edge))
        if ip == gateway or (subnet is not None and ip in subnet) or any(ip in n for n in nets):
            return f"edge address {edge} is inside a StackHull network"
        if str(edge) in addrs:
            return f"edge address {edge} is one of this host's own addresses"
    return None


def suggest_bind() -> str | None:
    """Return the source address of this host's default route (its primary LAN IPv4), or ``None``.

    A UDP ``connect`` sends nothing: the kernel only picks the route and the source address for it.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((_PROBE, 9))
            addr = sock.getsockname()[0]
    except OSError:
        return None
    try:
        ip = ipaddress.IPv4Address(addr)
    except ValueError:
        return None
    if ip.is_loopback or ip.is_unspecified or ip.is_link_local or not is_private_v4(ip):
        return None  # a public default-route source is never picked for the operator
    return addr


def panel_names(settings: Any) -> list[str]:
    """Return the public host names the panel answers on: ``<panel_host>.<domain>`` (when set), then ``panel_hosts``."""
    edge = settings.edge
    names = [f"{edge.panel_host}.{edge.domain}"] if edge.domain else []
    return names + [str(h) for h in edge.panel_hosts or () if str(h) not in names]


def route_hints(settings: Any, bind: str | None = None) -> list[str]:
    """Return the ``hull routes add`` line(s) to run on the edge site, one per forwarded panel host name.

    An edge site's route is one label under that site's ``edge.domain``, so the line names the label and the domain
    the edge site must have for the route to serve exactly this name.
    """
    ra = settings_of(settings)
    addr = bind or (str(ra.bind) if ra is not None and ra.bind is not None else None) or "<lan-ip>"
    port = ra.port if ra is not None else 9444
    hosts = [str(h) for h in settings.edge.panel_hosts or ()]
    if not hosts:
        return [naming.cmd("routes", "add", "<name>", f"http://{addr}:{port}", "--auth", "sso")]
    lines = []
    for h in hosts:
        label, _, parent = h.partition(".")
        line = naming.cmd("routes", "add", label, f"http://{addr}:{port}", "--auth", "sso")
        lines.append(f"{line}   # serves {h} on an edge site whose domain is {parent}")
    return lines


STALE_SECONDS = 180  # the serving process re-records at least every 60 s; an older record is a stopped one
REFRESH_SECONDS = 60


def record(db: Any, value: dict[str, Any] | None) -> None:
    """Store (or, for ``None``, clear) the serving process's listener state."""
    if value is None:
        runtime_state.delete(db, KEY)
    else:
        runtime_state.put(db, KEY, {**value, "at": time.time()})


def stored(db: Any) -> dict[str, Any] | None:
    """Return the recorded listener state, or ``None``."""
    try:
        value = runtime_state.get(db, KEY)
    except Exception:  # a damaged record reads as none
        return None
    return value if isinstance(value, dict) else None


def _legacy_active(ctx: CheckContext) -> bool:
    try:
        got = ctx.host.run(["systemctl", "is-active", LEGACY_UNIT])
    except Exception:
        return False
    # require systemd's own word, not just a zero exit: a probe that answers every command alike must not count
    return got is not None and got[0] == 0 and str(got[1]).strip() == "active"


_STOP_LEGACY = f"stop the hand-made proxy: `systemctl disable --now {LEGACY_UNIT}`"


def _public(ra: Any) -> list[str]:
    return [str(a) for a in ([ra.bind] if ra.bind is not None else []) + list(ra.allow) if not is_private_v4(a)]


def check_remote_access(ctx: CheckContext) -> CheckResult | None:
    """Warn when remote access is on but not bound, or binds or trusts a public address; name a hand-made proxy."""
    result = _check(ctx)
    ra = settings_of(ctx.settings)
    public = _public(ra) if ra is not None and ra.enabled else []
    if public and result is not None and result.status in ("ok", "info"):
        return CheckResult(CHECK_ID, "warn", f"remote access binds or trusts a public address: {', '.join(public)}",
                           hint="the edge proxy's address is trusted like the edge; keep the listener on a private "
                                "network or firewall the port to the edge alone")  # fmt: skip
    return result


def _check(ctx: CheckContext) -> CheckResult | None:
    ra = settings_of(ctx.settings)
    legacy = _legacy_active(ctx)
    if ra is None or not ra.enabled:
        if not legacy:
            return None
        return CheckResult(
            CHECK_ID, "info", f"a hand-made panel proxy ({LEGACY_UNIT}) is running; StackHull has this built in",
            hint=(f"`{naming.cmd('edge', 'remote-access', 'enable', '--from', '<edge-ip>')}` replaces it; "
                  f"then {_STOP_LEGACY}"),
        )
    where = f"{ra.bind}:{ra.port}"
    clash = conflict(ctx.settings, ctx.listen_port, nets=stackhull_subnets(ctx.settings, ctx.db) if ctx.db else (),
                     addrs=host_v4(ctx.host))  # fmt: skip
    if clash:
        return CheckResult(CHECK_ID, "warn", f"remote access on {where} cannot bind: {clash}",
                           hint=f"pick another address or port: `{naming.cmd('edge', 'remote-access', 'enable', '--help')}`")
    rec = stored(ctx.db) if ctx.db is not None else None
    fresh = rec is not None and time.time() - float(rec.get("at") or 0) < STALE_SECONDS
    if not fresh or rec.get("bind") != str(ra.bind) or rec.get("port") != ra.port:
        hint = "the panel service binds it within 30 s; if this persists, restart it (`systemctl restart stackhull`)"
        if legacy:
            hint = f"{_STOP_LEGACY}; {hint}"
        return CheckResult(CHECK_ID, "warn", f"remote access on {where} is not bound yet", hint=hint)
    if not rec.get("bound"):
        error = str(rec.get("error") or "unknown error")[:200]
        busy = "in use" in error.lower() or legacy
        hint = (f"something else listens on port {ra.port}; " + (_STOP_LEGACY if legacy else "stop it or pick "
                "another port") if busy else f"check that {ra.bind} is an address of this host (`ip -4 addr`)")
        return CheckResult(CHECK_ID, "warn", f"remote access on {where} is not bound: {error}", hint=hint,
                           data={"error": error})
    if legacy:
        return CheckResult(CHECK_ID, "info", f"remote access is listening on {where}; the hand-made proxy "
                           f"({LEGACY_UNIT}) still runs", hint=_STOP_LEGACY)
    allow = ", ".join(str(a) for a in ra.allow)
    return CheckResult(CHECK_ID, "ok", f"remote access is listening on {where} for {allow}")


register_check(CHECK_ID, check_remote_access, order=63, phases=["doctor"])
