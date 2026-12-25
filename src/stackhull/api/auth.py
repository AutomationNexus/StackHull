"""Cookies, client address, CSRF and re-auth helpers for the API.

Notes
-----
``require_admin`` and ``require_csrf`` dependencies stay in ``deps.py``.
"""

from __future__ import annotations

import hmac
import logging
import re
import threading
import time
from collections.abc import Callable
from datetime import timedelta
from urllib.parse import urlsplit, urlunsplit
from typing import Any

import anyio.to_thread
from fastapi import Request, Response
from starlette.requests import HTTPConnection

from stackhull.api.errors import ApiError, ErrorCode
from stackhull.api.hosts import LOOPBACK_ADDR, split_host
from stackhull.core import auth
from stackhull.core import naming

log = logging.getLogger(__name__)

ADMIN_COOKIE, CSRF_COOKIE, SSO_COOKIE = naming.COOKIE_ADMIN, naming.COOKIE_CSRF, naming.COOKIE_SSO
CSRF_HEADER = "x-csrf-token"
# The password step's proof that a login is in progress: scoped to the auth
# routes, so it reaches no other route; it is host-only, so a browser never sends it to an app's host.
CHALLENGE_COOKIE, CHALLENGE_PATH, CHALLENGE_MAX_AGE = naming.COOKIE_CHALLENGE, "/api/auth", 300


_PEER_REFRESH_SECONDS = 10.0
_peers: frozenset[str] = frozenset()
_peer_source: Callable[[], frozenset[str]] | None = None
_peer_stamp = float("-inf")
_FORCE_REFRESH_SECONDS = 2.0  # the bridge allowlist's bounded extra refresh
_force_stamp = float("-inf")
_peer_lock = threading.Lock()


def set_peer_source(source: Callable[[], frozenset[str]] | None) -> None:
    """Bind where the trusted peers come from (the ``hull-traefik`` addresses); clears the cache."""
    global _peers, _peer_source, _peer_stamp, _force_stamp
    with _peer_lock:
        _peers, _peer_source, _peer_stamp = frozenset(), source, float("-inf")
        _force_stamp = float("-inf")


def invalidate_peer_cache() -> None:
    """Forget the cached trusted peers; the next lookup re-reads the source (``edge.panel_proxies`` changed)."""
    global _peers, _peer_stamp, _force_stamp
    with _peer_lock:
        _peers, _peer_stamp, _force_stamp = frozenset(), float("-inf"), float("-inf")


def trusted_proxy_peers() -> frozenset[str]:
    """Return the cached TCP peers whose forwarded headers are believed; empty until Traefik is seen."""
    return _peers


def _refresh_peers() -> None:
    """Re-read the peers, at most once per 10 s; any failure leaves the set empty (fail closed).

    The time is taken after the lookup: a caller that waited for a slow one uses its result, never its own lookup.
    """
    global _peers, _peer_stamp
    with _peer_lock:
        if _peer_source is None or time.monotonic() - _peer_stamp < _PEER_REFRESH_SECONDS:
            return
        try:
            _peers = frozenset(_peer_source())
        except Exception:
            log.warning("could not read the edge proxy addresses")
            _peers = frozenset()
        _peer_stamp = time.monotonic()


def refresh_peers_forced() -> None:
    """Re-read the peers now, at most once per 2 s (never per request); fail closed like ``_refresh_peers``."""
    global _peers, _peer_stamp, _force_stamp
    with _peer_lock:
        if _peer_source is None or time.monotonic() - _force_stamp < _FORCE_REFRESH_SECONDS:
            return
        try:
            _peers = frozenset(_peer_source())
        except Exception:
            log.warning("could not read the edge proxy addresses")
            _peers = frozenset()
        _force_stamp = _peer_stamp = time.monotonic()


REMOTE_ACCESS_SCOPE = "stackhull.remote_access"  # set by the remote access guard only, after it checked the peer


def via_remote_access(request: HTTPConnection) -> bool:
    """Return whether the request came in on the remote access listener from one of its allowed edge addresses."""
    return bool((getattr(request, "scope", None) or {}).get(REMOTE_ACCESS_SCOPE))


def trusted_peer(request: HTTPConnection) -> bool:
    """Return whether the TCP peer is a trusted proxy, whose forwarded headers may be believed.

    The peers are the ``hull-traefik`` addresses and any address in ``edge.panel_proxies`` (an operator-
    configured reverse proxy that forwards a configured panel host).
    A loopback peer is never a trusted proxy: forwarded headers from it can never be believed, so
    the lookup (and the Docker inspect behind it) is skipped outright. This keeps the installer's
    frequent loopback health polls off the event loop when the daemon is slow or down.
    """
    if via_remote_access(request):
        return True  # ``edge.remote_access.allow`` is trusted on its own listener only (the guard checked the peer)
    peer = request.client.host if request.client else None
    if peer is None or peer == LOOPBACK_ADDR:
        return False
    if peer not in trusted_proxy_peers():
        _refresh_peers()  # a miss: Traefik may have been recreated with a new address
    return peer in trusted_proxy_peers()


