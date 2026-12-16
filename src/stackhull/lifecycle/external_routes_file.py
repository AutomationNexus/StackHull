"""External routes in bulk: parse a routes file, plan it against the stored routes, apply it, export.

Two formats are read (``parse``):

- the StackHull routes file, which ``export`` writes: ``version: 1`` and
  ``routes: [{host, backend_url, tls_verify?, auth?, enabled?}]``;
- a Traefik dynamic configuration in YAML (``http.routers`` / ``services`` / ``serversTransports``).
  Only a router whose rule is a single ``Host()`` on a one-server load balancer maps to a route;
  middlewares, paths, TLS options and every other Traefik feature are reported, never carried.
  A route from a Traefik file gets the StackHull login (``auth: sso``).

The file is untrusted input: a safe YAML loader only, at most ``MAX_BYTES`` of text and
``MAX_ROUTES`` routes, no YAML aliases, a bounded nesting depth, no TOML, and ``{{ env }}``
templates are never expanded (such a route is skipped with the reason). Every field goes through
the same validation as a route added by hand (``lifecycle.external_routes``), so nothing in a file
reaches Traefik raw.

``plan`` tags each candidate ``create``, ``update``, ``unchanged``, ``skip`` or ``conflict``;
``apply`` re-plans (a preview is never trusted), writes the selected rows one by one, queues one
edge apply and records one summary activity entry when anything was applied or failed. A backend
URL never goes into activity or logs.

The Traefik router mapping (``_router`` and its helpers) is shared with the v1 migration
(``migrate.v1_file_routes``), which keeps its own host rule, its static-config checks and
``auth: none``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

import yaml

from stackhull.core import activity
from stackhull.core.jobs import ACTORS
from stackhull.lifecycle.external_routes import (
    ExternalRouteError,
    RouteConflict,
    RouteNotFound,
    _check_auth,
    _held_by_group,
    create_route,
    get_route,
    host_owners,
    list_routes,
    update_route,
    validate_backend,
    validate_host,
)

log = logging.getLogger(__name__)

FORMAT_VERSION = 1
MAX_BYTES = 256 * 1024
MAX_ROUTES = 500
MAX_DEPTH = 32  # YAML nesting; a Traefik dynamic file needs about 8
CREATE, UPDATE, UNCHANGED, SKIP, CONFLICT = "create", "update", "unchanged", "skip", "conflict"
STATUSES = (CREATE, UPDATE, UNCHANGED, SKIP, CONFLICT)
ON_EXISTING = ("skip", "update")
IMPORTED = "edge.external_route.imported"

# -- the Traefik router mapping (shared with migrate.v1_file_routes) -----------------------------

_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
_ENV_TMPL = re.compile(r"\{\{-?\s*env\s+\"([A-Za-z_][A-Za-z0-9_]*)\"\s*-?\}\}")
_UNKNOWN = "__hull_unknown_env_{}__"
_UNKNOWN_RE = re.compile(r"__hull_unknown_env_([A-Za-z0-9_]+)__")
_HOST_RULE = re.compile(r"\s*Host\(\s*`([^`]+)`\s*\)\s*")
_LB_KEYS = {"servers", "serversTransport"}

HostMap = Callable[[str, str | None], tuple[str | None, str | None]]


def _expand(text: str, env: dict[str, str]) -> str:
    """Replace each ``{{ env "NAME" }}`` with its value from ``env``, else with an unknown-variable marker."""
    return _ENV_TMPL.sub(lambda m: env.get(m.group(1), _UNKNOWN.format(m.group(1))), text)


def _merge(into: dict[str, Any], bad: set[str], name: str, value: Any) -> None:
    if name in into and into[name] != value:
        bad.add(name)
    into.setdefault(name, value)


def _ref(name: Any) -> tuple[str | None, str | None]:
    """``(name, problem)`` for a service or transport reference; only the file provider resolves."""
    if not isinstance(name, str) or not name:
        return None, "missing"
    base, at, prov = name.partition("@")
    return (base, None) if not at or prov == "file" else (None, f"from the {_shown(prov)} provider")


def _clipped(value: Any) -> str:
    """Return a name from the file, shortened with ``_shown``'s limit, for a reason."""
    return _shown(value if isinstance(value, str) else str(value))


