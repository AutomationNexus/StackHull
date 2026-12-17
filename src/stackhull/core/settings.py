"""Typed settings, persisted as one ``settings`` row per group."""

from __future__ import annotations

import ipaddress
import json
import logging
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
    if not _HOSTNAME.match(value.lower()):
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


class PathsSettings(_Group):
    """Where config and data live, and what kind of mount each declared path needs.

    ``mounts`` is keyed by the path field it describes. A path with no entry is ``managed``: the
    product creates it and owns it, exactly as before. Declaring an identity never changes how the
    path itself is stored; it only states what the mount table must show for it.
    """

    config_root: AbsPath = "/srv/stackhull/config"
    data_root: AbsPath = "/srv/stackhull/data"
    backup_target: AbsPath | None = None
    mounts: dict[str, MountRequirement] = {}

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


FEDERATION_SITES_MAX = 50  # a hub's fleet list stays bounded: one fetch each per view


def _federation_target(value: str) -> str:
    """Validate a spoke's base URL: http(s), a host, an optional port, and nothing else.

    The fleet fetch appends ``/api/federation/metrics`` itself, so a path, query, fragment or
    embedded credentials would either be lost or send the bearer somewhere else; refuse them here.
    """
    text = value.strip()
    try:
        parts = urlsplit(text)
        _ = parts.port  # accessing it validates the port (ValueError on a bad or out-of-range one)
    except ValueError:
        raise ValueError("must be a valid http:// or https:// URL") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("must be an http:// or https:// URL with a host")
    if parts.username is not None or parts.password is not None:
        raise ValueError("must not carry a username or password")
    # A bare trailing ``?`` or ``#`` leaves ``query``/``fragment`` empty yet still breaks the URL when
    # a path is appended (``https://x?/api/...`` reads as path ``/`` with a query), so refuse the marks.
    if parts.path not in ("", "/") or parts.query or parts.fragment or "?" in text or "#" in text:
        raise ValueError("must be a host URL with no path, query or fragment")
    return text.rstrip("/")  # a base URL, so appending the metrics path never doubles a slash


class FederationSite(_Group):
    """One site a hub polls; its token lives in ``secrets/federation-<id>``, never in settings."""

    id: str  # the slug the spoke reports in ``site_info``, and the token name's suffix
    name: str  # what an operator reads in the fleet view; plain text, never a URL
    target: str  # the spoke's base URL, reached through its own edge
    enabled: bool = True

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        v = v.strip().lower()
        if not _SITE_ID.fullmatch(v):
            raise ValueError("must be 1-32 lowercase letters, digits or interior hyphens")
        return v

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v or len(v) > 64:
            raise ValueError("must be 1-64 characters")
        if any(ch < " " or ch == "\x7f" for ch in v):
            raise ValueError("must not contain control characters")
        return v

    @field_validator("target")
    @classmethod
    def _target(cls, v: str) -> str:
        return _federation_target(v)


class FederationSettings(_Group):
    """Independent-site federation: off by default, a hub lists the spokes it polls, a spoke serves one token."""

    role: Literal["off", "hub", "spoke"] = "off"
    sites: list[FederationSite] = Field(default_factory=list)  # only a hub has sites
    scrape_interval_s: int = Field(60, ge=15, le=3600)  # a stale reading is 3x this old

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.role != "hub" and self.sites:
            raise ValueError("only a hub lists federation sites")
        if len(self.sites) > FEDERATION_SITES_MAX:
            raise ValueError(f"at most {FEDERATION_SITES_MAX} federation sites")
        ids = [site.id for site in self.sites]
        if len(set(ids)) != len(ids):
            raise ValueError("federation sites: ids must be unique")
        return self


OBSERVE_TARGETS_MAX = 100  # one scrape file each; Prometheus restarts when one changes
OBSERVE_PORTS = {"node": 9100, "pve": 8006}  # a target address without a port: node_exporter's, the PVE API's
_OBSERVE_LABEL = re.compile(r"[A-Za-z0-9._-]{1,63}")  # a label value that never needs quoting or escaping
_OBSERVE_PATH = re.compile(r"/[A-Za-z0-9._~/-]{0,255}")  # links/observe.py ``_BASE_PATH``, bounded
_OBSERVE_USER = re.compile(r"[A-Za-z0-9._@-]{1,64}")  # a basic-auth user name
# a PVE user id ``user@realm`` and an API token id, as pve-access-control spells them (a conservative subset)
_PVE_USER = re.compile(r"[A-Za-z0-9._-]{1,64}@[A-Za-z][A-Za-z0-9._-]{0,31}")
_PVE_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9._-]{1,63}")
_HOST_PORT = re.compile(r"(?:\[(?P<v6>[0-9A-Fa-f:.]+)\]|(?P<host>[^\[\]:/\s]+))(?::(?P<port>\d{1,5}))?")


