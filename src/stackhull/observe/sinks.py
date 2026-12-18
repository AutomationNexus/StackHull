"""Forward an accepted ingest push to the hub's own stores: Prometheus remote write and Loki push.

Notes
-----
The stores run on the hub as bundled apps (``prometheus``, ``loki``) on the internal ``hull-observe`` network, which
this host routes. Their address is found the way a hook's ``ctx.http`` finds it (``lifecycle.health._address`` on
the running container, the manifest's web port), without a job context, and kept for ``ADDRESS_TTL_S`` so a push
does not cost a Docker inspect; a transport failure drops it at once. Requests go to a fixed path, never follow a
redirect, and read at most ``ANSWER_MAX`` bytes of the answer.

Errors carry short fixed reasons only (a status number or an exception class), never a request body, an address
or a token, so the ingest route can store them as an agent's ``last_error`` as they are.
"""

from __future__ import annotations

import http.client
import json
import threading
import time
from collections.abc import Callable
from typing import Any

from stackhull.observe import loki_login, prometheus_login

PROMETHEUS = "prometheus"
LOKI = "loki"
INGEST_APPS = (PROMETHEUS, LOKI)
METRICS_PATH = "/api/v1/write"
LOGS_PATH = "/loki/api/v1/push"
TIMEOUT_S = 10.0
ADDRESS_TTL_S = 30.0
LOGIN_REFUSED = frozenset({401, 403})  # the store refused this hub's own login: the agent retries (``SinkLogin``)
REFUSED = frozenset({400, 413, 422})  # the store judged the data itself bad: the agent drops the batch
ANSWER_MAX = 64 * 1024  # an answer is only read so the connection ends cleanly; its text is never kept

METRICS_HEADERS = {
    "Content-Type": "application/x-protobuf",
    "Content-Encoding": "snappy",
    "X-Prometheus-Remote-Write-Version": "0.1.0",
}
LOGS_HEADERS = {"Content-Type": "application/json"}


class SinkMissing(Exception):
    """The store is not installed, or has no address this host can reach now (HTTP 503)."""


class SinkFailed(Exception):
    """The store could not be reached or answered anything but 2xx, 400, 413, 422 or 429 (HTTP 502, retryable).

    A 404/405 means the store is not the receiver this hub expects (Prometheus without its remote-write
    receiver answers 404, for one), not that the agent's data is bad, so the agent keeps the batch and retries.
    """


class SinkRefused(SinkFailed):
    """The store refused the data itself: 400, 413 or 422 (HTTP 400 to the agent, so it drops that batch)."""


class SinkLogin(SinkFailed):
    """The store refused this hub's own login: 401 or 403 (HTTP 503 with ``Retry-After`` to the agent, which retries).

    The stored login is read on every push, so this is a rotation's short window (the store already runs the new
    password, the store of secrets does not hold it yet) or a store rendered without the login this hub sends;
    either way the agent's data is fine and it keeps the batch. The message holds the status only.
    """


class SinkBusy(SinkFailed):
    """The store answered 429 (HTTP 429 to the agent, which retries later)."""


Sender = Callable[[str, dict[str, str], bytes, float], int]


def _post(url: str, headers: dict[str, str], body: bytes, timeout: float) -> int:
    """POST ``body`` to ``url`` over plain HTTP on the bridge; return the status (redirects are never followed)."""
    from urllib.parse import urlsplit

    u = urlsplit(url)
    conn = http.client.HTTPConnection(u.hostname, u.port, timeout=timeout)
    try:
        conn.request("POST", u.path, body=body, headers=headers)
        resp = conn.getresponse()
        resp.read(ANSWER_MAX)
        return int(resp.status)
    finally:
        conn.close()


_send: Sender = _post  # a seam for the tests
_lock = threading.Lock()
_addresses: dict[str, tuple[str, float]] = {}


def missing(rt: Any) -> list[str]:
    """Return the stores this hub lacks (``prometheus``, ``loki``), in that order."""
    from stackhull.lifecycle import records  # lazy: the lifecycle tree imports the API-free core

    installed = set(records.installed_apps(rt.db))
    return [app for app in INGEST_APPS if app not in installed]


def forget_addresses() -> None:
    """Drop every cached store address (a test, or a store that moved)."""
    with _lock:
        _addresses.clear()