def _transport_insecure(name: Any, transports: dict[str, Any], bad: set[str]) -> tuple[bool, str | None]:
    if name is None:
        return False, None
    t, why = _ref(name)
    if t is None:
        return False, f"serversTransport {_clipped(name)} is {why}"
    if t in bad:
        return False, f"serversTransport {_shown(t)} is defined differently in two files"
    spec = transports.get(t)
    if spec is None:
        return False, f"serversTransport {_shown(t)} is not defined"
    if not isinstance(spec, dict) or set(spec) - {"insecureSkipVerify"} or not isinstance(spec.get("insecureSkipVerify", False), bool):
        return False, f"serversTransport {_shown(t)} has settings StackHull does not carry"
    return bool(spec.get("insecureSkipVerify")), None


def _v1_host(fqdn: str, domain: str | None) -> tuple[str | None, str | None]:
    """Map a host by the migration's rule: one label under the v1 domain, nothing else."""
    host = None
    if domain and fqdn.endswith("." + domain.lower()):
        host = fqdn[: -len(domain) - 1]
    if host is None or not _LABEL.fullmatch(host):
        return None, "host is not one label under the v1 domain"
    return host, None


def _router(r: Any, domain: str | None, services: dict[str, Any], bad_services: set[str],
            transports: dict[str, Any], bad_transports: set[str], *, ep_reason: str | None = None,
            resolvers: frozenset[str] | set[str] = frozenset(), ignore_resolver: bool = False,
            any_entrypoint: bool = False,
            map_host: HostMap = _v1_host) -> tuple[str | None, str | None, bool | None, str | None]:  # fmt: skip
    """Return ``(host label, backend URL, tls verify, reason)``; ``reason`` is ``None`` when mappable.

    The defaults are the v1 migration's rules. ``ep_reason`` blocks every router (entry-point
    middlewares or TLS options); ``resolvers`` are the cert resolvers the static config declares.
    A file import passes ``ignore_resolver`` (StackHull issues its own certificates),
    ``any_entrypoint`` (the entry point names are another Traefik's) and its own ``map_host``.
    """
    if not isinstance(r, dict):
        return None, None, None, "not a router mapping"
    rule = str(r.get("rule") or "")
    if (m := _UNKNOWN_RE.search(rule)) is not None:
        return None, None, None, _unknown_env(m.group(1))
    hm = _HOST_RULE.fullmatch(rule)
    if hm is None:
        return None, None, None, "rule is not a single Host()"
    host, why = map_host(hm.group(1).strip().lower(), domain)
    if why is not None or host is None:
        return None, None, None, why or "no host"
    eps = r.get("entryPoints")
    if not any_entrypoint and eps is not None and "websecure" not in (eps if isinstance(eps, list) else [eps]):
        return host, None, None, "not on the websecure entrypoint"
    if ep_reason:
        return host, None, None, ep_reason
    if r.get("middlewares"):
        return host, None, None, "uses middlewares"
    tls = r.get("tls")
    if isinstance(tls, dict):
        if tls.get("options"):
            return host, None, None, "custom TLS options"
        if not ignore_resolver and tls.get("certResolver") and str(tls["certResolver"]).lower() not in resolvers:
            return host, None, None, "custom certResolver"
    sname, why = _ref(r.get("service"))
    if sname is None:
        return host, None, None, f"service is {why}"
    if sname in bad_services:
        return host, None, None, f"service {_shown(sname)} is defined differently in two files"
    svc = services.get(sname)
    if svc is None:
        return host, None, None, f"service {_shown(sname)} is not defined"
    lb = svc.get("loadBalancer") if isinstance(svc, dict) else None
    if not isinstance(lb, dict):
        return host, None, None, "weighted, mirroring or failover service"
    extra = sorted(set(lb) - _LB_KEYS - ({"passHostHeader"} if lb.get("passHostHeader") is True else set()))
    if extra:
        return host, None, None, f"load balancer settings StackHull does not carry: {', '.join(extra)}"
    servers = lb.get("servers")
    if not isinstance(servers, list) or len(servers) != 1 or not isinstance(servers[0], dict):
        return host, None, None, "the service needs exactly one server"
    raw = str(servers[0].get("url") or "")
    if (m := _UNKNOWN_RE.search(raw)) is not None:
        return host, None, None, _unknown_env(m.group(1))
    try:
        url = validate_backend(raw)
    except ExternalRouteError as exc:
        return host, None, None, f"backend: {exc}"
    insecure, why = _transport_insecure(lb.get("serversTransport"), transports, bad_transports)
    if why:
        return host, url, None, why
    return host, url, not insecure, None


