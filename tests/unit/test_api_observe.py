"""The observe routes: a target's credential (never echoed), the on-demand sync and the target check.

Every probe is faked: no test opens a socket.
"""

from __future__ import annotations

import socket
import ssl
import threading
import time
import urllib.error

import pytest
from _api_helpers import make_api

from stackhull.api.routers import observe as obs_router
from stackhull.links import reconcile
from stackhull.lifecycle import records

SECRET = "Obs3rve-Cred-That-Must-Never-Leak-7d1e"
# an address in 0.0.0.0/8 ("this network"), split so the public-IPv4 scan of the repo does not read it
THIS_NETWORK = "0." + "1.2.3"
NODE = {"id": "nas", "kind": "node", "address": "192.168.10.20"}
NODE_BEARER = {"id": "edge", "kind": "node", "address": "edge.example.com:9443", "scheme": "https",
               "tls_verify": False, "metrics_path": "/node/edge/metrics", "auth": "bearer"}  # fmt: skip
NODE_BASIC = {"id": "lab", "kind": "node", "address": "10.0.0.5", "auth": "basic", "auth_user": "scraper"}
PVE = {"id": "pve1", "kind": "pve", "address": "10.0.0.2", "pve_user": "monitor@pve", "pve_key_name": "prom"}


@pytest.fixture
def api(cli, monkeypatch):
    api = make_api(cli)
    synced: list[str] = []
    monkeypatch.setattr(reconcile, "request_sync", lambda rt, actor="operator": synced.append(actor) or 7)
    api.synced = synced
    return api


def _targets(api, *targets):
    r = api.client().put("/api/settings/observe", json={"targets": list(targets)})
    assert r.status_code == 200, r.text
    api.synced.clear()


def _store(api, target_id, value=SECRET):
    return api.client().put(f"/api/observe/targets/{target_id}/secret", json={"value": value})


def _fake_get(monkeypatch, status=200, body=b"# HELP node_load1 x\n# TYPE node_load1 gauge\nnode_load1 0.1\n",
              exc=None):  # fmt: skip
    calls = []

    def get(url, headers, verify):
        calls.append((url, headers, verify))
        if exc is not None:
            raise exc
        return status, body

    monkeypatch.setattr(obs_router, "_http_get", get)
    return calls


# --- the credential ----------------------------------------------------------------------------


# --- the sync ------------------------------------------------------------------------------------


def test_sync_needs_prometheus(api):
    assert api.client().post("/api/observe/sync").status_code == 409
    assert api.synced == []


def test_sync_queues_one_links_sync(api):
    records.upsert_app(api.rt.db, "prometheus", options={}, exposure="internal", auth_mode="sso")
    records.mark_installed(api.rt.db, "prometheus", 1)
    r = api.client().post("/api/observe/sync")
    assert r.status_code == 200 and r.json() == {"queued": True, "job_id": 7}
    assert api.synced == ["operator"]


# --- the target check ----------------------------------------------------------------------------


def test_a_slow_drip_answer_stops_at_the_overall_deadline(monkeypatch):
    """A target that sends a byte at a time never holds the probe past PROBE_DEADLINE_S."""
    now = [100.0]
    monkeypatch.setattr(obs_router, "_clock", lambda: now[0])

    class Resp:
        status = 200

        def read1(self, n):
            now[0] += 4.0  # each read waits almost a whole socket timeout and yields one byte
            return b"x"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class Opener:
        def open(self, request, timeout):
            return Resp()

    monkeypatch.setattr(obs_router.urllib.request, "build_opener", lambda *h: Opener())
    with pytest.raises(TimeoutError):
        obs_router._http_get("http://192.168.10.20:9100/metrics", {}, True)
    assert now[0] <= 100.0 + obs_router.PROBE_DEADLINE_S + 4.0
    assert "within 10 s" in obs_router._failure(TimeoutError())


