"""Oddly spelled request paths never reach a store's write path through the edge, nor the panel through an ingest host.

The edge half renders the real dynamic files and evaluates their router rules the way Traefik v3 does: a rule matches
the request's *decoded* path (``req.URL.Path``) after the entrypoint's path sanitising (``sanitizePath``, on by
default: ``//``, ``/./`` and ``/../`` are cleaned), and the matching router of the highest priority wins. A spelling
the edge does not send to the blocked router must then also miss the store's write handler, which matches the
decoded, cleaned path case-sensitively. The static config is checked to leave those Traefik defaults in force.

The panel half drives ``HostAllowlist`` with ASGI scopes as uvicorn builds them (``path`` decoded, ``raw_path`` as
sent): an ingest host reaches the two ingest routes, spelled exactly, and nothing else.
"""

from __future__ import annotations

import re
from urllib.parse import unquote

import anyio
import pytest
import yaml
from _render_helpers import settings as make_settings

from stackhull.api.hosts import INGEST_LOGS_PATH, INGEST_METRICS_PATH, HostAllowlist, HostPolicy
from stackhull.apps.registry import Registry
from stackhull.render.traefik import BLOCKED_PATHS, AppEdge, render_edge

MANAGER = ("10.0.0.1", 8800)


# ------------------------------------------------------------------------------------- a Traefik v3 rule model


def _clean(path: str) -> str:
    """Go's ``path.Clean`` with the trailing slash kept, as Traefik's ``sanitizePath`` applies it."""
    parts: list[str] = []
    for seg in path.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if parts:
                parts.pop()
            continue
        parts.append(seg)
    out = "/" + "/".join(parts)
    if path.endswith("/") and out != "/":
        out += "/"
    return out


def _routed_path(target: str) -> str:
    """The path a Traefik v3 rule sees for a request target: query cut, percent-decoded, then sanitised."""
    raw = target.split("?", 1)[0].split("#", 1)[0]
    return _clean(unquote(raw))


_TOKEN = re.compile(r"\s*(&&|\|\||\(|\)|(?:Host|Path|PathPrefix)\(`[^`]*`\))")


def _rule_matches(rule: str, host: str, path: str) -> bool:
    """Evaluate the subset of Traefik's rule language the edge renders: Host, Path, PathPrefix, &&, || and ( )."""
    tokens = []
    pos = 0
    while pos < len(rule):
        m = _TOKEN.match(rule, pos)
        assert m is not None, f"unexpected rule text at {rule[pos:]!r}"
        tokens.append(m.group(1))
        pos = m.end()
        while pos < len(rule) and rule[pos] == " ":
            pos += 1
    it = iter([*tokens, None])
    cur = [next(it)]

    def take():
        tok = cur[0]
        cur[0] = next(it)
        return tok

    def atom() -> bool:
        tok = take()
        if tok == "(":
            value = alt()
            assert take() == ")"
            return value
        kind, _, arg = tok.partition("(`")
        arg = arg[:-2]
        if kind == "Host":
            return host.lower() == arg.lower()
        if kind == "Path":
            return path == arg
        return path.startswith(arg)  # PathPrefix: case-sensitive, on the decoded and sanitised path

    def conj() -> bool:
        value = atom()
        while cur[0] == "&&":
            take()
            rhs = atom()  # always parsed: no short circuit over unread tokens
            value = value and rhs
        return value

    def alt() -> bool:
        value = conj()
        while cur[0] == "||":
            take()
            rhs = conj()
            value = value or rhs
        return value

    result = alt()
    assert cur[0] is None
    return result


def _winner(routers: dict, host: str, target: str) -> str | None:
    path = _routed_path(target)
    hits = [(r.get("priority", 0), name) for name, r in routers.items()
            if "websecure" in r["entryPoints"] and _rule_matches(r["rule"], host, path)]  # fmt: skip
    return max(hits)[1] if hits else None


def _routers(app: str) -> dict:
    manifest = Registry.load().get(app)
    out = render_edge(make_settings(), [AppEdge(manifest, "domain", "sso")], MANAGER)
    return yaml.safe_load(out.files[f"dynamic/{app}.yml"])["http"]["routers"]


def _host(routers: dict, app: str) -> str:
    m = re.search(r"Host\(`([^`]+)`\)", routers[f"app-{app}"]["rule"])
    assert m is not None
    return m.group(1)