@dataclass
class _Docs:
    """What a set of Traefik dynamic documents declares, merged across the documents."""

    services: dict[str, Any] = field(default_factory=dict)
    bad_services: set[str] = field(default_factory=set)  # defined differently in two documents
    transports: dict[str, Any] = field(default_factory=dict)
    bad_transports: set[str] = field(default_factory=set)
    routers: list[tuple[str, str, Any]] = field(default_factory=list)  # (document, router name, router)
    others: list[tuple[str, str, str]] = field(default_factory=list)  # (document, router name, "TCP"/"UDP")


def _collect(docs: Iterable[tuple[str, dict[str, Any]]]) -> _Docs:
    """Merge the HTTP services and transports of ``docs`` and list their HTTP, TCP and UDP routers."""
    out = _Docs()
    for name, doc in docs:
        http = doc.get("http") if isinstance(doc.get("http"), dict) else {}
        for k, v in (http.get("services") or {}).items() if isinstance(http.get("services"), dict) else ():
            _merge(out.services, out.bad_services, str(k), v)
        for k, v in (http.get("serversTransports") or {}).items() if isinstance(http.get("serversTransports"), dict) else ():
            _merge(out.transports, out.bad_transports, str(k), v)
        rs = http.get("routers")
        out.routers += [(name, str(k), v) for k, v in rs.items()] if isinstance(rs, dict) else []
        for proto in ("tcp", "udp"):
            sect = doc.get(proto) if isinstance(doc.get(proto), dict) else {}
            for k in sect.get("routers") or {} if isinstance(sect.get("routers"), dict) else ():
                out.others.append((name, str(k), proto.upper()))
    return out


# -- parse ----------------------------------------------------------------------------------------


class RoutesFileError(ValueError):
    """The file as a whole cannot be read (size, syntax, format); no route from it is used."""


@dataclass(frozen=True)
class Candidate:
    """One route a file asks for; ``reason`` is ``None`` when it can be imported.

    ``host`` is the label when the file's host maps to one, else the host as written (or ``""``).
    ``backend_url`` is the normalised URL, ``None`` when it does not validate or was not read.
    ``ref`` says where in the file the route came from (``routes[3]``, ``router nas``).
    """

    host: str
    backend_url: str | None
    tls_verify: bool
    auth: str
    enabled: bool
    reason: str | None
    ref: str = ""

    @property
    def no_login(self) -> bool:
        """Say whether the route would be reachable without the StackHull login."""
        return self.auth == "none"


def _map_host(raw: str, domain: str | None) -> tuple[str | None, str | None]:
    """Map a host to its label: one label under ``domain``, or a bare label; else ``(None, reason)``."""
    h = raw.strip().lower().rstrip(".")
    d = (domain or "").strip().lower().rstrip(".")
    if "." in h:
        if not d:
            return None, "set the domain first"
        if not h.endswith("." + d) or "." in h[: -len(d) - 1]:
            return None, f"host is not one label under {d}"
        h = h[: -len(d) - 1]
    try:
        return validate_host(h), None
    except ExternalRouteError as exc:
        return None, f"host is not one label under {d}" if d else str(exc)


ENV_NAME_SHOWN = 64  # an env template's name echoed in a skip reason is clipped to this many characters


