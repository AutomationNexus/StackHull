"""Typed settings, persisted as one ``settings`` row per group."""

from __future__ import annotations

import contextlib
import ipaddress
import json
import logging
import posixpath
import re
import zoneinfo
from collections.abc import Callable
from datetime import time
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal, Self
from urllib.parse import urlsplit

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    computed_field,
    field_validator,
    model_validator,
)

from stackhull.core import activity, naming
from stackhull.core.db import Database, now_iso
from stackhull.core.mountinfo import MountRequirement, split_app_key

log = logging.getLogger(__name__)

_HOSTNAME = re.compile(
    r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$"
)

_ENTRYPOINT = re.compile(r"[a-z][a-z0-9-]{0,30}[a-z0-9]?")
RESERVED_ENTRYPOINTS = frozenset({"ping", "web", "websecure"})  # never a raw route's own entrypoint
PING_PORT = 8082  # render/traefik.py: Traefik's health entrypoint
TRAEFIK_DASHBOARD_HOST = "traefik"  # the dashboard's host label (the Traefik app's own route host)
PANEL_HOSTS_MAX, PANEL_PROXIES_MAX = 16, 16  # edge.panel_hosts / edge.panel_proxies upper bounds
_ZERO_NET_V4 = ipaddress.IPv4Network("0.0.0.0/8")  # "this network": never a proxy peer

_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def _abs_posix(value: str) -> str:
    if not PurePosixPath(value).is_absolute():
        raise ValueError("must be an absolute POSIX path")
    return value


def _hostname(value: str) -> str:
    if not _HOSTNAME.fullmatch(value.lower()):
        raise ValueError("must be a valid hostname")
    return value.lower()


AbsPath = Annotated[str, AfterValidator(_abs_posix)]
Hostname = Annotated[str, AfterValidator(_hostname)]
Port = Annotated[int, Field(ge=1, le=65535)]
V4Net, V6Net = ipaddress.IPv4Network, ipaddress.IPv6Network
V4Addr, V6Addr = ipaddress.IPv4Address, ipaddress.IPv6Address


class _Group(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _gateway_in_subnet(subnet: Any, gateway: Any, what: str) -> None:
    if subnet is not None and gateway is not None and gateway not in subnet:
        raise ValueError(f"{what} gateway {gateway} is outside {subnet}")


def host_timezone(localtime: Path | None = None, zone_file: Path | None = None) -> str:
    """Return the host's IANA time zone, or ``Etc/UTC`` when the host does not name one."""
    target = (localtime or Path("/etc/localtime")).resolve(strict=False).as_posix()
    marker = "/zoneinfo/"
    if marker in target and target.rsplit(marker, 1)[1]:
        return target.rsplit(marker, 1)[1]
    try:
        return (zone_file or Path("/etc/timezone")).read_text(encoding="utf-8").strip() or "Etc/UTC"
    except OSError:
        return "Etc/UTC"


def _iana_zone(value: str) -> str:
    try:
        zoneinfo.ZoneInfo(value)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        raise ValueError("must be an IANA time zone name such as Europe/Berlin") from None
    return value


class GeneralSettings(_Group):
    """System-wide behaviour every app container inherits."""

    timezone: str = Field(default_factory=lambda: host_timezone(), validate_default=True)

    @field_validator("timezone")
    @classmethod
    def _zone(cls, v: str) -> str:
        return _iana_zone(v)


_DECLARABLE_ROOTS = frozenset({"config_root", "data_root", "backup_target"})  # paths with a mount
# where a virtual_root may be: a provider gets that folder read-write, so it is never a system or home folder
_VIRTUAL_PARENTS = ("/mnt", "/media", "/srv")


def _overlap(a: str, b: str) -> bool:
    pa, pb = PurePosixPath(posixpath.normpath(a)), PurePosixPath(posixpath.normpath(b))
    return pa.is_relative_to(pb) or pb.is_relative_to(pa)


# one Maintainerr collection. A second one follows on a line of its own: its titles are typed in a field of one line, so a
# line break is the one character that is in no name, and the older rule for one name never let it in
_COLLECTION = r"\S([^\x00-\x1f\x7f]{0,198}\S)?"


class PathsSettings(_Group):
    """Where config and data live, and what kind of mount each declared path needs.

    ``mounts`` is keyed by the path field it describes. A path with no entry is ``managed``: the
    product creates it and owns it, exactly as before. Declaring an identity never changes how the
    path itself is stored; it only states what the mount table must show for it.

    ``virtual_root`` is the parent folder of streaming filesystems (the ``virtual`` mounts); unset, no app gets one.
    It is not declarable: an absent streaming mount never holds an app back. ``virtual_library`` keeps a folder of links
    in it that shows Plex a streamed title only while there is no local file of it (``lifecycle.virtual_library``).
    ``virtual_ready_tag`` tags the films and series whose local files all have a good streamed copy (``lifecycle.copy_tag``).
    ``virtual_ready_collection`` names a Maintainerr collection, or one of films and one of series on two lines; their titles
    get such a copy, at most ``virtual_ready_daily`` a day together (``lifecycle.copy_prepare``). Empty is off.
    """

    config_root: AbsPath = "/srv/stackhull/config"
    data_root: AbsPath = "/srv/stackhull/data"
    backup_target: AbsPath | None = None
    virtual_root: AbsPath | None = None
    virtual_library: bool = False
    virtual_ready_tag: bool = False
    virtual_ready_collection: str = Field("", max_length=401, pattern=rf"^({_COLLECTION}(\n{_COLLECTION})?)?$")
    virtual_ready_daily: int = Field(5, ge=1, le=20)
    mounts: dict[str, MountRequirement] = {}

    @field_validator("virtual_root")
    @classmethod
    def _virtual_path(cls, v: str | None) -> str | None:
        if v is None:
            return v
        if v.startswith("//") or posixpath.normpath(v) != v:
            raise ValueError("must be a normalized path, without a trailing slash")
        if len(PurePosixPath(v).parts) < 3 or not any(PurePosixPath(v).is_relative_to(d) for d in _VIRTUAL_PARENTS):
            raise ValueError("must be a folder of its own below /mnt, /media or /srv, for example /mnt/virtual")
        return v

    @model_validator(mode="after")
    def _virtual_root(self) -> Self:
        if self.virtual_root is None:
            if self.virtual_library:
                raise ValueError("virtual_library needs a virtual_root")
            if self.virtual_ready_tag:
                raise ValueError("virtual_ready_tag needs a virtual_root")
            return self
        others = {"config_root": self.config_root, "data_root": self.data_root, "backup_target": self.backup_target}
        others |= {f"the source of {k}": r.path for k, r in self.mounts.items()}
        for what, path in others.items():
            if path and _overlap(self.virtual_root, path):
                raise ValueError(f"virtual_root and {what} must not be the same folder or inside each other")
        return self

    @model_validator(mode="after")
    def _mounts(self) -> Self:
        unknown = sorted(k for k in set(self.mounts) - _DECLARABLE_ROOTS if split_app_key(k) is None)
        if unknown:
            raise ValueError(
                f"mounts: {unknown[0]!r} is not a declared path; use one of "
                + ", ".join(sorted(_DECLARABLE_ROOTS)) + " or app:<app>:<container>:<target>"
            )
        if any(split_app_key(k) and r.policy == "managed" for k, r in self.mounts.items()):
            raise ValueError("mounts: an app bind is declared only as required_external or optional_external")
        if any(split_app_key(k) is None and r.path is not None for k, r in self.mounts.items()):
            raise ValueError("mounts: 'path' is for app:<id>:<container>:<target> keys only")
        if "backup_target" in self.mounts and self.backup_target is None:
            raise ValueError("mounts: backup_target has no path to declare a mount for")
        return self


class MediaSettings(_Group):
    """Media user and library layout."""

    puid: int = Field(911, ge=0)
    pgid: int = Field(911, ge=0)
    umask: str = Field("002", pattern=r"^0?[0-7]{3}$")
    categories: list[str] = ["tv-sonarr", "radarr", "whisparr", "lidarr"]
    libraries: list[str] = ["tvshows", "movies", "music"]


IPAM_EXCLUDE_MAX = 32  # ranges StackHull must never pick a subnet from (a remote LAN the host has no route to)


class ExtraNetwork(_Group):
    """An additional Docker network."""

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]{0,62}$")
    driver: Literal["bridge", "macvlan", "ipvlan"] = "bridge"
    parent: str | None = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,14}$")
    ipvlan_mode: Literal["l2", "l3"] = "l2"
    v4_subnet: V4Net | None = None
    v4_gateway: V4Addr | None = None
    v4_ip_range: V4Net | None = None
    v6_subnet: V6Net | None = None
    v6_gateway: V6Addr | None = None
    v6_ip_range: V6Net | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        _gateway_in_subnet(self.v4_subnet, self.v4_gateway, "v4")
        _gateway_in_subnet(self.v6_subnet, self.v6_gateway, "v6")
        if self.v4_ip_range is not None and self.v4_subnet is None:
            raise ValueError("v4_ip_range needs v4_subnet")
        if self.v6_ip_range is not None and self.v6_subnet is None:
            raise ValueError("v6_ip_range needs v6_subnet")
        if self.driver != "ipvlan" and self.ipvlan_mode != "l2":
            raise ValueError("ipvlan_mode applies to the ipvlan driver only")
        if self.driver in ("macvlan", "ipvlan") and not self.parent:
            raise ValueError(f"the {self.driver} driver needs a parent interface")
        if self.driver == "bridge" and self.parent:
            raise ValueError("a bridge network has no parent interface")
        return self