def _spellings(write: str) -> list[str]:
    """Ways a client can spell ``write`` that a lenient server could still resolve to it."""
    head, _, last = write.rpartition("/")
    first = write[1]
    return [
        write,
        f"{head}/%{ord(last[0]):02x}{last[1:]}",  # one letter percent-encoded
        f"{head}/%{ord(last[0]):02X}{last[1:]}",
        "".join(f"%{ord(c):02x}" if c != "/" else c for c in write),  # every letter encoded
        f"/%{ord(first):02x}{write[2:]}",
        write.replace("/", "%2F").replace("%2F", "/", 1),  # encoded slashes
        "/" + write,  # leading double slash
        write.replace("/", "//"),  # every slash doubled
        write + "/",  # trailing slash
        write + "//",
        "/." + write,  # a /./ segment in front
        f"{head}/./{last}",
        f"{head}/x/../{last}",  # a dot-dot segment that lands on the path
        f"{head}/x/%2e%2e/{last}",  # an encoded dot-dot
        f"/x/..{write}",
        write + "?x=1",
        write + ";x=1",
        write + "/../" + last,
        write + "%00",
    ]


def _case_variants(write: str) -> list[str]:
    return [write.upper(), write.title(), write[:-1] + write[-1].upper()]


def _store_serves_write(target: str, write: str) -> bool:
    """Whether the store behind the edge would run its write handler: decoded, cleaned, exact and case-sensitive."""
    return _routed_path(target).rstrip("/") == write or _routed_path(target).startswith(write + "/")


@pytest.mark.parametrize(("app", "write"), [(a, p) for a, paths in sorted(BLOCKED_PATHS.items()) for p in paths])
def test_an_oddly_spelled_store_write_path_still_hits_the_blocked_router(app, write):
    routers = _routers(app)
    host = _host(routers, app)
    blocked = f"app-{app}-blocked"
    for target in _spellings(write):
        assert _winner(routers, host, target) == blocked, target
    # the rule model agrees with the plain cases: the app's own paths still reach the app
    assert _winner(routers, host, "/") == f"app-{app}"
    assert _winner(routers, host, write.rsplit("/", 1)[0] + "/other") == f"app-{app}"


@pytest.mark.parametrize(("app", "write"), [(a, p) for a, paths in sorted(BLOCKED_PATHS.items()) for p in paths])
def test_a_spelling_the_edge_lets_through_never_reaches_the_write_handler(app, write):
    """Case variants are not blocked by the edge (its matchers are case-sensitive) and miss the store's route too."""
    routers = _routers(app)
    host = _host(routers, app)
    for target in [*_spellings(write), *_case_variants(write)]:
        if _winner(routers, host, target) != f"app-{app}-blocked":
            assert not _store_serves_write(target, write), target


LOKI_OPERATIONS = [  # Loki 3.x endpoints that change its state or dump its config (single binary, target all)
    "/flush", "/ingester/shutdown", "/ingester/shutdown?flush=false", "/ingester/flush_shutdown",
    "/ingester/prepare_shutdown", "/ingester/prepare_partition_downscale", "/loki/api/v1/delete",
    "/loki/api/v1/delete?query=%7Bjob%3D%22x%22%7D&start=0", "/loki/api/v1/delete_requests",
    "/loki/api/admin/delete", "/compactor/ring", "/ring", "/distributor/ring", "/scheduler/ring",
    "/indexgateway/ring", "/ruler/ring", "/ruler/delete_tenant_config", "/runtime_config", "/services", "/loki/api/v1/rules", "/loki/api/v1/rules/hull", "/api/prom/rules/hull",
    "/prometheus/config/v1/rules/hull", "/config", "/config?mode=defaults",
]  # fmt: skip
LOKI_READS = ["/ready", "/metrics", "/loki/api/v1/query_range", "/loki/api/v1/labels", "/loki/api/v1/tail",
              "/loki/api/v1/index/stats", "/loki/api/v1/series", "/"]  # fmt: skip