def _unknown_env(name: str) -> str:
    """Return the skip reason for an env template the import does not expand; a long name is clipped."""
    shown = name if len(name) <= ENV_NAME_SHOWN else name[:ENV_NAME_SHOWN] + "\u2026"
    return f"unknown env var {shown}"


def _template_reason(why: str | None) -> str | None:
    if why and (m := re.fullmatch(r"(?:backend: )?unknown env var (\S+)", why)):
        return f"uses the env template {m.group(1)}, which is not expanded"
    return why


def _shown(value: Any) -> str:
    """Return the host as written, shortened, for a row that is skipped."""
    return value.strip()[:253] if isinstance(value, str) else ""


_TOML_HEADER_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.\"'- ")
_TOML_KEY_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.\"-")


def _toml_header(line: str) -> bool:
    """Return whether the line is a bare ``[table]`` or ``[[array]]`` header (linear scan)."""
    if line.startswith("[["):
        inner = line[2:-2] if line.endswith("]]") else None
    elif line.startswith("["):
        inner = line[1:-1] if line.endswith("]") else None
    else:
        inner = None
    return bool(inner) and all(c in _TOML_HEADER_CHARS for c in inner)


def _toml_assignment(line: str) -> bool:
    """Return whether the line starts a ``key =`` assignment (linear scan)."""
    key, eq, _ = line.partition("=")
    key = key.rstrip()
    return bool(eq) and bool(key) and all(c in _TOML_KEY_CHARS for c in key)