def _resolve(rt: Any, app_id: str) -> str:
    from stackhull.apps.generations import manifest_for  # lazy, as above
    from stackhull.lifecycle.health import _address, container_name, running

    try:
        m = running(rt, manifest_for(rt, app_id))
        name = container_name(app_id, "main")
        ip = _address(rt, name, rt.docker.inspect_container(name))
    except Exception as exc:  # any lookup failure means the store is not reachable now
        raise SinkMissing(f"{app_id} address lookup failed ({type(exc).__name__})") from None
    port = getattr(m, "http_port", None)
    if not ip or not port:
        raise SinkMissing(f"{app_id} has no bridge address")
    return f"http://{ip}:{int(port)}"


def _base(rt: Any, app_id: str) -> str:
    now = time.monotonic()
    with _lock:
        hit = _addresses.get(app_id)
        if hit is not None and hit[1] > now:
            return hit[0]
    base = _resolve(rt, app_id)
    with _lock:
        _addresses[app_id] = (base, now + ADDRESS_TTL_S)
    return base


def store_base(rt: Any, app_id: str) -> str:
    """Return the store's base URL on the bridge (cached for ``ADDRESS_TTL_S``); ``SinkMissing`` when it has none."""
    return _base(rt, app_id)


def _forward(rt: Any, app_id: str, path: str, headers: dict[str, str], body: bytes) -> None:
    if app_id in missing(rt):
        raise SinkMissing(f"{app_id} is not installed")
    base = _base(rt, app_id)
    try:
        status = _send(base + path, dict(headers), body, TIMEOUT_S)
    except (OSError, http.client.HTTPException) as exc:
        with _lock:
            _addresses.pop(app_id, None)  # it may have been recreated with a new address
        raise SinkFailed(f"{app_id} unreachable ({type(exc).__name__})") from None
    if 200 <= status < 300:
        return
    with _lock:
        _addresses.pop(app_id, None)  # any other answer: look the store up again next time
    if status == 429:
        raise SinkBusy(f"{app_id} answered 429")
    if status in REFUSED:
        raise SinkRefused(f"{app_id} refused the data ({status})")
    if status in LOGIN_REFUSED:
        raise SinkLogin(f"{app_id} refused this hub's login ({status})")
    raise SinkFailed(f"{app_id} answered {status}")


def _metrics_login(rt: Any) -> dict[str, str]:
    """Return the ``Authorization`` header of Prometheus' web.yml login, or nothing before the login exists.

    Read from the store on every push, so a rotation is followed at once; the value is never logged and never
    reaches an error (``_forward`` reports a status number or an exception class only).
    """
    password = prometheus_login.password(rt.secrets)
    if password is None:  # a Prometheus rendered before the login existed asks for none
        return {}
    return {"Authorization": prometheus_login.header(password)}


def metrics_login(rt: Any) -> dict[str, str]:
    """Return the header Prometheus' login needs (empty before the login exists), for a reader such as the fleet view."""
    return _metrics_login(rt)


def forward_metrics(rt: Any, snappy_body: bytes) -> None:
    """Send a rewritten, snappy-encoded remote-write 1.0 ``WriteRequest`` to the hub's Prometheus, with its login."""
    _forward(rt, PROMETHEUS, METRICS_PATH, {**METRICS_HEADERS, **_metrics_login(rt)}, snappy_body)


def _logs_login(rt: Any) -> dict[str, str]:
    """Return the ``Authorization`` header of Loki's gateway login, or nothing before the login exists (as above)."""
    password = loki_login.password(rt.secrets)
    if password is None:  # a Loki rendered before its gateway existed asks for none
        return {}
    return {"Authorization": loki_login.header(password)}


def forward_logs(rt: Any, payload: dict[str, Any]) -> None:
    """Send a rewritten Loki JSON push payload to the hub's Loki, with its gateway's login."""
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    _forward(rt, LOKI, LOGS_PATH, {**LOGS_HEADERS, **_logs_login(rt)}, body)


__all__ = ["INGEST_APPS", "LOGS_PATH", "METRICS_PATH", "SinkBusy", "SinkFailed", "SinkLogin", "SinkMissing", "SinkRefused",
           "forget_addresses", "forward_logs", "forward_metrics", "metrics_login", "missing", "store_base"]