def _observe_address(value: str, kind: str) -> str:
    """Validate a target address ``host[:port]`` (DNS name, IPv4, or ``[IPv6]``) and add the kind's default port.

    No scheme, path, user or space: the address is a Prometheus target (node) or the exporter's ``target``
    parameter (pve) as it stands, so anything else would either be lost or point the scrape somewhere else.
    """
    text = value.strip()
    match = _HOST_PORT.fullmatch(text)
    if match is None:
        raise ValueError("must be host or host:port (a DNS name, an IPv4 address or [an IPv6 address])")
    port = int(match["port"]) if match["port"] else OBSERVE_PORTS[kind]
    if not 0 < port < 65536:
        raise ValueError("the port must be 1-65535")
    if match["v6"] is not None:
        try:
            addr = ipaddress.IPv6Address(match["v6"])
        except ValueError:
            raise ValueError("the bracketed part must be an IPv6 address") from None
        if _observe_loopback(addr):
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
        if _observe_loopback(v4):
            raise ValueError(OBSERVE_LOOPBACK)
        if _observe_link_local(v4):
            raise ValueError(OBSERVE_LINK_LOCAL)
        if _observe_multicast(v4):
            raise ValueError(OBSERVE_MULTICAST)
        return f"{v4}:{port}"
    if _observe_loopback(host):  # before the name rule, so ``localhost.`` gets this message too
        raise ValueError(OBSERVE_LOOPBACK)
    if _observe_numeric(host):
        labels = host.rstrip(".").split(".")
        if len(labels) == 4 and all(x.isdigit() for x in labels):  # ``010.0.0.1``: the resolver reads it as octal
            raise ValueError(OBSERVE_LEADING_ZERO)
        raise ValueError(OBSERVE_NUMERIC)
    if not _HOSTNAME.match(host):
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


OBSERVE_CLEAR_CREDENTIAL = "sends its credential over plain HTTP, readable on the network; prefer scheme https"

OBSERVE_SECRET_PREFIX = "observe-target-"  # a target's credential is the secret ``observe-target-<id>``


def observe_secret_name(target_id: str) -> str:
    """Return the secret store name of an observe target's credential."""
    return f"{OBSERVE_SECRET_PREFIX}{target_id}"


class ObserveTarget(_Group):
    """One host the Observe stack's Prometheus scrapes: a ``node`` exporter or a Proxmox VE API (``pve``).

    The model is flat; the ``kind`` decides which fields apply and the validator refuses the other kind's
    fields at anything but their defaults. Its credential (a basic-auth password, a bearer token or the PVE API
    token value) lives in ``secrets/observe-target-<id>``, never in settings.
    """

    id: str  # the slug of the scrape job, file names and secret name; settings' site slug rules
    kind: Literal["node", "pve"]
    address: str  # host[:port]; stored with the kind's default port added
    name: str | None = None  # what an operator reads; plain text, never a URL
    enabled: bool = True
    host: str | None = None  # the ``host`` label; unset means the id
    role: str | None = None  # an optional ``role`` label (such as ``hypervisor``)
    site: str | None = None  # an optional ``site`` label
    interval_s: int | None = Field(None, ge=15, le=3600)  # unset: the group's ``scrape_interval_s``
    alerts: bool = True  # off: the target's series carry ``hull_alert="off"`` and the observe rules skip them
    # node only
    scheme: Literal["http", "https"] = "http"
    tls_verify: bool = True
    metrics_path: str = "/metrics"  # a reverse proxy may need ``/node/<host>/metrics``
    auth: Literal["none", "basic", "bearer"] = "none"
    auth_user: str | None = None  # the basic-auth user; the password is the secret
    # pve only
    pve_user: str | None = None  # ``user@realm`` of the API token
    pve_key_name: str | None = None  # the API token id ("Token ID" in Proxmox); its value is the secret. Not
    # called pve_token_name: response models keep "token" out of field names (tests/unit/test_api_models.py).
    verify_ssl: bool = True

    @field_validator("address")
    @classmethod
    def _address(cls, v: str, info: ValidationInfo) -> str:
        kind = info.data.get("kind")
        if kind is None:
            return v  # the kind failed its own validation; that error is the one reported
        return _observe_address(v, kind)

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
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

    @field_validator("host", "role", "site")
    @classmethod
    def _label(cls, v: str | None) -> str | None:
        if v is not None and not _OBSERVE_LABEL.fullmatch(v):
            raise ValueError("must be 1-63 letters, digits, dots, underscores or hyphens")
        return v

    @field_validator("metrics_path")
    @classmethod
    def _path(cls, v: str) -> str:
        if not _OBSERVE_PATH.fullmatch(v) or "//" in v or "/../" in f"{v}/" or "/./" in f"{v}/":
            raise ValueError("must be an absolute URL path of letters, digits and . _ ~ / -")
        return v

    @field_validator("auth_user")
    @classmethod
    def _user(cls, v: str | None) -> str | None:
        if v is not None and not _OBSERVE_USER.fullmatch(v):
            raise ValueError("must be 1-64 letters, digits or . _ @ -")
        return v

    @field_validator("pve_user")
    @classmethod
    def _pve_user(cls, v: str | None) -> str | None:
        if v is not None and not _PVE_USER.fullmatch(v):
            raise ValueError("must be a PVE user id such as monitor@pve")
        return v

    @field_validator("pve_key_name")
    @classmethod
    def _pve_token(cls, v: str | None) -> str | None:
        if v is not None and not _PVE_TOKEN.fullmatch(v):
            raise ValueError("must be a PVE API token id: a letter, then letters, digits or . _ -")
        return v

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.kind == "node":
            if self.pve_user is not None or self.pve_key_name is not None or not self.verify_ssl:
                raise ValueError("pve_user, pve_key_name and verify_ssl are for a pve target")
            if (self.auth == "basic") != (self.auth_user is not None):
                raise ValueError("auth_user is needed by basic auth, and only by it")
        else:
            if (self.scheme != "http" or not self.tls_verify or self.metrics_path != "/metrics"
                    or self.auth != "none" or self.auth_user is not None):
                raise ValueError("scheme, tls_verify, metrics_path, auth and auth_user are for a node target")
            if self.pve_user is None or self.pve_key_name is None:
                raise ValueError("a pve target needs pve_user and pve_key_name")
        return self

    @property
    def needs_secret(self) -> bool:
        """Whether the target is scraped with a credential (``secrets/observe-target-<id>``)."""
        return self.kind == "pve" or self.auth != "none"

    @property
    def credential_over_http(self) -> bool:
        """Whether a ``node`` target sends its basic or bearer credential over plain HTTP (allowed, but warned about)."""
        return self.kind == "node" and self.scheme == "http" and self.auth != "none"