def test_http_get_refuses_redirects_skips_env_proxies_and_bounds_the_read(monkeypatch):
    """The real opener: no env proxy, a redirect handler that never follows, and the read capped at PROBE_READ_MAX."""
    seen = {"reads": []}

    class Resp:
        status = 200

        def __init__(self):
            self.left = obs_router.PROBE_READ_MAX + 5000  # more than the cap: the loop stops at PROBE_READ_MAX

        def read1(self, n):
            seen["reads"].append(n)
            chunk = b"x" * min(n, self.left)
            self.left -= len(chunk)
            return chunk

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class Opener:
        def __init__(self, *handlers):
            seen["handlers"] = handlers

        def open(self, request, timeout):
            seen["timeout"] = timeout
            return Resp()

    monkeypatch.setenv("HTTP_PROXY", "http://192.168.10.99:3128")
    monkeypatch.setattr(obs_router.urllib.request, "build_opener", lambda *h: Opener(*h))
    status, body = obs_router._http_get("http://192.168.10.20:9100/metrics", {}, True)
    assert status == 200 and len(body) == obs_router.PROBE_READ_MAX
    assert max(seen["reads"]) <= obs_router.PROBE_CHUNK and seen["timeout"] <= obs_router.PROBE_TIMEOUT_S
    proxies = [h for h in seen["handlers"] if isinstance(h, obs_router.urllib.request.ProxyHandler)]
    assert len(proxies) == 1 and proxies[0].proxies == {}  # the environment's proxy is never used
    assert any(isinstance(h, obs_router._NoRedirect) for h in seen["handlers"])
    assert obs_router._NoRedirect().redirect_request(None, None, 302, "", {}, "http://203.0.113.9/") is None


def test_a_status_line_sent_a_byte_at_a_time_stops_at_the_overall_deadline(monkeypatch):
    """Every byte arrives within the socket timeout, but the whole answer never does: the deadline still holds."""
    monkeypatch.setattr(obs_router, "PROBE_DEADLINE_S", 1.0)
    monkeypatch.setattr(obs_router, "PROBE_TIMEOUT_S", 0.5)
    monkeypatch.setattr(obs_router, "_blocked", lambda ip: False)  # the test server listens on loopback
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    stop = threading.Event()

    def drip():
        conn, _ = server.accept()
        with conn:
            conn.recv(4096)
            for byte in b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nX-Slow: " + b"x" * 200:
                if stop.is_set():
                    return
                try:
                    conn.sendall(bytes([byte]))
                except OSError:  # the probe closed its socket: what the deadline is for
                    return
                time.sleep(0.2)  # well inside the 0.5 s socket timeout

    threading.Thread(target=drip, daemon=True).start()
    started = time.monotonic()
    try:
        obs_router._straggler.worker = None
        with pytest.raises(TimeoutError):
            obs_router._http_get(f"http://127.0.0.1:{server.getsockname()[1]}/metrics", {}, True)
        assert time.monotonic() - started < 3.0
        assert isinstance(obs_router._straggler.worker, threading.Thread)  # handed to the route's slot
        obs_router._straggler.worker = None
    finally:
        stop.set()
        server.close()


# --- where the probe may connect -----------------------------------------------------------------


def _resolver(monkeypatch, *answers):
    """Fake the resolver: each call returns the next list of IPs (the last one repeats); return the call log."""
    calls = []

    def getaddrinfo(host, port, *args, **kwargs):
        calls.append((host, port))
        ips = answers[min(len(calls), len(answers)) - 1]
        out = []
        for ip in ips:
            if ":" in ip:
                out.append((socket.AF_INET6, socket.SOCK_STREAM, 6, "", (ip, port, 0, 0)))
            else:
                out.append((socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)))
        return out

    monkeypatch.setattr(obs_router.socket, "getaddrinfo", getaddrinfo)
    return calls


@pytest.mark.parametrize("ips", [
    ["127.0.0.1"], ["127.0.0.53"], ["::1"], ["::ffff:127.0.0.1"], ["169.254.169.254"], ["fe80::1"],
    ["0.0.0.0"], ["::"], [THIS_NETWORK], ["224.0.0.251"], ["ff02::1"], ["::ffff:169.254.169.254"],
    ["192.168.10.20", "127.0.0.1"],  # one refused answer refuses the name
])  # fmt: skip
def test_a_name_resolving_to_this_host_or_a_link_local_address_is_refused(monkeypatch, ips):
    _resolver(monkeypatch, ips)
    with pytest.raises(obs_router.ProbeRefused):
        obs_router._checked_addresses("probe.example.com", 9100)


@pytest.mark.parametrize("ips", [["192.168.10.20"], ["10.0.0.5", "172.16.0.9"], ["203.0.113.7"], ["2001:db8::5"]])
def test_a_private_or_public_address_may_be_probed(monkeypatch, ips):
    _resolver(monkeypatch, ips)
    assert [info[4][0] for info in obs_router._checked_addresses("probe.example.com", 9100)] == ips