class NetworkSettings(_Group):
    """The shared Docker network."""

    name: str = "stackhull"
    adopted: bool = False
    v4_subnet: V4Net | None = None
    v4_gateway: V4Addr | None = None
    v6_mode: Literal["nat66", "ula", "routed", "off"] = "nat66"
    v6_subnet: V6Net | None = None
    v6_gateway: V6Addr | None = None
    # the one RFC 4193 /48 every new `ula` network is carved from. Changing it affects future picks
    # only; a stored subnet never moves. Unset: derived from the core subnet when that is longer than /48, else a random /48 is persisted.
    ula_pool: V6Net | None = None
    extra_networks: list[ExtraNetwork] = []
    ipam_exclude: list[V4Net | V6Net] = Field(default=[], max_length=IPAM_EXCLUDE_MAX)
    probe_target: str | None = None
    # the host address lan/domain ports bind when a bind names none; unset keeps the wildcard.
    publish_ip_v4: V4Addr | None = None
    publish_ip_v6: V6Addr | None = None

    @field_validator("ula_pool")
    @classmethod
    def _ula_pool(cls, v: Any) -> Any:
        if v is None:
            return None
        net = ipaddress.ip_network(str(v), strict=False) if not isinstance(v, V6Net) else v
        if not isinstance(net, V6Net) or not net.subnet_of(ipaddress.ip_network("fd00::/8")):
            raise ValueError("ula_pool must be an RFC 4193 unique-local /48 inside fd00::/8")
        if net.prefixlen != 48:
            raise ValueError("ula_pool must be exactly one /48")
        return net

    @model_validator(mode="after")
    def _check(self) -> Self:
        _gateway_in_subnet(self.v4_subnet, self.v4_gateway, "v4")
        _gateway_in_subnet(self.v6_subnet, self.v6_gateway, "v6")
        if self.publish_ip_v6 is not None and self.v6_mode == "off":
            raise ValueError("publish_ip_v6: a v6 publish address needs IPv6 enabled on the network (v6_mode is off)")
        if len(set(self.ipam_exclude)) != len(self.ipam_exclude):
            raise ValueError("ipam_exclude lists a network twice")
        for n in self.ipam_exclude:  # a typo must not exclude the whole pool
            floor = 8 if n.version == 4 else 32
            if n.prefixlen < floor:
                raise ValueError(f"ipam_exclude: {n} is wider than /{floor}")
        # Subnets are generated later, so an unconfigured network (no v4 subnet
        # yet) is valid with the nat66 default; once configured, v6 must be too.
        if self.v4_subnet is not None and self.v6_mode != "off" and self.v6_subnet is None:
            raise ValueError(f"v6_subnet is required when v6_mode is {self.v6_mode!r}")
        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def trusted_proxy_cidrs(self) -> list[str]:
        """Derived from the subnets; never typed in by hand."""
        cidrs = [str(self.v4_subnet)] if self.v4_subnet else []
        if self.v6_mode != "off" and self.v6_subnet:
            cidrs.append(str(self.v6_subnet))
        return cidrs