def known_peer(request: HTTPConnection) -> bool:
    """``trusted_peer`` from the cached list alone: it never looks anything up, so it may run on the event loop."""
    if via_remote_access(request):
        return True
    peer = request.client.host if request.client else None
    return peer is not None and peer != LOOPBACK_ADDR and peer in trusted_proxy_peers()


async def refresh_stale_peers(request: HTTPConnection) -> None:
    """Re-read a stale list that lacks this peer, in a worker thread: a slow lookup holds up this request only."""
    peer = request.client.host if request.client else None
    if peer is None or peer == LOOPBACK_ADDR or known_peer(request):
        return
    if _peer_source is not None and time.monotonic() - _peer_stamp >= _PEER_REFRESH_SECONDS:
        await anyio.to_thread.run_sync(_refresh_peers)


def client_ip(request: HTTPConnection) -> str:
    """Return the TCP peer, or the last ``X-Forwarded-For`` entry when the peer is trusted."""
    peer = request.client.host if request.client else ""
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[-1].strip()
    return forwarded if trusted_peer(request) and forwarded else peer


def request_is_https(request: HTTPConnection) -> bool:
    """Return whether the client spoke HTTPS to the edge (the listeners are plain HTTP)."""
    return trusted_peer(request) and request.headers.get("x-forwarded-proto", "").lower() == "https"


async def hsts_headers(request: HTTPConnection) -> dict[str, str]:
    """Return the HSTS header when the request arrived over https (directly or via the edge), else nothing."""
    from stackhull.api.errors import HSTS

    if request.url.scheme != "https":
        if request.headers.get("x-forwarded-proto", "").lower() != "https":
            return {}
        await refresh_stale_peers(request)
        if not known_peer(request):
            return {}
    return dict(HSTS)


def check_origin(request: HTTPConnection) -> None:
    """Reject a request whose ``Origin`` is not its own scheme and host (403)."""
    origin = request.headers.get("origin")
    own = f"{'https' if request_is_https(request) else 'http'}://{request.headers.get('host', '')}"
    if origin is not None and origin.lower() != own.lower():
        raise ApiError(ErrorCode.FORBIDDEN, "cross-site request refused")


def sso_cookie_domain(settings: Any) -> str | None:
    """Return ``.`` plus the edge domain; derived and read-only, ``None`` without a domain."""
    return f".{settings.edge.domain}" if settings.edge.domain else None


def store(rt: Any) -> auth.SessionStore:
    """Return a session store over the runtime's database."""
    return auth.SessionStore(rt.db)


def admin_session(request: HTTPConnection, rt: Any) -> auth.Session | None:
    """Return the live session behind ``hull_admin``; ``hull_sso`` is never looked at."""
    policy = rt.settings.auth
    return store(rt).validate(request.cookies.get(ADMIN_COOKIE), "admin", policy.session_idle, policy.session_ttl)


def csrf_ok(request: Request, rt: Any) -> bool:
    """Check the double-submit: header, ``hull_csrf`` cookie and the HMAC of the session agree."""
    expected = auth.csrf_token_for(auth.csrf_key(rt.secrets), request.cookies.get(ADMIN_COOKIE, ""))
    header, cookie = request.headers.get(CSRF_HEADER, ""), request.cookies.get(CSRF_COOKIE, "")
    return all(hmac.compare_digest(v.encode(), expected.encode()) for v in (header, cookie))


def set_csrf_cookie(response: Response, rt: Any, admin_id: str) -> None:
    """Set the ``hull_csrf`` cookie that belongs to the admin session ``admin_id``: readable by the panel, host-only."""
    response.set_cookie(CSRF_COOKIE, auth.csrf_token_for(auth.csrf_key(rt.secrets), admin_id), httponly=False,
                        samesite="strict", domain=None, max_age=rt.settings.auth.session_ttl, path="/", secure=True)  # fmt: skip


def renew_csrf_cookie(request: Request, response: Response, rt: Any) -> None:
    """Set the CSRF cookie again when the browser lost it or holds another session's.

    Only for a request whose admin session was validated: the value is bound to that session's own cookie.
    """
    admin_id = request.cookies[ADMIN_COOKIE]
    expected = auth.csrf_token_for(auth.csrf_key(rt.secrets), admin_id)
    if not hmac.compare_digest(request.cookies.get(CSRF_COOKIE, "").encode(), expected.encode()):
        set_csrf_cookie(response, rt, admin_id)