@pytest.mark.parametrize("target", LOKI_OPERATIONS)
def test_lokis_operational_endpoints_never_route_through_the_edge(target):
    routers = _routers("loki")
    host = _host(routers, "loki")
    assert _winner(routers, host, target) == "app-loki-blocked", target
    assert _winner(routers, host, "/" + target) == "app-loki-blocked", target  # and a doubled leading slash
    assert "Method(" not in routers["app-loki-blocked"]["rule"]  # no method matcher: every method is refused


@pytest.mark.parametrize("target", LOKI_READS)
def test_lokis_query_api_still_routes_behind_the_sign_in(target):
    routers = _routers("loki")
    assert _winner(routers, _host(routers, "loki"), target) == "app-loki"


def test_the_static_config_keeps_traefiks_path_sanitising_and_encoded_character_defaults():
    """The model above relies on Traefik's defaults: path sanitising on, encoded reserved characters not allowed."""
    out = render_edge(make_settings(), [], MANAGER)
    static = yaml.safe_load(out.files["static.yml"])
    for name in ("web", "websecure"):
        http = static["entryPoints"][name].get("http") or {}
        assert http.get("sanitizePath", True) is True, name
        assert "encodedCharacters" not in http, name
    text = out.files["static.yml"]
    assert b"allowEncoded" not in (text if isinstance(text, bytes) else text.encode())


def test_the_rule_model_cleans_paths_like_go():
    assert _clean("//api//v1/./write/") == "/api/v1/write/"
    assert _clean("/a/b/../../../c") == "/c"
    assert _routed_path("/api/v1/%77rite?x=%2F") == "/api/v1/write"
    assert _routed_path("/api%2Fv1%2Fwrite") == "/api/v1/write"


# -------------------------------------------------------------------------------- the panel behind an ingest host


INGEST = "ingest.example.net"


def _policy() -> HostPolicy:
    policy = HostPolicy()
    policy.domain = "example.com"
    policy.panel_hosts = frozenset()
    policy.ingest_hosts = frozenset({INGEST})
    return policy


def _call(path: str, raw: bytes | None = None, method: str = "POST", host: str = INGEST) -> tuple[int | None, bool]:
    """Send one request through ``HostAllowlist``; return the status it answered with and whether the app ran."""
    ran = []
    sent: list[dict] = []

    async def app(scope, receive, send):
        ran.append(scope["path"])
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
        "path": path, "raw_path": raw if raw is not None else path.encode("latin-1"), "root_path": "",
        "query_string": b"", "headers": [(b"host", host.encode())], "server": ("172.30.0.1", 8800),
        "client": ("172.30.0.2", 40000),
    }  # fmt: skip
    anyio.run(HostAllowlist(app, _policy()), scope, receive, send)
    status = next((m["status"] for m in sent if m["type"] == "http.response.start"), None)
    return status, bool(ran)


@pytest.mark.parametrize("ingest", [INGEST_METRICS_PATH, INGEST_LOGS_PATH])
def test_an_ingest_host_reaches_only_the_exact_ingest_paths(ingest):
    assert _call(ingest) == (204, True)
    odd = [
        "/" + ingest, ingest.replace("/", "//"), ingest + "/", ingest + "//", "/." + ingest,
        ingest.replace("/ingest/", "/./ingest/"), ingest.replace("/ingest/", "/x/../ingest/"), ingest.upper(),
        ingest.replace("observe", "Observe"), ingest + "/../../../health", ingest + "/../../agents", ingest + "\x00",
        ingest + ";x", "/api/health", "/api/auth/login", "/", "/api/observe/agents",
    ]  # fmt: skip
    for path in odd:
        status, ran = _call(path)
        assert (status, ran) == (404, False), path


def test_an_encoded_spelling_of_an_ingest_path_reaches_that_ingest_route_and_nothing_else():
    """uvicorn hands the app the decoded path; routing uses the same one, so the only target is the ingest route."""
    raw = INGEST_METRICS_PATH.replace("/metrics", "/%6detrics").encode()
    assert _call(INGEST_METRICS_PATH, raw=raw) == (204, True)
    # an encoded slash or dot-dot decodes to a path that is not an ingest path: refused
    for decoded, raw in (
        ("/api/observe/ingest/metrics/../../health", b"/api/observe/ingest/metrics%2F..%2F..%2Fhealth"),
        ("/api/observe/ingest/metrics/", b"/api/observe/ingest/metrics%2F"),
    ):
        assert _call(decoded, raw=raw) == (404, False), raw