REMOTE_ACCESS_PORT_DEFAULT = 9444  # ``edge.remote_access.port``
REMOTE_ACCESS_ALLOW_MAX = 16
# the private ranges remote access binds and trusts without ``allow_public``: RFC 1918 and RFC 6598 (CGNAT)
PRIVATE_V4 = tuple(ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10"))


def is_private_v4(addr: Any) -> bool:
    """Return whether ``addr`` is in RFC 1918 or the RFC 6598 shared space (what remote access accepts by default)."""
    return any(ipaddress.IPv4Address(str(addr)) in net for net in PRIVATE_V4)


def _unusable_peer(addr: V4Addr) -> bool:
    """Return True for a loopback, unspecified, multicast, reserved or ``0.0.0.0/8`` address (the panel_proxies rule)."""
    return bool(addr.is_loopback or addr.is_unspecified or addr.is_multicast or addr.is_reserved
                or addr in _ZERO_NET_V4)


class RemoteAccessSettings(_Group):
    """The built-in remote access listener: the panel on a LAN address, for another site's edge only.

    Off by default. When on, the manager also listens on ``bind:port`` and serves the panel to the ``allow``
    addresses only (another site's edge proxy); every other peer is dropped. ``bind`` must be one of this host's
    own LAN addresses; whether it exists is checked when the listener binds, not here. ``bind`` and ``allow`` must
    be private (RFC 1918 or 100.64.0.0/10) unless ``allow_public`` says otherwise. The manager's own port and the
    host's networks are checked against the running install (``core.remote_access.conflict``), not here.
    """

    enabled: bool = False
    bind: V4Addr | None = None
    port: Annotated[int, Field(ge=1024, le=65535)] = REMOTE_ACCESS_PORT_DEFAULT
    allow: list[V4Addr] = Field(default_factory=list, max_length=REMOTE_ACCESS_ALLOW_MAX)
    allow_public: bool = False  # a public bind or edge address is refused unless this is set

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.bind is not None and (_unusable_peer(self.bind) or self.bind.is_link_local):
            raise ValueError("remote_access.bind: not a unicast LAN address of this host")
        for addr in self.allow:
            if _unusable_peer(addr):
                raise ValueError("remote_access.allow: an entry is not a unicast, non-loopback address")
        if len(set(self.allow)) != len(self.allow):
            raise ValueError("remote_access.allow: an address is listed twice")
        if self.bind is not None and self.bind in self.allow:
            raise ValueError("remote_access.allow: the listener's own address cannot be an edge")
        if not self.allow_public:
            if self.bind is not None and not is_private_v4(self.bind):
                raise ValueError("remote_access.bind: a public address needs allow_public (--allow-public)")
            if any(not is_private_v4(a) for a in self.allow):
                raise ValueError("remote_access.allow: a public address needs allow_public (--allow-public)")
        if self.enabled and self.bind is None:
            raise ValueError("remote_access.bind: required when remote access is enabled")
        if self.enabled and not self.allow:
            raise ValueError("remote_access.allow: name at least one edge address when remote access is enabled")
        return self


class EdgeSettings(_Group):
    """Public edge: domain, ports, TCP entrypoints."""

    domain: Hostname | None = None
    domain_skipped: bool = False
    panel_host: Hostname = naming.PANEL_HOST_DEFAULT
    lan_domain: Hostname | None = None
    http_port: Port = 80
    https_port: Port = 443
    tcp_entrypoints: dict[str, Port] = {
        "smtp": 25, "submission": 587, "smtps": 465, "imaps": 993,
    }
    # Traefik's read-only dashboard on ``traefik.<domain>`` behind StackHull sign-in; off by default
    traefik_dashboard: bool = False
    # A manifest's ``raw_tcp`` block rendered on its own Traefik entrypoint; off by default (dark until opted in)
    raw_tcp: bool = False
    # Extra fully qualified hostnames the panel answers on, forwarded by a reverse proxy (empty by default)
    panel_hosts: list[Hostname] = Field(default_factory=list, max_length=PANEL_HOSTS_MAX)
    # IPv4 peer addresses of reverse proxies whose forwarded headers the panel believes (the bridge listener is
    # plain HTTP and IPv4-only, so trust is by TCP peer, never by a header). Empty by default.
    panel_proxies: list[V4Addr] = Field(default_factory=list, max_length=PANEL_PROXIES_MAX)
    # The built-in remote access listener (another site's edge reaches the panel on a LAN address); off by default
    remote_access: RemoteAccessSettings = RemoteAccessSettings()

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.http_port == self.https_port:
            raise ValueError("http_port and https_port must differ")
        seen: set[str] = set()
        for host in self.panel_hosts:
            if "." not in host:
                raise ValueError("panel_hosts: every entry must be a fully qualified hostname")
            if host in seen:
                raise ValueError("panel_hosts: an entry is listed twice")
            seen.add(host)
        if self.domain and f"{self.panel_host}.{self.domain}" in seen:
            raise ValueError("panel_hosts: an entry already names the panel host")
        for addr in self.panel_proxies:
            if (addr.is_loopback or addr.is_unspecified or addr.is_multicast or addr.is_reserved
                    or addr in _ZERO_NET_V4):
                raise ValueError("panel_proxies: an entry is not a unicast, non-loopback address")
        if len(set(self.panel_proxies)) != len(self.panel_proxies):
            raise ValueError("panel_proxies: an address is listed twice")
        if self.domain and self.domain_skipped:
            raise ValueError("domain and domain_skipped cannot both be set")
        if self.traefik_dashboard and not self.domain:
            raise ValueError("traefik_dashboard needs a domain; turn the Traefik dashboard off first")
        if self.traefik_dashboard and self.panel_host == TRAEFIK_DASHBOARD_HOST:
            raise ValueError(f"panel_host {TRAEFIK_DASHBOARD_HOST!r} is the Traefik dashboard's host")
        taken = {self.http_port, self.https_port, PING_PORT}
        for name, port in self.tcp_entrypoints.items():
            if not _ENTRYPOINT.fullmatch(name) or name in RESERVED_ENTRYPOINTS:
                raise ValueError(f"tcp_entrypoints: {name!r} is not a usable entrypoint name")
            if port in taken:
                raise ValueError(f"tcp_entrypoints: port {port} ({name}) is already used")
            taken.add(port)
        if self.remote_access.enabled and self.remote_access.port in taken:  # stored settings off must still load
            raise ValueError(f"remote_access.port: port {self.remote_access.port} is already used by the edge")
        return self


class CertsSettings(_Group):
    """Certificate issuance."""

    challenge: Literal["http01", "dns01_cloudflare"] | None = None
    email: str | None = None
    staging: bool = True
    wildcard: bool = False
    consumers: list[str] = []

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.wildcard and self.challenge != "dns01_cloudflare":
            raise ValueError("wildcard needs the dns01_cloudflare challenge")
        if self.email is not None and not _EMAIL.fullmatch(self.email):
            raise ValueError("email must look like an address")
        return self


# the upper bounds of the session policy: a stored value above one is clamped on read
AUTH_CAPS = {"session_ttl": 90 * 86400, "session_idle": 7 * 86400, "reauth_window": 3600}


class AuthSettings(_Group):
    """Session and re-auth policy (seconds); each value is capped (``AUTH_CAPS``)."""

    session_ttl: int = Field(7 * 86400, gt=0, le=AUTH_CAPS["session_ttl"])
    session_idle: int = Field(86400, gt=0, le=AUTH_CAPS["session_idle"])
    reauth_window: int = Field(300, gt=0, le=AUTH_CAPS["reauth_window"])
    shell_enabled: bool = False


MIN_CHECK_MINUTES, MAX_CHECK_MINUTES = 15, 10080


def interval_minutes(text: str | None) -> int | None:
    """Parse ``<n>m`` or ``<n>h`` into minutes (15 minutes to 7 days); ``None`` means no schedule."""
    if text is None:
        return None
    m = re.fullmatch(r"(\d{1,5})([mh])", text)
    minutes = int(m[1]) * (60 if m[2] == "h" else 1) if m else 0
    if not MIN_CHECK_MINUTES <= minutes <= MAX_CHECK_MINUTES:
        raise ValueError("schedule must be an interval such as 30m or 6h, from 15 minutes to 7 days")
    return minutes


DEFAULT_WINDOW = "03:00-05:00"  # host-local; may wrap past midnight


def parse_window(text: str | None) -> tuple[time, time]:
    """Parse ``HH:MM-HH:MM`` (a hyphen or en dash); ``None`` is the default window."""
    parts = re.split(r"\s*[-–—]\s*", (text or DEFAULT_WINDOW).strip())
    if len(parts) != 2 or not all(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", x) for x in parts):
        raise ValueError("the update window must look like 03:00-05:00 (host-local time)")
    start, end = (time.fromisoformat(x) for x in parts)
    if start == end:
        raise ValueError("the update window must not be empty")
    return start, end


class UpdatesSettings(_Group):
    """Update policy; ``schedule`` (default every 6 hours), ``window`` (unset: 03:00-05:00 host-local)."""

    schedule: str | None = "6h"
    window: str | None = None
    health_timeout: int | None = Field(None, gt=0)
    notify_only_default: bool = True  # auto-update is off for new installs unless the operator turns this off
    self_update_auto: bool = False  # StackHull installs its own patch/minor releases itself

    @field_validator("schedule")
    @classmethod
    def _schedule(cls, v: str | None) -> str | None:
        interval_minutes(v)
        return v

    @field_validator("window")
    @classmethod
    def _window(cls, v: str | None) -> str | None:
        if v is not None:
            parse_window(v)
        return v


class Retention(_Group):
    """Backup retention counts."""

    daily: int = Field(7, ge=0)
    weekly: int = Field(4, ge=0)
    monthly: int = Field(6, ge=0)


class BackupsSettings(_Group):
    """Backup policy: daily at 03:30 host-local by default, kept 7 daily / 4 weekly / 6 monthly."""

    schedule: str | None = "03:30"  # HH:MM host-local, daily; None turns the schedule off
    retention: Retention = Retention()
    include_manager_db: bool = True
    encrypt: bool = True  # on for a fresh install; migration 0540 pins it off on an existing one

    @field_validator("schedule")
    @classmethod
    def _schedule(cls, v: str | None) -> str | None:
        if v is not None and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
            raise ValueError("schedule must be a daily time such as 03:30")
        return v

    @field_validator("retention", mode="before")
    @classmethod
    def _retention(cls, v: Any) -> Any:
        return Retention() if v is None else v  # rows stored before retention existed hold retention: null


class RegistryEntry(_Group):
    """A registry login; ``secret`` names a ``kind=registry`` secret."""

    host: str
    username: str
    secret: str


class RegistriesSettings(_Group):
    """Container registries needing credentials."""

    entries: list[RegistryEntry] = []


class DnsSettings(_Group):
    """DNS management: ``off`` makes no Cloudflare call, ``review`` queues changes, ``auto`` applies."""

    mode: Literal["off", "review", "auto"] = "off"
    ttl: int = Field(300, ge=60, le=86400)
    report_address: str | None = None
    mta_sts_mode: Literal["testing", "enforce"] = "testing"  # the MTA-STS policy StackHull keeps in Stalwart
    caa: bool = True
    tlsa: bool = False
    lan_rewrites: bool = False  # off by default; when on, LAN-client-scoped user rules (dns/lan.py)
    write_cap: int = Field(20, ge=1, le=200)

    @field_validator("report_address")
    @classmethod
    def _report(cls, v: str | None) -> str | None:
        if v is not None and not _EMAIL.fullmatch(v):
            raise ValueError("report_address must look like an address")
        return v


_SITE_ID = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?")


class SiteSettings(_Group):
    """Site identity among independent sites; unset means a standalone single-host install."""

    id: str | None = None  # a short slug such as ``node-b``; it labels this site's metrics on a hub
    name: str | None = None  # what an operator reads in the fleet view; plain text, never a URL

    @field_validator("id")
    @classmethod
    def _id(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().lower()
        if not _SITE_ID.fullmatch(v):
            raise ValueError("must be 1-32 lowercase letters, digits or interior hyphens")
        return v

    @field_validator("name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not v or len(v) > 64:
            raise ValueError("must be 1-64 characters")
        if any(ch < " " or ch == "\x7f" for ch in v):
            raise ValueError("must not contain control characters")
        return v

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.name is not None and self.id is None:
            raise ValueError("site: a name needs an id")
        return self


_URL_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?)*\.?")


def _url_host_ok(host: str, netloc: str) -> bool:
    """Say whether a URL's host is a DNS name or an IP address (a bracketed one for IPv6) and nothing else.

    ``urlsplit`` keeps a backslash, a space or other odd characters in the host, and other URL parsers read such
    a host differently (a backslash as a path separator), so the bearer would go elsewhere; refuse them.
    """
    if any(ch in netloc for ch in "\\ \t%"):
        return False
    if netloc.startswith("["):
        try:
            return ipaddress.ip_address(host).version == 6
        except ValueError:
            return False
    return len(host) <= 253 and _URL_HOST.fullmatch(host) is not None


def _base_url(value: str, *, https_only: bool = False) -> str:
    """Validate a StackHull base URL: http(s), a host, an optional port, and nothing else.

    The caller appends its own API path, so a path, query, fragment or embedded credentials would either be lost
    or send the bearer somewhere else; refuse them here. ``https_only`` refuses ``http://``: a URL a push token
    travels to must never send it in the clear.
    """
    text = value.strip()
    kind = "an https://" if https_only else "an http:// or https://"
    # ``urlsplit`` silently drops tab, CR and LF before it reads the host, so a control character would pass
    # the host check yet stay in the stored value; refuse every control character up front.
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text):
        raise ValueError(f"must be {kind} URL with no control characters")
    try:
        parts = urlsplit(text)
        _ = parts.port  # accessing it validates the port (ValueError on a bad or out-of-range one)
    except ValueError:
        raise ValueError(f"must be {kind} URL") from None
    if parts.scheme not in ("http", "https") or not parts.hostname or not _url_host_ok(parts.hostname, parts.netloc):
        raise ValueError(f"must be {kind} URL with a valid host name or IP address")
    if https_only and parts.scheme != "https":
        raise ValueError("must be an https:// URL (a push token is never sent over plain http)")
    if parts.username is not None or parts.password is not None:
        raise ValueError("must not carry a username or password")
    # A bare trailing ``?`` or ``#`` leaves ``query``/``fragment`` empty yet still breaks the URL when
    # a path is appended (``https://x?/api/...`` reads as path ``/`` with a query), so refuse the marks.
    if parts.path not in ("", "/") or parts.query or parts.fragment or "?" in text or "#" in text:
        raise ValueError("must be a host URL with no path, query or fragment")
    return text.rstrip("/")  # a base URL, so appending a path never doubles a slash


class FederationSettings(_Group):
    """Independent-site federation: off by default; a spoke pushes its metrics and logs to one hub.

    A hub lists the agents that push to it in ``observe.agents``; a spoke names its hub here. The spoke's push
    token lives in the secret ``observe-push-token``, never in settings.
    """

    role: Literal["off", "hub", "spoke"] = "off"
    hub_url: str | None = None  # a spoke's hub, reached through the hub's edge; read only when the role is spoke
    push_logs: bool = True  # a spoke also ships its logs to the hub (its own Loki keeps them too)

    @field_validator("hub_url")
    @classmethod
    def _hub_url(cls, v: str | None) -> str | None:
        return None if v is None else _base_url(v, https_only=True)


# An address without a port gets its kind's usual one. ``node``/``pve`` are the 1.x target kinds (still parsed by
# the upgrade of a 1.x host, ``observe/legacy.py``); the rest are an agent's scrape kinds. ``generic`` has no usual
# port, so its address must name one.
OBSERVE_PORTS: dict[str, int | None] = {
    "node": 9100, "pve": 8006,
    "node_exporter": 9100, "pve-exporter": 9221, "cadvisor": 8080, "generic": None, "ha": 8123, "snmp": 161,
}  # fmt: skip
_OBSERVE_LABEL = re.compile(r"[A-Za-z0-9._-]{1,63}")  # a label value that never needs quoting or escaping
_OBSERVE_PATH = re.compile(r"/[A-Za-z0-9._~/-]{0,255}")  # links/observe.py ``_BASE_PATH``, bounded
_OBSERVE_USER = re.compile(r"[A-Za-z0-9._@-]{1,64}")  # a basic-auth user name
# a PVE user id ``user@realm`` and an API token id, as pve-access-control spells them (a conservative subset)
_PVE_USER = re.compile(r"[A-Za-z0-9._-]{1,64}@[A-Za-z][A-Za-z0-9._-]{0,31}")
_PVE_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9._-]{1,63}")
_HOST_PORT = re.compile(r"(?:\[(?P<v6>[0-9A-Fa-f:.]+)\]|(?P<host>[^\[\]:/\s]+))(?::(?P<port>\d{1,5}))?")


def _observe_address(value: str, kind: str, *, allow_loopback: bool = False) -> str:
    """Validate a target address ``host[:port]`` (DNS name, IPv4, or ``[IPv6]``) and add the kind's default port.

    No scheme, path, user or space: the address is a Prometheus target (node) or the exporter's ``target``
    parameter (pve) as it stands, so anything else would either be lost or point the scrape somewhere else.
    ``allow_loopback`` lets a loopback address through for a scrape that runs on the host it names (a node
    agent's Alloy reaching its own pve-exporter); link-local, multicast and numeric spellings stay refused.
    """
    text = value.strip()
    match = _HOST_PORT.fullmatch(text)
    if match is None:
        raise ValueError("must be host or host:port (a DNS name, an IPv4 address or [an IPv6 address])")
    default = OBSERVE_PORTS[kind]
    if not match["port"] and default is None:
        raise ValueError("must name a port (host:port)")
    port = int(match["port"]) if match["port"] else default
    if not 0 < port < 65536:
        raise ValueError("the port must be 1-65535")
    if match["v6"] is not None:
        try:
            addr = ipaddress.IPv6Address(match["v6"])
        except ValueError:
            raise ValueError("the bracketed part must be an IPv6 address") from None
        if _observe_loopback(addr) and not allow_loopback:
            raise ValueError(OBSERVE_LOOPBACK)
        if _observe_link_local(addr):
            raise ValueError(OBSERVE_LINK_LOCAL)
        if _observe_multicast(addr):
            raise ValueError(OBSERVE_MULTICAST)
        return f"[{addr.compressed}]:{port}"
    host = match["host"].lower()
    try:
        v4 = ipaddress.IPv4Address(host)
    except ValueError:
        v4 = None
    if v4 is not None:
        if _observe_loopback(v4) and not allow_loopback:
            raise ValueError(OBSERVE_LOOPBACK)
        if _observe_link_local(v4):
            raise ValueError(OBSERVE_LINK_LOCAL)
        if _observe_multicast(v4):
            raise ValueError(OBSERVE_MULTICAST)
        return f"{v4}:{port}"
    if _observe_loopback(host):  # before the name rule, so ``localhost.`` gets this message too
        if not allow_loopback:
            raise ValueError(OBSERVE_LOOPBACK)
        return f"{host.rstrip('.')}:{port}"
    if _observe_numeric(host):
        labels = host.rstrip(".").split(".")
        if len(labels) == 4 and all(x.isdigit() for x in labels):  # ``010.0.0.1``: the resolver reads it as octal
            raise ValueError(OBSERVE_LEADING_ZERO)
        raise ValueError(OBSERVE_NUMERIC)
    if not _HOSTNAME.fullmatch(host):
        raise ValueError("the host must be a DNS name or an IP address")
    return f"{host}:{port}"


def _observe_loopback(host: ipaddress.IPv4Address | ipaddress.IPv6Address | str) -> bool:
    """Say whether a target host is this machine itself.

    That is a loopback or unspecified IP literal (``0.0.0.0`` and the rest of 0.0.0.0/8, ``::``), also as an
    IPv4-mapped IPv6 address, ``localhost``, a ``.localhost`` name, or the Debian names ``ip6-localhost`` /
    ``ip6-loopback``.
    """
    if isinstance(host, str):
        name = host.rstrip(".").lower()
        return name in {"localhost", "ip6-localhost", "ip6-loopback"} or name.endswith(".localhost")
    mapped = getattr(host, "ipv4_mapped", None)
    return any(x is not None and (x.is_loopback or x.is_unspecified or x in _ZERO_NET_V4)
               for x in (host, mapped))  # fmt: skip


def _observe_link_local(host: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Say whether an IP literal is link-local (169.254.0.0/16, fe80::/10), also as an IPv4-mapped IPv6 address.

    Such an address is only meaningful on one link and 169.254.169.254 is the cloud metadata service: never a
    node_exporter or a Proxmox API the hub should scrape or probe.
    """
    mapped = getattr(host, "ipv4_mapped", None)
    return any(x is not None and x.is_link_local for x in (host, mapped))


def _observe_multicast(host: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Say whether an IP literal is multicast (224.0.0.0/4, ff00::/8) or the IPv4 broadcast, also IPv4-mapped."""
    mapped = getattr(host, "ipv4_mapped", None)
    return any(x is not None and (x.is_multicast or x == _BROADCAST_V4) for x in (host, mapped))


_BROADCAST_V4 = ipaddress.IPv4Address("255.255.255.255")
_NUMERIC_LABEL = re.compile(r"[0-9]+|0x[0-9a-f]*")  # a label the C resolver reads as part of an IPv4 number


def _observe_numeric(host: str) -> bool:
    """Say whether a host that is not a dotted-quad IPv4 literal still reads as a number to the C resolver.

    ``inet_aton`` (and so glibc's ``getaddrinfo``) accepts ``2130706433``, ``0x7f000001``, ``0x7f.1``, ``127.1``
    and ``0177.0.0.1`` as 127.0.0.1, so a name check alone would let them through: a host whose every label is
    decimal or ``0x`` hex digits is refused unless it is the canonical dotted quad (checked before this).
    """
    labels = host.rstrip(".").split(".")
    return all(_NUMERIC_LABEL.fullmatch(label) for label in labels)


OBSERVE_LOOPBACK = (
    "a loopback or unspecified address (127.0.0.0/8, ::1, 0.0.0.0/8, ::, localhost) points the scrape at "
    "Prometheus's own container, not at the host; use the host's LAN address or DNS name"
)
OBSERVE_LINK_LOCAL = "a link-local address (169.254.0.0/16, fe80::/10) cannot be a target; use the host's LAN address"
OBSERVE_NUMERIC = "write an IPv4 address as four decimal numbers (such as 192.168.1.20), or use a DNS name"
OBSERVE_LEADING_ZERO = (
    "an IPv4 number with a leading zero (such as 010.0.0.1) reads as octal to the resolver; "
    "write each number without leading zeros"
)
OBSERVE_MULTICAST = (
    "a multicast or broadcast address (224.0.0.0/4, 255.255.255.255, ff00::/8) cannot be a target; "
    "use the host's LAN address"
)


def observe_address_is_v6(address: str) -> bool:
    """Return whether a validated target address is an IPv6 literal (the observe network has no IPv6 egress)."""
    return address.startswith("[")


OBSERVE_AGENTS_MAX = 100  # a hub's agent list stays bounded: one registry row, one status line each
AGENT_SCRAPES_MAX = 64  # per agent
AGENT_PROBES_MAX = 64  # per agent
INGEST_HOSTS_MAX = 16
# Retention when the setting is unset: a hub keeps the whole fleet's history longer than a site keeps its own.
# The site values are the ones the Prometheus and Loki install templates carry (15d, 336h).
RETENTION_DEFAULTS = {"metrics": 15, "logs": 14}
RETENTION_HUB_DEFAULTS = {"metrics": 90, "logs": 30}
RETENTION_DAYS_MAX = 3650


def _label_value(v: str | None) -> str | None:
    if v is not None and not _OBSERVE_LABEL.fullmatch(v):
        raise ValueError("must be 1-63 letters, digits, dots, underscores or hyphens")
    return v


def _slug(v: str) -> str:
    v = v.strip().lower()
    if not _SITE_ID.fullmatch(v):
        raise ValueError("must be 1-32 lowercase letters, digits or interior hyphens")
    return v


def _display_name(v: str | None) -> str | None:
    if v is None:
        return None
    v = v.strip()
    if not v or len(v) > 64:
        raise ValueError("must be 1-64 characters")
    if any(ch < " " or ch == "\x7f" for ch in v):
        raise ValueError("must not contain control characters")
    return v


def _unique(ids: list[str], what: str) -> None:
    if len(set(ids)) != len(ids):
        raise ValueError(f"{what}: ids must be unique")


AGENT_SCRAPE_PATHS = {"ha": "/api/prometheus", "pve-exporter": "/pve"}  # a kind's usual path when not ``/metrics``


class AgentScrape(_Group):
    """One endpoint an agent's Alloy scrapes on its own network, before it pushes the samples to the hub.

    The address rules are the 1.x target rules (``_observe_address``), except that a node agent may name its own
    host by a loopback address: the scrape runs there, not in the hub's Prometheus container. A credential (Home
    Assistant's bearer token, an SNMP community) lives in the agent's own environment file on its host, never in
    settings. The legacy labels ``hull_target``, ``hull_target_kind``, ``hull_alert``, ``host`` and ``role`` are
    stamped from ``id``, ``kind``, ``alerts``, ``host`` and ``role``, so 1.x dashboards and rules keep working.
    """

    id: str  # the ``hull_target`` label; unique within the agent
    kind: Literal["node_exporter", "pve-exporter", "cadvisor", "generic", "ha", "snmp"]
    address: str  # host[:port]; stored with the kind's usual port added (``generic`` must name one)
    name: str | None = None  # what an operator reads; plain text, never a URL
    enabled: bool = True
    host: str | None = None  # the ``host`` label; unset means the id
    role: str | None = None  # an optional ``role`` label (such as ``hypervisor``)
    alerts: bool = True  # off: the series carry ``hull_alert="off"`` and the observe rules skip them
    interval_s: int | None = Field(None, ge=15, le=3600)  # unset: the agent's default (60 s)
    scheme: Literal["http", "https"] = "http"
    tls_verify: bool = True
    metrics_path: str | None = None  # unset: the kind's usual path (``/metrics``; ``/api/prometheus`` for ha)
    auth: Literal["none", "basic", "bearer"] = "none"  # the credential comes from the agent's environment file
    auth_user: str | None = None  # the basic-auth user; the password is in the agent's environment file
    module: str | None = None  # snmp only: the exporter module (such as ``if_mib``)

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        return _slug(v)

    @field_validator("address")
    @classmethod
    def _address(cls, v: str, info: ValidationInfo) -> str:
        kind = info.data.get("kind")
        if kind is None:
            return v  # the kind failed its own validation; that error is the one reported
        return _observe_address(v, kind, allow_loopback=True)  # the agent refuses it for a site (``_check``)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        return _display_name(v)

    @field_validator("host", "role", "module")
    @classmethod
    def _label(cls, v: str | None) -> str | None:
        return _label_value(v)

    @field_validator("metrics_path")
    @classmethod
    def _path(cls, v: str | None) -> str | None:
        if v is not None and (not _OBSERVE_PATH.fullmatch(v) or "//" in v or "/../" in f"{v}/" or "/./" in f"{v}/"):
            raise ValueError("must be an absolute URL path of letters, digits and . _ ~ / -")
        return v

    @field_validator("auth_user")
    @classmethod
    def _user(cls, v: str | None) -> str | None:
        if v is not None and not _OBSERVE_USER.fullmatch(v):
            raise ValueError("must be 1-64 letters, digits or . _ @ -")
        return v

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.auth == "basic") != (self.auth_user is not None):
            raise ValueError("auth_user is needed by basic auth, and only by it")
        if self.kind == "snmp":
            if (self.scheme != "http" or not self.tls_verify or self.metrics_path is not None
                    or self.auth != "none"):
                raise ValueError("scheme, tls_verify, metrics_path and auth are not for an snmp scrape")
        elif self.module is not None:
            raise ValueError("module is for an snmp scrape")
        return self

    @property
    def path(self) -> str:
        """The metrics path the scrape requests (the kind's usual one when unset)."""
        return self.metrics_path or AGENT_SCRAPE_PATHS.get(self.kind, "/metrics")

    @property
    def loopback(self) -> bool:
        """Whether the address names the agent's own host."""
        return _address_is_loopback(self.address)


class AgentProbe(_Group):
    """One blackbox probe an agent runs from its own network: an HTTP(S) URL, a TCP ``host:port`` or an ICMP host."""

    id: str  # the ``hull_target`` label of the probe's series; unique within the agent
    module: Literal["http", "tcp", "icmp"]
    target: str  # http: an http(s) URL with no credentials; tcp: host:port; icmp: host
    name: str | None = None
    enabled: bool = True
    alerts: bool = True
    interval_s: int | None = Field(None, ge=15, le=3600)

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        return _slug(v)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        return _display_name(v)

    @field_validator("target")
    @classmethod
    def _target(cls, v: str, info: ValidationInfo) -> str:
        module = info.data.get("module")
        if module is None:
            return v
        return _probe_target(v, module)

    @property
    def loopback(self) -> bool:
        """Whether the probe names the agent's own host."""
        if self.module == "http":
            return _address_is_loopback(_url_host_port(self.target))
        return _address_is_loopback(self.target)


def _url_host_port(url: str) -> str:
    """Return ``host:port`` (``[v6]:port``) of a validated http(s) URL."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def _probe_target(value: str, module: str) -> str:
    """Validate a probe target by the same address rules as a scrape (loopback allowed; the agent decides)."""
    text = value.strip()
    if module == "tcp":
        if _HOST_PORT.fullmatch(text) is None or not _HOST_PORT.fullmatch(text)["port"]:
            raise ValueError("a tcp probe needs host:port")
        return _observe_address(text, "generic", allow_loopback=True)
    if module == "icmp":
        if _HOST_PORT.fullmatch(text) is None or _HOST_PORT.fullmatch(text)["port"]:
            raise ValueError("an icmp probe needs a host with no port")
        return _observe_address(text, "node", allow_loopback=True).rsplit(":", 1)[0]
    try:
        parts = urlsplit(text)
        _ = parts.port
    except ValueError:
        raise ValueError("must be a valid http:// or https:// URL") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("an http probe needs an http:// or https:// URL with a host")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ValueError("must not carry a username or password")
    if any(ch.isspace() or ch < " " or ch == "\x7f" for ch in text) or len(text) > 2048:
        raise ValueError("must be a URL of at most 2048 characters with no spaces or control characters")
    _observe_address(_url_host_port(text), "generic", allow_loopback=True)  # the host rules; the URL stays as given
    return text


def _address_is_loopback(address: str) -> bool:
    """Say whether a validated ``host[:port]`` (or bare host) names this machine."""
    match = _HOST_PORT.fullmatch(address)
    if match is None:
        return False
    if match["v6"] is not None:
        return _observe_loopback(ipaddress.IPv6Address(match["v6"]))
    host = match["host"]
    try:
        return _observe_loopback(ipaddress.IPv4Address(host))
    except ValueError:
        return _observe_loopback(host)


class ObserveAgent(_Group):
    """One host or site that pushes its metrics (and logs) to this hub.

    A ``node`` agent is an Alloy on a host outside StackHull (a Proxmox node: its own node metrics, the
    pve-exporter, VM exporters, SNMP devices). A ``site`` agent is another StackHull site's Alloy (the hub is a site
    agent of itself). The hub stamps ``agent`` and ``site`` on every sample from the agent's token, never from the
    agent. Its push tokens live in the ``observe_agent_tokens`` table (sha256 only), never in settings.
    """

    id: str  # the ``agent`` label; settings' site slug rules
    name: str  # what an operator reads; plain text, never a URL
    kind: Literal["node", "site"]
    site: str  # the ``site`` label every sample from this agent carries (a site agent's: its own id)
    ingest_url: str | None = None  # the hub base URL the agent pushes to, when not the hub's usual one
    expected: bool = True  # off: a silent agent is shown but never alerted on
    # set by the 1.x upgrade on an agent it created unexpected: its first accepted push turns ``expected`` on (once)
    auto_expect: bool | None = None  # optional in the API schema: an agent a client adds never needs it
    scrape: list[AgentScrape] = Field(default_factory=list)
    probes: list[AgentProbe] = Field(default_factory=list)

    @field_validator("id", "site")
    @classmethod
    def _slugs(cls, v: str) -> str:
        return _slug(v)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _display_name(v)  # type: ignore[return-value]  # never None for a str

    @field_validator("ingest_url")
    @classmethod
    def _ingest_url(cls, v: str | None) -> str | None:
        return None if v is None else _base_url(v, https_only=True)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if len(self.scrape) > AGENT_SCRAPES_MAX:
            raise ValueError(f"at most {AGENT_SCRAPES_MAX} scrapes per agent")
        if len(self.probes) > AGENT_PROBES_MAX:
            raise ValueError(f"at most {AGENT_PROBES_MAX} probes per agent")
        _unique([s.id for s in self.scrape], "agent scrapes")
        _unique([p.id for p in self.probes], "agent probes")
        # a site agent is that site: the hub finds its own agent, and the alert rules its series, by id == site
        if self.kind == "site" and self.site != self.id:
            raise ValueError(f"site agent {self.id}: its site must be its own id ({self.id})")
        # a site agent's Alloy runs in a container: a loopback address is that container, never the host
        if self.kind == "site" and (any(s.loopback for s in self.scrape) or any(p.loopback for p in self.probes)):
            raise ValueError(f"site agent {self.id}: {OBSERVE_LOOPBACK}")
        return self


class ObserveSettings(_Group):
    """The agents that push to this hub, and how long this host keeps metrics and logs.

    The retention days are unset by default: ``retention()`` then gives the role's default (a hub 90/30 days, any
    other host 15/14, the install templates' own values). Set, they win for any role.
    """

    agents: list[ObserveAgent] = Field(default_factory=list)  # only a hub reads them
    retention_metrics_days: int | None = Field(None, ge=1, le=RETENTION_DAYS_MAX)
    retention_logs_days: int | None = Field(None, ge=1, le=RETENTION_DAYS_MAX)
    agent_silent_s: int = Field(180, ge=60, le=86400)  # an expected agent quiet this long is "silent" (critical)
    ingest_hosts: list[Hostname] = Field(default_factory=list)  # host names that answer the ingest paths only

    @model_validator(mode="after")
    def _check(self) -> Self:
        if len(self.agents) > OBSERVE_AGENTS_MAX:
            raise ValueError(f"at most {OBSERVE_AGENTS_MAX} observe agents")
        _unique([a.id for a in self.agents], "observe agents")
        if len(self.ingest_hosts) > INGEST_HOSTS_MAX:
            raise ValueError(f"at most {INGEST_HOSTS_MAX} ingest hosts")
        if len(set(self.ingest_hosts)) != len(self.ingest_hosts):
            raise ValueError("ingest hosts must be unique")
        return self

    def retention(self, role: str) -> tuple[int, int]:
        """Return ``(metrics_days, logs_days)`` for a host of federation ``role``: a set value wins over the default."""
        defaults = RETENTION_HUB_DEFAULTS if role == "hub" else RETENTION_DEFAULTS
        metrics = self.retention_metrics_days if self.retention_metrics_days is not None else defaults["metrics"]
        logs = self.retention_logs_days if self.retention_logs_days is not None else defaults["logs"]
        return metrics, logs


GROUPS: dict[str, type[_Group]] = {
    "general": GeneralSettings,
    "paths": PathsSettings,
    "media": MediaSettings,
    "network": NetworkSettings,
    "edge": EdgeSettings,
    "certs": CertsSettings,
    "auth": AuthSettings,
    "updates": UpdatesSettings,
    "backups": BackupsSettings,
    "registries": RegistriesSettings,
    "dns": DnsSettings,
    "site": SiteSettings,
    "federation": FederationSettings,
    "observe": ObserveSettings,
}


class Settings(_Group):
    """All groups together."""

    general: GeneralSettings = Field(default_factory=GeneralSettings)
    paths: PathsSettings = PathsSettings()
    media: MediaSettings = MediaSettings()
    network: NetworkSettings = NetworkSettings()
    edge: EdgeSettings = EdgeSettings()
    certs: CertsSettings = CertsSettings()
    auth: AuthSettings = AuthSettings()
    updates: UpdatesSettings = UpdatesSettings()
    backups: BackupsSettings = BackupsSettings()
    registries: RegistriesSettings = RegistriesSettings()
    dns: DnsSettings = DnsSettings()
    site: SiteSettings = SiteSettings()
    federation: FederationSettings = FederationSettings()
    observe: ObserveSettings = ObserveSettings()


CAPS: dict[str, dict[str, int]] = {"auth": AUTH_CAPS}


_OBSERVE_DROPPED: set[str] = set()  # the agent ids a load already warned about
_HUB_URL_DROPPED: set[str] = set()  # whether a load already warned about the stored hub URL


def _loadable_federation(values: dict[str, Any]) -> dict[str, Any]:
    """Drop, on load only, a stored ``hub_url`` the current rules refuse; a write still validates strictly.

    A hub URL stored before a rule tightened would otherwise make every settings load fail. The spoke then has no
    hub (the doctor says so) until the operator sets it again. The log line never carries the value.
    """
    url = values.get("hub_url")
    if url is None:
        return values
    try:
        if not isinstance(url, str):
            raise ValueError("not a string")
        _base_url(url, https_only=True)
    except ValueError:
        if "hub_url" not in _HUB_URL_DROPPED:  # settings load on every access: say it once per process
            _HUB_URL_DROPPED.add("hub_url")
            log.warning("settings group federation: dropping the stored hub_url: the current rules refuse it; "
                        "set it again")  # fmt: skip
        return {**values, "hub_url": None}
    return values


def _loadable_observe(values: dict[str, Any]) -> dict[str, Any]:
    """Drop, on load only, each stored observe agent the current rules refuse, and keep the rest.

    A stored agent a later release's rules refuse would otherwise make the whole group, and so every settings
    load, fail. A dropped agent is gone from the loaded settings (its pushes are refused until it is added again);
    a write still validates strictly. The log line names the agent id only.
    """
    agents = values.get("agents")
    if not isinstance(agents, list):
        return values
    kept = []
    for agent in agents:
        try:
            ObserveAgent.model_validate(agent)
        except ValidationError:
            agent_id = str(agent.get("id") if isinstance(agent, dict) else None)[:32]
            if agent_id not in _OBSERVE_DROPPED:  # settings load on every access: say it once per process
                _OBSERVE_DROPPED.add(agent_id)
                log.warning("settings group observe: dropping stored agent %r: the current agent rules refuse it; "
                            "add it again", agent_id)  # fmt: skip
            continue
        kept.append(agent)
    return {**values, "agents": kept}


def over_caps(db: Database, group: str = "auth") -> list[str]:
    """Return the stored keys of ``group`` above their cap (``get`` clamps them; doctor warns)."""
    row = db.connection().execute("SELECT value_json FROM settings WHERE key = ?", (group,)).fetchone()
    stored = json.loads(row["value_json"]) if row else {}
    caps = CAPS.get(group, {})
    return sorted(k for k, cap in caps.items() if isinstance(stored.get(k), int) and stored[k] > cap)


def _stored_fields(group: _Group) -> dict[str, Any]:
    return {k: getattr(group, k) for k in type(group).model_fields}


class SettingsStore:
    """Reads and writes settings groups in the ``settings`` table."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self._listeners: list[Callable[[str, list[str], str], None]] = []

    def add_listener(self, fn: Callable[[str, list[str], str], None]) -> None:
        """Call ``fn(group, changed_keys, actor)`` after an update commits and changed a key.

        An update inside an outer transaction notifies once that outer transaction commits (never when it rolls
        back). Listeners run in the writing process only and must be fast; an exception is logged and
        swallowed, so the write still succeeds. Nothing may rely on the hook alone.
        """
        self._listeners.append(fn)

    def remove_listener(self, fn: Callable[[str, list[str], str], None]) -> None:
        """Stop calling ``fn`` (an equal bound method counts); nothing happens when it is not registered."""
        with contextlib.suppress(ValueError):
            self._listeners.remove(fn)

    def get(self, group: str) -> Any:
        """Load one group; a missing row means defaults, unknown stored keys are dropped."""
        model = GROUPS[group]
        row = self.db.connection().execute(
            "SELECT value_json FROM settings WHERE key = ?", (group,)
        ).fetchone()
        if row is None:
            return model()
        stored = json.loads(row["value_json"])
        unknown = sorted(set(stored) - set(model.model_fields))
        if unknown:
            log.warning("settings group %s: ignoring unknown stored keys %s", group, unknown)
        values = {k: v for k, v in stored.items() if k in model.model_fields}
        for k, cap in CAPS.get(group, {}).items():  # an old value above a cap: clamp, never crash
            if isinstance(values.get(k), int) and values[k] > cap:
                log.warning("settings group %s: %s is above its cap; using %s", group, k, cap)
                values[k] = cap
        if group == "observe":
            values = _loadable_observe(values)
        elif group == "federation":
            values = _loadable_federation(values)
        return model.model_validate(values)

    def load(self) -> Settings:
        """Load every group."""
        return Settings(**{name: self.get(name) for name in GROUPS})

    def merged(self, group: str, patch: dict[str, Any]) -> tuple[Any, Any, dict[str, Any]]:
        """Return ``(current, new, patch)`` for a group update without writing anything.

        ``current`` is the stored group, ``new`` the validated group with ``patch`` merged in, and ``patch`` as
        applied (a chosen domain also ends "no domain for now"). Raises ``ValidationError``.
        """
        model = GROUPS[group]
        if group == "edge" and patch.get("domain") and "domain_skipped" not in patch:
            patch = {**patch, "domain_skipped": False}  # choosing a domain ends "no domain for now"
        current = self.get(group)
        new = model.model_validate({**_stored_fields(current), **patch})  # extra="forbid" rejects unknown keys
        return current, new, patch

    def update(self, group: str, patch: dict[str, Any] | Callable[[Any], dict[str, Any]], *, actor: str) -> Any:
        """Merge ``patch`` into a group, validate it whole, persist, and log the keys.

        ``patch`` may be a function of the stored group that returns the patch: it is called inside the write
        transaction, so a read-modify-write (add one list entry) never loses a concurrent writer's change.
        """
        model = GROUPS[group]
        changed: list[str] = []

        def notify() -> None:  # after the outermost COMMIT: a listener never sees a write that may still roll back
            for fn in list(self._listeners):
                try:
                    fn(group, changed, actor)
                except Exception:
                    log.exception("settings listener failed for group %s", group)

        with self.db.transaction(after_commit=lambda: notify() if changed else None) as conn:
            if callable(patch):
                patch = patch(self.get(group))
            current, new, patch = self.merged(group, patch)
            changed[:] = sorted(k for k in patch if getattr(new, k) != getattr(current, k, None))
            payload = new.model_dump(
                mode="json", exclude=set(model.model_computed_fields)
            )
            conn.execute(
                "INSERT INTO settings(key, value_json, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, "
                "updated_at=excluded.updated_at",
                (group, json.dumps(payload, sort_keys=True), now_iso()),
            )
            activity.record(
                self.db, actor=actor, action="settings.update", target=group,
                detail={"changed": list(changed)},  # keys only, never values
            )
        return new