def start_session(request: Request, response: Response, rt: Any) -> bool:
    """Create a login's sessions and set its cookies; return whether ``hull_sso`` was issued (HTTPS panel host only)."""
    settings = rt.settings
    domain = sso_cookie_domain(settings)
    host = split_host(request.headers.get("host", ""))[0]
    sso = (bool(domain) and host == f"{settings.edge.panel_host}.{settings.edge.domain}" and request_is_https(request)
           and not via_remote_access(request))  # behind another site's edge, the domain-wide cookie is that edge's
    ttl = settings.auth.session_ttl
    admin_id, sso_id = store(rt).create_pair(
        ttl=ttl, sso=sso, ip=client_ip(request), ua=request.headers.get("user-agent")
    )
    common = {"max_age": ttl, "path": "/", "secure": True}
    response.set_cookie(ADMIN_COOKIE, admin_id, httponly=True, samesite="strict", domain=None, **common)
    set_csrf_cookie(response, rt, admin_id)
    if sso_id:
        response.set_cookie(SSO_COOKIE, sso_id, httponly=True, samesite="lax", domain=domain, **common)
    return bool(sso_id)


def clear_cookies(response: Response, rt: Any, request: HTTPConnection | None = None) -> None:
    """Expire the three session cookies (``hull_sso`` with its own domain) and the challenge."""
    flags = {"path": "/", "secure": True}
    response.delete_cookie(ADMIN_COOKIE, httponly=True, samesite="strict", **flags)
    response.delete_cookie(CSRF_COOKIE, httponly=False, samesite="strict", **flags)
    if request is None or not via_remote_access(request):  # never sign a browser out of another site's edge
        response.delete_cookie(SSO_COOKIE, httponly=True, samesite="lax",
                               domain=sso_cookie_domain(rt.settings), **flags)  # fmt: skip
    clear_challenge_cookie(response)


def set_challenge_cookie(response: Response, raw: str) -> None:
    """Set the login challenge cookie: HttpOnly, SameSite=Strict, host-only, five minutes."""
    response.set_cookie(CHALLENGE_COOKIE, raw, max_age=CHALLENGE_MAX_AGE, path=CHALLENGE_PATH,
                        httponly=True, samesite="strict", secure=True, domain=None)  # fmt: skip


def clear_challenge_cookie(response: Response) -> None:
    """Expire the challenge cookie; the path must match the one it was set with."""
    response.delete_cookie(CHALLENGE_COOKIE, path=CHALLENGE_PATH, httponly=True,
                           samesite="strict", secure=True)  # fmt: skip


def challenge_cookie_reset() -> dict[str, str]:
    """Return a ``Set-Cookie`` header that expires the challenge cookie, for an error answer.

    ``ApiError`` carries plain headers, so the header is built by the one helper above rather
    than by hand.
    """
    scratch = Response()
    clear_challenge_cookie(scratch)
    return {"Set-Cookie": scratch.headers["set-cookie"]}


def reauth_valid_until(session: auth.Session, rt: Any):
    """Return when the re-auth window closes, or ``None`` if it already has."""
    if session.reauth_at is None:
        return None
    end = session.reauth_at + timedelta(seconds=rt.settings.auth.reauth_window)
    return end if end > auth.utcnow() else None


def require_recent_reauth(request: Request) -> None:
    """Pass for a local-token request, or a session that re-authenticated within the window."""
    if getattr(request.state, "principal", None) == "operator":
        return
    session = getattr(request.state, "session", None)
    if session is None or reauth_valid_until(session, request.app.state.runtime) is None:
        raise ApiError(ErrorCode.REAUTH_REQUIRED, "password confirmation required")


_HOST = re.compile(r"^(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$")


def safe_rd(url: str | None, settings: Any) -> str | None:
    """Return ``url`` normalised if it is an https URL on the edge domain, else ``None``."""
    domain = settings.edge.domain
    if not url or not domain or len(url) > 2048 or url != url.strip():
        return None
    if any(c in url for c in "\\") or any(ord(c) < 33 or ord(c) == 127 for c in url) or url.startswith("//"):
        return None
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or host is None or "@" in parts.netloc or not _HOST.match(host):
        return None
    if host != domain and not host.endswith(f".{domain}"):
        return None
    if port not in (None, settings.edge.https_port):
        return None
    return urlunsplit(parts)


def filter_cookie_header(values: list[str]) -> str:
    """Join the ``Cookie`` headers and drop the edge's own sign-in cookie (``hull_sso``); the rest passes byte for byte.

    ``hull_sso`` is the only StackHull cookie set with a ``Domain`` (the edge domain), so it is the only one a
    browser sends to every host under that domain, a backend's included: it never reaches a backend. The session,
    CSRF and challenge cookies are host-only, so a browser sends them only to the host that set them; on a
    backend's host they are that backend's own (a StackHull panel served there through remote access) and pass.
    """
    pairs = [p.strip() for v in values for p in v.split(";")]
    return "; ".join(p for p in pairs if p and p.partition("=")[0].strip().lower() != naming.COOKIE_SSO)
