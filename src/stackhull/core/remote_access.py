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


def conflict(settings: Any, manager_port: int) -> str | None:
    """Return why the configured listener must not bind (a clash with the manager's own listeners), else ``None``."""
    ra = settings_of(settings)
    if ra is None or ra.bind is None:
        return None
    if int(ra.port) == int(manager_port):
        return f"port {ra.port} is the manager's own port"
    net = getattr(settings, "network", None)
    gateway = getattr(net, "v4_gateway", None)
    subnet = getattr(net, "v4_subnet", None)
    if gateway is not None and ra.bind == gateway:
        return f"{ra.bind} is the StackHull network's gateway (the bridge listener), not a LAN address"
    if subnet is not None and ra.bind in subnet:
        return f"{ra.bind} is inside the StackHull network {subnet}, not a LAN address"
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
    return None if ip.is_loopback or ip.is_unspecified or ip.is_link_local else addr


def panel_names(settings: Any) -> list[str]:
    """Return the public host names the panel answers on: ``<panel_host>.<domain>`` (when set), then ``panel_hosts``."""
    edge = settings.edge
    names = [f"{edge.panel_host}.{edge.domain}"] if edge.domain else []
    return names + [str(h) for h in edge.panel_hosts or () if str(h) not in names]


def route_hints(settings: Any, bind: str | None = None) -> list[str]:
    """Return the ``hull routes add`` line(s) to run on the edge site, one per forwarded panel host name.

    The edge site's route label is the name's first DNS label (served under that site's ``edge.domain``).
    """
    ra = settings_of(settings)
    addr = bind or (str(ra.bind) if ra is not None and ra.bind is not None else None) or "<lan-ip>"
    port = ra.port if ra is not None else 9444
    hosts = [str(h) for h in settings.edge.panel_hosts or ()] or ["<name>.<edge-domain>"]
    return [naming.cmd("routes", "add", h.split(".", 1)[0], f"http://{addr}:{port}", "--auth", "sso") for h in hosts]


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
        got = ctx.host.run(["systemctl", "is-active", "--quiet", LEGACY_UNIT])
    except Exception:
        return False
    return got is not None and got[0] == 0


_STOP_LEGACY = f"stop the hand-made proxy: `systemctl disable --now {LEGACY_UNIT}`"


def check_remote_access(ctx: CheckContext) -> CheckResult | None:
    """Warn when remote access is on but not bound, and name a hand-made panel proxy that should go."""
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
    clash = conflict(ctx.settings, ctx.listen_port)
    if clash:
        return CheckResult(CHECK_ID, "warn", f"remote access on {where} cannot bind: {clash}",
                           hint=f"pick another address or port: `{naming.cmd('edge', 'remote-access', 'enable', '--help')}`")
    rec = stored(ctx.db) if ctx.db is not None else None
    if rec is None or rec.get("bind") != str(ra.bind) or rec.get("port") != ra.port:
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