def _refuse_toml(text: str) -> None:
    first = next((ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")), "")
    if _toml_header(first) or _toml_assignment(first):
        raise RoutesFileError("TOML is not accepted; convert the file to YAML")


_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)  # libyaml when PyYAML has it: about 7x faster


def _construct(text: str) -> Any:
    """Build the one document with the safe loader (what ``yaml.safe_load`` does, on libyaml when available)."""
    loader = _SAFE_LOADER(text)
    try:
        return loader.get_single_data()
    except yaml.YAMLError:
        raise
    except ValueError:  # a scalar the constructor cannot build, such as an integer past Python's digit limit
        raise RoutesFileError("the file holds a value that cannot be read") from None
    finally:
        loader.dispose()


def _load(text: str) -> Any:
    """Safe-load the text behind an event pass that refuses aliases and deep nesting before anything is built.

    Both passes use libyaml's safe loader when it is available. The pass stays a separate stream of events: the
    composer recurses, so the depth must be bounded before a node tree is built, not checked on one.
    """
    try:
        depth = 0
        documents = 0
        for ev in yaml.parse(text, Loader=_SAFE_LOADER):
            if isinstance(ev, yaml.AliasEvent):
                raise RoutesFileError("YAML aliases (*name) are not accepted; write the values out")
            if isinstance(ev, yaml.DocumentStartEvent):
                documents += 1
                if documents > 1:
                    raise RoutesFileError("the file must be one YAML document")
            if isinstance(ev, (yaml.MappingStartEvent, yaml.SequenceStartEvent)):
                depth += 1
                if depth > MAX_DEPTH:
                    raise RoutesFileError(f"the YAML is nested deeper than {MAX_DEPTH} levels")
            elif isinstance(ev, (yaml.MappingEndEvent, yaml.SequenceEndEvent)):
                depth -= 1
        return _construct(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark is not None else ""
        raise RoutesFileError(f"the file is not valid YAML{where}") from None
    except UnicodeError:  # a lone surrogate: libyaml encodes the text first, the pure-Python reader refuses it
        raise RoutesFileError("the file is not valid UTF-8 text") from None


def _finish(ref: str, host: str | None, shown: str, url: str | None, tls_verify: Any, auth: Any,
            enabled: Any, why: str | None) -> Candidate:  # fmt: skip
    """Build a candidate; every field of an importable one goes through the route validators."""
    if why is None:
        try:
            host = validate_host(host)
            url = validate_backend(url)
            auth = _check_auth(auth)
        except ExternalRouteError as exc:
            why = f"backend: {exc}" if exc.field == "backend_url" else str(exc)
    if why is None and not isinstance(tls_verify, bool):
        why = "tls_verify must be true or false"
    if why is None and not isinstance(enabled, bool):
        why = "enabled must be true or false"
    return Candidate(host or shown, url, tls_verify if isinstance(tls_verify, bool) else True,
                     auth if auth in ("sso", "none") else "sso", enabled if isinstance(enabled, bool) else True,
                     _template_reason(why), ref)  # fmt: skip


_ROUTE_KEYS = ("host", "backend_url", "tls_verify", "auth", "enabled")


def _from_stackhull(doc: dict[str, Any], domain: str | None) -> list[Candidate]:
    extra = [k for k in doc if k not in ("version", "routes")]
    if extra:
        raise RoutesFileError(
            f"unknown top-level keys in the routes file: {len(extra)} found; only version and routes are allowed")
    version = doc.get("version")
    if type(version) is not int or version != FORMAT_VERSION:
        raise RoutesFileError(f"the routes file needs version: {FORMAT_VERSION}")
    routes = doc.get("routes")
    routes = [] if routes is None else routes
    if not isinstance(routes, list):
        raise RoutesFileError("routes must be a list")
    if len(routes) > MAX_ROUTES:
        raise RoutesFileError(f"the file has more than {MAX_ROUTES} routes")
    out = []
    for i, item in enumerate(routes):
        ref = f"routes[{i}]"
        if not isinstance(item, dict):
            out.append(Candidate("", None, True, "sso", True, "not a route mapping", ref))
            continue
        raw_host, shown = item.get("host"), _shown(item.get("host"))
        url: str | None = None
        why: str | None = None
        unknown = sorted(str(k)[:40] for k in item if k not in _ROUTE_KEYS)
        if unknown:
            why = f"unknown keys: {', '.join(unknown[:5])}"
        if isinstance(raw_host, str):
            host, hwhy = _map_host(raw_host, domain)
        elif isinstance(raw_host, (bool, int, float)):  # host: off, host: 1234 (YAML 1.1 reads them unquoted)
            host, hwhy = None, f"quote the host: YAML reads it as {type(raw_host).__name__}"
            shown = str(raw_host).lower()[:40]
        else:
            host, hwhy = None, "the host is missing"
        why = why or hwhy
        if isinstance(raw_host, str) and (m := _UNKNOWN_RE.search(raw_host)):
            why = _unknown_env(m.group(1))
        raw_url = item.get("backend_url")
        if isinstance(raw_url, str) and (m := _UNKNOWN_RE.search(raw_url)):
            why = why or _unknown_env(m.group(1))
        else:
            try:
                url = validate_backend(raw_url)
            except ExternalRouteError as exc:
                why = why or f"backend: {exc}"
        out.append(_finish(ref, host, shown, url, item.get("tls_verify", True), item.get("auth", "sso"),
                           item.get("enabled", True), why))  # fmt: skip
    return out


def _from_traefik(doc: dict[str, Any], domain: str | None) -> list[Candidate]:
    docs = _collect([("file", doc)])
    if len(docs.routers) + len(docs.others) > MAX_ROUTES:
        raise RoutesFileError(f"the file has more than {MAX_ROUTES} routers")
    out = []
    for _, name, proto in docs.others:
        out.append(Candidate("", None, True, "sso", True, f"{proto} router (only HTTP routers are imported)",
                             f"{proto.lower()} router {name}"))  # fmt: skip
    for _, name, r in docs.routers:
        label, url, verify, why = _router(r, domain, docs.services, docs.bad_services, docs.transports,
                                          docs.bad_transports, ignore_resolver=True, any_entrypoint=True,
                                          map_host=_map_host)  # fmt: skip
        shown = ""
        if isinstance(r, dict) and (hm := _HOST_RULE.fullmatch(str(r.get("rule") or ""))):
            shown = _shown(hm.group(1))
        out.append(_finish(f"router {name}", label, shown, url, True if verify is None else verify, "sso", True, why))
    return out


def parse(content: str, domain: str | None) -> list[Candidate]:
    """Read a StackHull routes file or a Traefik dynamic YAML file into candidates, in file order.

    Raises ``RoutesFileError`` when the file as a whole is refused: not text, larger than
    ``MAX_BYTES``, TOML, invalid YAML, more than one YAML document, a YAML alias, nesting deeper
    than ``MAX_DEPTH``, more than ``MAX_ROUTES`` routes, or neither format. A single route that
    cannot be imported is a candidate with a ``reason``; a host that appears twice is imported once
    (the first).
    """
    if not isinstance(content, str):
        raise RoutesFileError("the file must be text")
    if len(content.encode("utf-8", "replace")) > MAX_BYTES:
        raise RoutesFileError(f"the file is larger than {MAX_BYTES // 1024} KiB")
    _refuse_toml(content)
    doc = _load(_expand(content, {}))
    if doc is None:
        raise RoutesFileError("the file is empty")
    if not isinstance(doc, dict):
        raise RoutesFileError("the file is not a YAML mapping")
    if "version" in doc or "routes" in doc:
        rows = _from_stackhull(doc, domain)
    elif any(k in doc for k in ("http", "tcp", "udp", "tls")):
        rows = _from_traefik(doc, domain)
    else:
        raise RoutesFileError("neither a StackHull routes file (version: 1, routes: [...]) "
                              "nor a Traefik dynamic configuration (http.routers)")  # fmt: skip
    seen: dict[str, str] = {}
    out = []
    for c in rows:
        if c.reason is None and c.host in seen:
            c = Candidate(c.host, c.backend_url, c.tls_verify, c.auth, c.enabled, f"host also in {seen[c.host]}", c.ref)
        elif c.reason is None:
            seen[c.host] = c.ref
        out.append(c)
    return out


# -- plan -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PlanRow:
    """A candidate and what an import would do with it (``status`` is one of ``STATUSES``)."""

    candidate: Candidate
    status: str
    reason: str | None = None
    owner: str | None = None  # who holds the host, for a conflict

    @property
    def host(self) -> str:
        """Return the candidate's host."""
        return self.candidate.host

    def as_dict(self) -> dict[str, Any]:
        """Return the row as a flat mapping (for a preview)."""
        c = self.candidate
        return {"host": c.host, "backend_url": c.backend_url, "tls_verify": c.tls_verify, "auth": c.auth,
                "enabled": c.enabled, "no_login": c.no_login, "ref": c.ref, "status": self.status,
                "reason": self.reason, "owner": self.owner}  # fmt: skip


def plan(rt: Any, candidates: Iterable[Candidate], on_existing: str = "skip") -> list[PlanRow]:
    """Tag each candidate ``create``, ``update``, ``unchanged``, ``skip`` (with the reason) or ``conflict``.

    A host held by the panel, an app or a switch group is a conflict with its ``owner``; a host
    that is already a route is ``unchanged`` when the fields match, else ``update`` with
    ``on_existing="update"`` and ``skip`` with ``"skip"``. Nothing is written.
    """
    if on_existing not in ON_EXISTING:
        raise ValueError("on_existing must be skip or update")
    owners: dict[str, str] | None = None
    rows = []
    for c in candidates:
        if c.reason is not None:
            rows.append(PlanRow(c, SKIP, c.reason))
            continue
        if owners is None:
            owners = host_owners(rt)
        who = _held_by_group(rt, c.host) or owners.get(c.host)
        if who is not None:
            rows.append(PlanRow(c, CONFLICT, f"host is used by {who}", who))
            continue
        old = get_route(rt.db, c.host)
        if old is None:
            rows.append(PlanRow(c, CREATE))
        elif (old.backend_url, old.tls_verify, old.auth, old.enabled) == (c.backend_url, c.tls_verify, c.auth, c.enabled):
            rows.append(PlanRow(c, UNCHANGED))
        elif on_existing == "update":
            rows.append(PlanRow(c, UPDATE))
        else:
            rows.append(PlanRow(c, SKIP, "already an external route; update existing routes to change it"))
    return rows


# -- apply ----------------------------------------------------------------------------------------


@dataclass
class ImportResult:
    """What an import did: every row with its final status, and the hosts written or failed."""

    rows: list[PlanRow]
    applied: list[str]
    failed: list[str]

    @property
    def counts(self) -> dict[str, int]:
        """Return the number of rows per status, plus ``applied`` and ``failed``."""
        out = dict.fromkeys(STATUSES, 0)
        for r in self.rows:
            out[r.status] += 1
        return {**out, "applied": len(self.applied), "failed": len(self.failed)}


def apply(rt: Any, content: str, hosts: Iterable[str] | None = None, on_existing: str = "skip",
          actor: str = "operator") -> ImportResult:  # fmt: skip
    """Parse and plan ``content`` again, then write the selected ``create``/``update`` rows.

    ``hosts`` selects rows (``None`` means every actionable one); a selected host that is no
    longer actionable is left alone. Each row is its own write (``trigger=False``): one that fails
    is reported as ``skip`` and the rest go on. Then one edge apply is queued (when anything was
    written) and, when anything was applied or failed, one ``edge.external_route.imported`` activity
    entry records the counts and the hosts, never a backend URL. Raises ``RoutesFileError`` for a
    refused file and ``ValueError`` for a bad ``on_existing`` or ``actor``; nothing is written then.
    """
    if actor not in ACTORS:  # checked first: a bad actor fails each row's activity write after its insert
        raise ValueError("actor must be operator, scheduler or system")
    rows = plan(rt, parse(content, rt.settings.edge.domain), on_existing)
    wanted = None if hosts is None else {h.strip().lower() for h in hosts if isinstance(h, str)}
    applied: list[str] = []
    failed: list[str] = []
    out: list[PlanRow] = []
    for row in rows:
        c = row.candidate
        if row.status not in (CREATE, UPDATE):
            out.append(row)
            continue
        if wanted is not None and c.host not in wanted:
            out.append(PlanRow(c, SKIP, "not selected"))
            continue
        try:
            if row.status == CREATE:
                create_route(rt, c.host, c.backend_url or "", tls_verify=c.tls_verify, auth=c.auth, enabled=c.enabled,
                             source="operator", actor=actor, trigger=False)  # fmt: skip
            else:
                update_route(rt, c.host, backend_url=c.backend_url, tls_verify=c.tls_verify, auth=c.auth,
                             enabled=c.enabled, actor=actor, trigger=False)  # fmt: skip
        except (ExternalRouteError, RouteConflict, RouteNotFound) as exc:  # messages never carry the URL
            failed.append(c.host)
            out.append(PlanRow(c, SKIP, f"not imported: {exc}"))
            continue
        except Exception as exc:  # one bad row never aborts the batch
            log.warning("external route %s was not imported (%s)", c.host, type(exc).__name__)
            failed.append(c.host)
            out.append(PlanRow(c, SKIP, f"not imported ({type(exc).__name__})"))
            continue
        applied.append(c.host)
        out.append(row)
    result = ImportResult(out, applied, failed)
    if applied:
        from stackhull.lifecycle.edge import trigger_apply  # edge imports external_routes

        trigger_apply(rt)
    if applied or failed:
        activity.record(rt.db, actor=actor, action=IMPORTED, target=None,
                        detail={"counts": result.counts, "hosts": applied, "failed": failed})  # fmt: skip
    log.info("external routes import: %d written, %d failed", len(applied), len(failed))
    return result


# -- export ---------------------------------------------------------------------------------------


def export(rt: Any) -> str:
    """Return every stored route as a StackHull routes file, sorted by host (the same routes give the same text)."""
    routes = [{"host": r.host, "backend_url": r.backend_url, "tls_verify": r.tls_verify, "auth": r.auth,
               "enabled": r.enabled} for r in sorted(list_routes(rt.db), key=lambda r: r.host)]  # fmt: skip
    body = yaml.safe_dump({"version": FORMAT_VERSION, "routes": routes}, sort_keys=False,
                          default_flow_style=False, allow_unicode=False, width=4096)  # fmt: skip
    return "# StackHull external routes\n" + body