class ObserveSettings(_Group):
    """Hosts outside StackHull that the Observe stack's Prometheus scrapes (empty by default)."""

    targets: list[ObserveTarget] = Field(default_factory=list)
    scrape_interval_s: int = Field(60, ge=15, le=3600)  # a target's own ``interval_s`` wins

    @model_validator(mode="after")
    def _check(self) -> Self:
        if len(self.targets) > OBSERVE_TARGETS_MAX:
            raise ValueError(f"at most {OBSERVE_TARGETS_MAX} observe targets")
        ids = [t.id for t in self.targets]
        if len(set(ids)) != len(ids):
            raise ValueError("observe targets: ids must be unique")
        return self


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


_OBSERVE_DROPPED: set[str] = set()  # the target ids a load already warned about


def _loadable_observe(values: dict[str, Any]) -> dict[str, Any]:
    """Drop, on load only, each stored observe target the current rules refuse, and keep the rest.

    An address an older release accepted (a link-local or ``0.0.0.0/8`` address, an IPv4 number not written as a
    dotted quad) would otherwise make the whole group, and so every settings load, fail. A dropped target is gone
    from the loaded settings: the next links sync removes its scrape and credential files like a removed target's,
    and a target added again under its id never inherits its stored credential (the settings write drops it). A
    write still validates strictly. The log line names the target id only.
    """
    targets = values.get("targets")
    if not isinstance(targets, list):
        return values
    kept = []
    for target in targets:
        try:
            ObserveTarget.model_validate(target)
        except ValidationError:
            target_id = str(target.get("id") if isinstance(target, dict) else None)[:32]
            if target_id not in _OBSERVE_DROPPED:  # settings load on every access: say it once per process
                _OBSERVE_DROPPED.add(target_id)
                log.warning("settings group observe: dropping stored target %r: the current target rules refuse "
                            "it; add it again with a LAN address or DNS name", target_id)  # fmt: skip
            continue
        kept.append(target)
    return {**values, "targets": kept}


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

        Listeners run in the writing process only and must be fast; an exception is logged and
        swallowed, so the write still succeeds. Nothing may rely on the hook alone.
        """
        self._listeners.append(fn)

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

    def update(self, group: str, patch: dict[str, Any], *, actor: str) -> Any:
        """Merge ``patch`` into a group, validate it whole, persist, and log the keys."""
        model = GROUPS[group]
        with self.db.transaction() as conn:
            current, new, patch = self.merged(group, patch)
            changed = sorted(k for k in patch if getattr(new, k) != getattr(current, k, None))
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
                detail={"changed": changed},  # keys only, never values
            )
        if changed:
            for fn in list(self._listeners):
                try:
                    fn(group, changed, actor)
                except Exception:
                    log.exception("settings listener failed for group %s", group)
        return new