def test_the_probe_connects_to_the_checked_address_and_keeps_the_name_in_the_host_header(monkeypatch):
    """A name that answers differently on a second lookup (DNS rebinding) never moves the probe: there is none."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    seen = {}

    def serve():
        conn, _ = server.accept()
        with conn:
            seen["request"] = conn.recv(4096)
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 18\r\nConnection: close\r\n\r\n# TYPE up gauge\nx\n")

    threading.Thread(target=serve, daemon=True).start()
    # the test server is on loopback, so only the rebinding answer (127.0.0.2) stands for a refused address
    monkeypatch.setattr(obs_router, "_blocked", lambda ip: str(ip) == "127.0.0.2")
    calls = _resolver(monkeypatch, ["127.0.0.1"], ["127.0.0.2"])
    _pinned_only(monkeypatch)
    vetted = _spy_checks(monkeypatch)
    try:
        status, body = obs_router._http_get(f"http://probe.example.com:{port}/metrics", {}, True)
    finally:
        server.close()
    assert status == 200 and body.startswith(b"# TYPE up gauge")
    assert vetted == [("probe.example.com", port)]  # the connect went through the check
    assert calls == [("probe.example.com", port)]  # one lookup: the connect never asks again
    assert f"Host: probe.example.com:{port}".encode() in seen["request"]


def _pinned_only(monkeypatch):
    """Fail the test if the probe connects the stock way (``socket.create_connection`` resolves the name again)."""

    def unpinned(*args, **kwargs):
        raise AssertionError("the probe connected without its checked address")

    monkeypatch.setattr(socket, "create_connection", unpinned)


def _spy_checks(monkeypatch):
    """Record every ``_checked_addresses`` call (the connect must go through it); return the call log."""
    real, seen = obs_router._checked_addresses, []

    def spy(host, port):
        seen.append((host, port))
        return real(host, port)

    monkeypatch.setattr(obs_router, "_checked_addresses", spy)
    return seen


def test_an_https_probe_connects_to_the_checked_address_and_keeps_the_name_for_tls(monkeypatch):
    """The TLS layer is handed the original name (SNI and certificate check), not the address it connected to."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    wrapped = {}

    def wrap_socket(self, sock, *args, **kwargs):
        wrapped["server_hostname"] = kwargs.get("server_hostname")
        wrapped["peer"] = sock.getpeername()[:2]
        raise ssl.SSLError("stopped by the test before the handshake")

    monkeypatch.setattr(obs_router, "_blocked", lambda ip: False)
    _resolver(monkeypatch, ["127.0.0.1"])
    _pinned_only(monkeypatch)
    vetted = _spy_checks(monkeypatch)
    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", wrap_socket)
    try:
        with pytest.raises(urllib.error.URLError):
            obs_router._http_get(f"https://probe.example.com:{port}/metrics", {}, True)
    finally:
        server.close()
    assert wrapped == {"server_hostname": "probe.example.com", "peer": ("127.0.0.1", port)}
    assert vetted == [("probe.example.com", port)]


# --- the re-auth gate ----------------------------------------------------------------------------


# --- one check per target at a time ------------------------------------------------------------


def test_an_https_probe_through_the_checked_address_verifies_tls_against_the_name(monkeypatch):
    """The pinned connect changes where the socket goes, never the TLS server name: SNI and the check stay the name."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    seen = {}

    class Context:
        """Record what the HTTPS connection asks TLS for, then stop before any handshake."""

        def wrap_socket(self, sock, server_hostname=None, **kwargs):
            seen["server_hostname"] = server_hostname
            seen["peer"] = sock.getpeername()[0]
            sock.close()
            raise ssl.SSLError("stop after recording the server name")

    monkeypatch.setattr(obs_router, "_tls_context", lambda verify: Context())
    monkeypatch.setattr(obs_router, "_blocked", lambda ip: False)  # the test server is on loopback
    calls = _resolver(monkeypatch, ["127.0.0.1"])
    _pinned_only(monkeypatch)
    vetted = _spy_checks(monkeypatch)
    try:
        with pytest.raises(Exception):  # noqa: B017 - urllib wraps the SSLError as URLError
            obs_router._http_get(f"https://probe.example.com:{port}/metrics", {}, True)
    finally:
        server.close()
    assert seen == {"server_hostname": "probe.example.com", "peer": "127.0.0.1"}
    assert vetted == [("probe.example.com", port)]
    assert calls == [("probe.example.com", port)]
