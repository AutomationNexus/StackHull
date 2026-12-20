"""Built-in remote access: the setting, the guard, the listener's lifecycle, the API, the CLI and the doctor."""

from __future__ import annotations

import asyncio
import dataclasses
import errno
import ipaddress
import http.client
import json
import socket
import threading
import time
from types import SimpleNamespace

import pytest
from _api_helpers import make_api
from _auth_helpers import PASSWORD, Browser, freeze, setup_admin
from _render_helpers import settings as configured_settings
from starlette.requests import HTTPConnection
from fastapi.testclient import TestClient
from pydantic import ValidationError

from stackhull.api import auth as api_auth
from stackhull.api import deps
from stackhull.api.hosts import HostPolicy
from stackhull.api.listeners import ListenOpts, RemoteAccessSupervisor, _remote_server
from stackhull.api.remote_access import RemoteAccessGuard, guarded_protocol
from stackhull.cli.commands import edge as edge_cli
from stackhull.core import remote_access, runtime_state
from stackhull.core.checks import run_checks
from stackhull.core.settings import EdgeSettings, RemoteAccessSettings

EDGE = "192.168.1.1"  # the other site's edge proxy
LAN = "192.168.1.10"  # this host's LAN address
REMOTE = f"http://{LAN}:9444"
PANEL = "hub.example.com"
ON = {"enabled": True, "bind": LAN, "port": 9444, "allow": [EDGE]}


@pytest.fixture(autouse=True)
def _clean():
    yield
    api_auth.set_peer_source(None)


# ------------------------------------------------------------------ the setting


def test_the_setting_is_off_by_default():
    ra = EdgeSettings().remote_access
    assert (ra.enabled, ra.bind, ra.port, ra.allow) == (False, None, 9444, [])


@pytest.mark.parametrize("value, why", [
    ({"enabled": True, "allow": [EDGE]}, "bind: required"),
    ({"enabled": True, "bind": LAN}, "at least one edge address"),
    ({"bind": "127.0.0.1"}, "not a unicast LAN address"),
    ({"bind": "0.0.0.0"}, "not a unicast LAN address"),  # noqa: S104
    ({"bind": "224.0.0.1"}, "not a unicast LAN address"),
    ({"bind": "240.0.0.1"}, "not a unicast LAN address"),
    ({"bind": "169.254.1.1"}, "not a unicast LAN address"),
    ({"allow": ["127.0.0.1"]}, "not a unicast, non-loopback"),
    ({"allow": [EDGE, EDGE]}, "listed twice"),
    ({"bind": LAN, "allow": [LAN]}, "own address"),
    ({"bind": "203.0.113.10"}, "needs allow_public"),
    ({"allow": ["198.51.100.1"]}, "needs allow_public"),
    ({"port": 80}, "greater than or equal to 1024"),
    ({"port": 70000}, "less than or equal to 65535"),
    ({"bind": "2001:db8::1"}, "IPv4"),
])
def test_the_setting_refuses(value, why):
    with pytest.raises(ValidationError, match=why):
        RemoteAccessSettings(**value)


def test_a_public_address_needs_allow_public_and_cgnat_is_private():
    ra = RemoteAccessSettings(enabled=True, bind="203.0.113.10", allow=["198.51.100.1"], allow_public=True)
    assert ra.allow_public
    assert RemoteAccessSettings(enabled=True, bind="100.64.0.10", allow=["10.0.0.1", "172.16.0.1"]).enabled


def test_stored_settings_with_the_default_port_on_an_edge_port_still_load():
    """An install from before remote access may use 9444 for the edge: its settings load while it is off."""
    assert EdgeSettings.model_validate({"https_port": 9444}).https_port == 9444
    assert EdgeSettings.model_validate({"tcp_entrypoints": {"smtp": 9444}}).remote_access.port == 9444
    assert RemoteAccessSettings(port=8800).port == 8800  # the running manager port is checked by conflict()


def test_the_port_must_not_be_an_edge_port():
    with pytest.raises(ValidationError, match="already used by the edge"):
        EdgeSettings(https_port=9444, remote_access=ON)
    with pytest.raises(ValidationError, match="already used by the edge"):
        EdgeSettings(tcp_entrypoints={"smtp": 9444}, remote_access=ON)


def test_conflict_names_the_bridge_gateway_and_the_manager_port():
    base = configured_settings()  # the network: 172.30.0.0/24, gateway 172.30.0.1

    def with_ra(**kw):
        ra = RemoteAccessSettings(**{**ON, **kw})
        return base.model_copy(update={"edge": base.edge.model_copy(update={"remote_access": ra})})

    assert remote_access.conflict(with_ra(), 8800) is None
    assert "gateway" in remote_access.conflict(with_ra(bind="172.30.0.1"), 8800)
    assert "inside the StackHull network" in remote_access.conflict(
        with_ra(bind="172.30.0.9"), 8800)
    assert "manager's own port" in remote_access.conflict(with_ra(port=9444), 9444)
    stack = [ipaddress.IPv4Network("10.89.0.0/24")]
    assert "inside a StackHull network" in remote_access.conflict(with_ra(bind="10.89.0.1"), 8800, nets=stack)
    assert "Docker bridge" in remote_access.conflict(with_ra(bind="172.17.0.1", allow=[EDGE]), 8800,
                                                     addrs={"172.17.0.1": "docker0"})  # fmt: skip
    assert "inside a StackHull network" in remote_access.conflict(with_ra(allow=["10.89.0.7"]), 8800, nets=stack)
    assert "inside a StackHull network" in remote_access.conflict(with_ra(allow=["172.30.0.1"]), 8800)
    own = {LAN: "eth0", "192.168.1.11": "eth1"}
    assert "this host's own" in remote_access.conflict(with_ra(allow=["192.168.1.11"]), 8800, addrs=own)
    assert remote_access.conflict(with_ra(), 8800, nets=stack, addrs=own) is None


def test_a_macvlan_extra_network_on_the_lan_is_not_a_stackhull_network(api):
    from stackhull.core.remote_access import stackhull_subnets

    api.rt.store.update("network", {"extra_networks": [
        {"name": "lan", "driver": "macvlan", "parent": "eth0", "v4_subnet": "192.168.1.0/24"},
        {"name": "side", "v4_subnet": "10.90.0.0/24"}]}, actor="operator")  # fmt: skip
    nets = stackhull_subnets(api.rt.settings, api.rt.db)
    assert ipaddress.IPv4Network("10.90.0.0/24") in nets
    assert all(ipaddress.IPv4Address(LAN) not in n for n in nets)
    settings = api.rt.settings.model_copy(update={"edge": EdgeSettings(remote_access=ON)})
    assert remote_access.conflict(settings, 8800, nets=nets) is None  # the LAN bind and edge stay usable


def test_host_v4_reads_ip_json_and_tolerates_a_failing_probe():
    class H:
        def ip_json(self, *args):
            return [{"ifname": "eth0", "addr_info": [{"local": LAN}]}, {"ifname": "docker0", "addr_info": [
                {"local": "172.17.0.1"}]}]  # fmt: skip

    assert remote_access.host_v4(H()) == {LAN: "eth0", "172.17.0.1": "docker0"}
    assert remote_access.host_v4(object()) == {}


def test_suggest_bind_never_picks_a_public_address(monkeypatch):
    class Sock:
        def __init__(self, addr):
            self.addr = addr

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def connect(self, target):
            pass

        def getsockname(self):
            return (self.addr, 5)

    for addr, want in ((LAN, LAN), ("203.0.113.10", None), ("100.64.1.2", "100.64.1.2")):
        monkeypatch.setattr(remote_access.socket, "socket", lambda *a, addr=addr: Sock(addr))
        assert remote_access.suggest_bind() == want


# ------------------------------------------------------------------ the guard (unit, a recording app)


class Recorder:
    def __init__(self):
        self.scopes = []

    async def __call__(self, scope, receive, send):
        self.scopes.append(scope)
        if scope["type"] == "websocket":
            await send({"type": "websocket.accept"})
            await send({"type": "websocket.close", "code": 1000})
            return
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"ok"})


def guard(allow=frozenset({EDGE})):
    policy = HostPolicy()
    policy.refresh(configured_settings().model_copy(update={"edge": EdgeSettings(panel_hosts=[PANEL])}))
    policy.ingest_hosts = frozenset({"ingest.example.com"})
    inner = Recorder()
    return RemoteAccessGuard(inner, lambda: allow, policy), inner


def headers(scope):
    return {k.decode(): v.decode() for k, v in scope["headers"]}


def test_a_peer_outside_allow_gets_a_bare_403():
    g, inner = guard()
    r = TestClient(g, base_url=REMOTE, client=("192.168.1.99", 5000)).get("/", headers={"Host": PANEL})
    assert (r.status_code, r.content) == (403, b"") and not inner.scopes


def test_an_empty_allow_fails_closed():
    g, inner = guard(frozenset())
    assert TestClient(g, base_url=REMOTE, client=(EDGE, 5000)).get("/", headers={"Host": PANEL}).status_code == 403
    assert not inner.scopes


@pytest.mark.parametrize("host", [f"{LAN}:9444", "other.example.com", "", "evil.hub.example.com"])
def test_a_host_the_panel_does_not_answer_gets_400(host):
    g, inner = guard()
    r = TestClient(g, base_url=REMOTE, client=(EDGE, 5000)).get("/", headers={"Host": host})
    assert (r.status_code, r.content) == (400, b"") and not inner.scopes


def test_an_allowed_request_gets_the_edge_headers_and_keeps_the_edge_xff():
    g, inner = guard()
    client = TestClient(g, base_url=REMOTE, client=(EDGE, 5000))
    r = client.get("/api/events", headers={"Host": f"{PANEL.upper()}:443", "X-Forwarded-For": "203.0.113.7",
                                           "X-Forwarded-Proto": "http", "X-Forwarded-Host": "spoof.example.org"})
    assert r.status_code == 200
    h = headers(inner.scopes[-1])
    assert h["host"] == PANEL and h["x-forwarded-host"] == PANEL
    assert (h["x-forwarded-proto"], h["x-forwarded-port"], h["x-forwarded-for"]) == ("https", "443", "203.0.113.7")
    assert sum(1 for k, _ in inner.scopes[-1]["headers"] if k == b"x-forwarded-for") == 1


def test_a_non_443_edge_port_is_kept_for_the_origin_check():
    g, inner = guard()
    client = TestClient(g, base_url=REMOTE, client=(EDGE, 5000))
    client.get("/", headers={"Host": f"{PANEL}:8443", "X-Forwarded-Port": "8443"})
    h = headers(inner.scopes[-1])
    assert (h["host"], h["x-forwarded-host"], h["x-forwarded-port"]) == (f"{PANEL}:8443", f"{PANEL}:8443", "8443")
    conn = HTTPConnection({**inner.scopes[-1], "headers": [*inner.scopes[-1]["headers"],
                                                           (b"origin", f"https://{PANEL}:8443".encode())]})  # fmt: skip
    api_auth.check_origin(conn)  # no raise: Origin matches https://<Host>
    client.get("/", headers={"Host": PANEL, "X-Forwarded-Port": "8443"})  # an edge that drops the port from Host
    assert headers(inner.scopes[-1])["host"] == f"{PANEL}:8443"
    client.get("/", headers={"Host": PANEL, "X-Forwarded-Port": "nope"})
    h = headers(inner.scopes[-1])
    assert (h["host"], h["x-forwarded-port"]) == (PANEL, "443")


@pytest.mark.parametrize("lines, want", [
    (["198.51.100.1", "203.0.113.7"], "203.0.113.7"),  # several header lines are one list
    (["198.51.100.1, 203.0.113.7"], "203.0.113.7"),
    (["203.0.113.7, not-an-address"], EDGE),  # a forged or broken last entry: the peer
    (["203.0.113.7, "], EDGE),
    (["2001:db8::7"], "2001:db8::7"),
])
def test_the_forwarded_for_is_the_last_parsable_entry_or_the_peer(lines, want):
    g, inner = guard()
    raw = [(b"host", PANEL.encode()), *((b"x-forwarded-for", v.encode()) for v in lines)]

    async def go():
        async def receive():
            return {"type": "http.request", "body": b""}

        async def send(message):
            pass

        await g({"type": "http", "client": (EDGE, 1), "headers": raw, "method": "GET", "path": "/"}, receive, send)

    asyncio.run(go())
    assert headers(inner.scopes[-1])["x-forwarded-for"] == want


def test_an_open_stream_ends_when_its_edge_is_no_longer_allowed():
    allow = {EDGE}
    policy = guard()[0].policy
    sent = []

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"a", "more_body": True})
        allow.clear()  # the operator removes the edge while the stream is open
        await send({"type": "http.response.body", "body": b"b", "more_body": True})
        raise AssertionError("never reached")

    g = RemoteAccessGuard(app, lambda: frozenset(allow), policy)

    async def go():
        async def receive():
            return {"type": "http.request", "body": b""}

        async def send(message):
            sent.append(message)

        await g({"type": "http", "client": (EDGE, 1), "headers": [(b"host", PANEL.encode())]}, receive, send)

    asyncio.run(go())
    assert [m.get("body") for m in sent] == [None, b"a"]  # the third message never left


def test_a_missing_xff_becomes_the_peer():
    g, inner = guard()
    TestClient(g, base_url=REMOTE, client=(EDGE, 5000)).get("/", headers={"Host": PANEL})
    assert headers(inner.scopes[-1])["x-forwarded-for"] == EDGE


def test_websockets_pass_for_the_edge_and_close_for_anyone_else():
    g, inner = guard()
    with TestClient(g, base_url=REMOTE, client=(EDGE, 5000)).websocket_connect("/api/ws", headers={"Host": PANEL}):
        pass
    assert inner.scopes[-1]["type"] == "websocket" and headers(inner.scopes[-1])["x-forwarded-proto"] == "https"
    g, inner = guard()
    with pytest.raises(Exception):  # noqa: B017  (the close is the refusal; starlette raises a disconnect)
        with TestClient(g, base_url=REMOTE, client=("192.168.1.99", 5000)).websocket_connect(
                "/api/ws", headers={"Host": PANEL}) as ws:
            ws.receive_text()
    assert not inner.scopes


def test_the_ingest_host_passes_the_guard():
    g, inner = guard()
    r = TestClient(g, base_url=REMOTE, client=(EDGE, 5000)).post(
        "/api/observe/ingest/metrics", headers={"Host": "ingest.example.com"}, content=b"x")
    assert r.status_code == 200 and inner.scopes[-1]["path"] == "/api/observe/ingest/metrics"


# ------------------------------------------------------------------ the guard on the real app (trust path)


@pytest.fixture
def api(cli, cheap_hash, monkeypatch):
    monkeypatch.setattr("stackhull.lifecycle.edge.traefik_addresses", lambda rt: frozenset())
    api = make_api(cli)
    api.rt.store.update("edge", {"panel_hosts": [PANEL]}, actor="operator")
    api_auth.set_peer_source(lambda: deps._edge_peers(api.rt))
    return api


def remote_client(api, peer=EDGE):
    allowed = lambda: remote_access.allowed(api.rt.settings)  # noqa: E731
    g = RemoteAccessGuard(api.app, allowed, api.app.state.host_policy)
    return TestClient(g, base_url=REMOTE, client=(peer, 40000), raise_server_exceptions=False)


def test_the_edge_is_trusted_only_while_remote_access_is_on_and_never_stored(api):
    from _api_helpers import BRIDGE

    api.rt.store.update("edge", {"remote_access": ON}, actor="operator")
    api_auth.invalidate_peer_cache()
    assert EDGE not in deps._edge_peers(api.rt)  # trusted on the remote listener only, never a global peer
    assert api.rt.settings.edge.panel_proxies == []  # never merged into the stored list
    bridge = api.client(base=BRIDGE, peer=(EDGE, 40000), token=False)
    assert bridge.get("/", headers={"Host": PANEL}).status_code == 403  # the same address on the bridge listener
    r = remote_client(api).get("/api/health", headers={"Host": PANEL, "X-Forwarded-For": "203.0.113.7"})
    assert r.status_code == 200 and r.headers.get("strict-transport-security")  # https via a trusted edge: HSTS
    r = remote_client(api).get("/", headers={"Host": PANEL})
    assert r.status_code != 403  # the bridge allowlist lets a trusted proxy reach the panel
    api.rt.store.update("edge", {"remote_access": {**ON, "enabled": False}}, actor="operator")
    api_auth.invalidate_peer_cache()
    assert EDGE not in deps._edge_peers(api.rt)
    assert remote_client(api).get("/api/health", headers={"Host": PANEL}).status_code == 403


def test_a_failing_docker_inspect_keeps_the_configured_panel_proxies(api, monkeypatch):
    def boom(rt):
        raise RuntimeError("docker is down")

    monkeypatch.setattr("stackhull.lifecycle.edge.traefik_addresses", boom)
    api.rt.store.update("edge", {"panel_proxies": ["192.168.1.2"]}, actor="operator")
    assert deps._edge_peers(api.rt) == frozenset({"192.168.1.2"})


def test_the_local_token_scrape_token_and_health_detail_are_refused_remotely(api):
    from _api_helpers import LOOPBACK

    api.rt.store.update("edge", {"remote_access": ON}, actor="operator")
    api_auth.invalidate_peer_cache()
    scrape = api.rt.secrets.generate("metrics_scrape_token", kind="token").reveal()
    remote = remote_client(api)
    host = {"Host": PANEL}
    assert remote.get("/api/settings", headers={**host, "Authorization": f"Bearer {api.token}"}).status_code == 401
    assert api.client(base=LOOPBACK).get("/api/settings").status_code == 200  # the same token works locally
    assert remote.get("/api/metrics", headers={**host, "Authorization": f"Bearer {scrape}"}).status_code == 401
    detail = api.client(base=LOOPBACK, token=False).get("/api/health").json()
    plain = remote.get("/api/health", headers={**host, "X-Forwarded-For": "127.0.0.1"}).json()
    assert set(plain) < set(detail)  # liveness only, even with a forged loopback client address


def test_the_client_address_is_the_edges_forwarded_one(api):
    api.rt.store.update("edge", {"remote_access": ON}, actor="operator")
    api_auth.invalidate_peer_cache()
    g, inner = guard()
    TestClient(g, base_url=REMOTE, client=(EDGE, 5000)).get(
        "/", headers={"Host": PANEL, "X-Forwarded-For": "198.51.100.1, 203.0.113.7"})
    conn = HTTPConnection(inner.scopes[-1])
    assert api_auth.client_ip(conn) == "203.0.113.7" and api_auth.request_is_https(conn)


def test_the_ingest_path_works_through_the_listener(api):
    api.rt.store.update("observe", {"ingest_hosts": ["ingest.example.com"]}, actor="operator")
    api.rt.store.update("edge", {"remote_access": ON}, actor="operator")
    api_auth.invalidate_peer_cache()
    r = remote_client(api).post("/api/observe/ingest/metrics", headers={"Host": "ingest.example.com"}, content=b"x")
    assert r.status_code not in (400, 403)  # the route answers (no agent token here)
    assert remote_client(api).get("/", headers={"Host": "ingest.example.com"}).status_code == 404  # ingest only


# ------------------------------------------------------------------ the connection layer


class FakeTransport:
    def __init__(self, peer):
        self.peer, self.aborted = peer, False

    def get_extra_info(self, name, default=None):
        return (self.peer, 5000) if name == "peername" else default

    def abort(self):
        self.aborted = True


class BaseProto(asyncio.Protocol):
    made = 0

    def connection_made(self, transport):
        type(self).made += 1


@pytest.mark.parametrize("peer, allow, aborted", [
    (EDGE, {EDGE}, False), ("192.168.1.99", {EDGE}, True), (EDGE, set(), True)])
def test_the_protocol_drops_a_foreign_peer_before_any_http(peer, allow, aborted):
    cls = guarded_protocol(BaseProto, lambda: frozenset(allow))
    t = FakeTransport(peer)
    cls().connection_made(t)
    assert t.aborted is aborted


def test_a_failing_allow_read_drops_the_connection():
    def boom():
        raise RuntimeError("settings unreadable")

    t = FakeTransport(EDGE)
    guarded_protocol(BaseProto, boom)().connection_made(t)
    assert t.aborted


def test_a_real_uvicorn_listener_serves_the_edge_and_drops_others():
    """End to end on 127.0.0.1 (standing in for the LAN address): allowed peer served, then dropped."""
    allow = {"v": frozenset({"127.0.0.1"})}
    inner = Recorder()
    policy = HostPolicy()
    policy.refresh(configured_settings().model_copy(update={"edge": EdgeSettings(panel_hosts=[PANEL])}))
    inner.state = SimpleNamespace(host_policy=policy)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = _remote_server(inner, sock, lambda: allow["v"])
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=lambda: loop.run_until_complete(server.serve(sockets=[sock])), daemon=True)
    thread.start()
    try:
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.01)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/", headers={"Host": PANEL})
        assert conn.getresponse().status == 200
        conn.close()
        allow["v"] = frozenset()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        with pytest.raises((ConnectionError, http.client.RemoteDisconnected, OSError)):
            conn.request("GET", "/", headers={"Host": PANEL})
            conn.getresponse()
        conn.close()
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
    assert len(inner.scopes) == 1


# ------------------------------------------------------------------ the supervisor


class FakeSock:
    def __init__(self, addr):
        self.addr, self.closed = addr, False

    def close(self):
        self.closed = True


class FakeServer:
    def __init__(self, app, sock):
        self.should_exit = False

    async def serve(self, sockets):
        while not self.should_exit:
            await asyncio.sleep(0.005)


class Factory:
    def __init__(self, fail=0, err=errno.EADDRNOTAVAIL):
        self.calls, self.fail, self.err = [], fail, err

    def __call__(self, host, port):
        self.calls.append((host, port))
        if len(self.calls) <= self.fail:
            raise OSError(self.err, "Cannot assign requested address" if self.err == errno.EADDRNOTAVAIL
                          else "Address already in use")
        return FakeSock((host, port))


def runtime_with(ra=None):
    base = configured_settings()
    store = SimpleNamespace(listeners=[])
    store.add_listener = store.listeners.append
    store.remove_listener = store.listeners.remove
    rt = SimpleNamespace(settings=base, store=store, db=None, bootstrap=SimpleNamespace(port=8800))
    if ra is not None:
        set_ra(rt, ra)
    return rt


def set_ra(rt, ra):
    rt.settings = rt.settings.model_copy(update={"edge": EdgeSettings(remote_access=ra)})
    for fn in rt.store.listeners:
        fn("edge", ["remote_access"], "operator")


async def until(predicate, timeout=3.0):
    end = asyncio.get_running_loop().time() + timeout
    while not predicate():
        assert asyncio.get_running_loop().time() < end, "timed out"
        await asyncio.sleep(0.005)


@pytest.fixture
def records(monkeypatch):
    got = []
    monkeypatch.setattr(remote_access, "record", lambda db, value: got.append(value))
    return got


def sup_for(rt, factory):
    app = SimpleNamespace(state=SimpleNamespace(bridge_up=False, remote_access=None))
    opts = ListenOpts(8800, factory, retry=0.01, remote_server_factory=lambda a, s: FakeServer(a, s))
    return RemoteAccessSupervisor(app, rt, opts), app, opts


def test_off_binds_nothing(records):
    factory = Factory()

    async def scenario():
        sup, app, _ = sup_for(runtime_with(), factory)
        sup.start()
        await asyncio.sleep(0.05)
        assert sup.server is None and app.state.remote_access is None
        await sup.stop()

    asyncio.run(scenario())
    assert factory.calls == [] and records == []


def test_the_record_is_refreshed_while_on_and_cleared_at_stop(records, monkeypatch):
    monkeypatch.setattr(remote_access, "REFRESH_SECONDS", 0)
    on = {"bound": True, "bind": LAN, "port": 9444, "error": None}

    async def scenario():
        sup, _, _ = sup_for(runtime_with(ON), Factory())
        sup.start()
        await until(lambda: records.count(on) >= 3)  # the same state, re-recorded: a fresh heartbeat
        await sup.stop()

    asyncio.run(scenario())
    assert records[-1] is None


def test_stop_unregisters_the_settings_listener(records):
    from stackhull.core.settings import SettingsStore

    calls = []
    store = SettingsStore.__new__(SettingsStore)
    store._listeners = []
    store.add_listener(calls.append)
    store.remove_listener(calls.append)
    store.remove_listener(calls.append)  # not registered: nothing happens
    assert store._listeners == []

    async def scenario():
        rt = runtime_with(ON)
        sup, _, _ = sup_for(rt, Factory())
        sup.start()
        assert rt.store.listeners == [sup._on_settings]
        await sup.stop()
        assert rt.store.listeners == []

    asyncio.run(scenario())


def test_a_dropped_listener_aborts_its_open_connections(records):
    class Transport:
        aborted = False

        def abort(self):
            self.aborted = True

    transport = Transport()

    class Server(FakeServer):
        def __init__(self, app, sock):
            super().__init__(app, sock)
            self.server_state = SimpleNamespace(connections=[SimpleNamespace(transport=transport)])

    async def scenario():
        rt = runtime_with(ON)
        sup, _, opts = sup_for(rt, Factory())
        opts.remote_server_factory = Server
        sup.start()
        await until(lambda: sup.server is not None)
        set_ra(rt, {**ON, "enabled": False})
        await until(lambda: sup.server is None)
        await sup.stop()

    asyncio.run(scenario())
    assert transport.aborted


def test_enable_rebind_disable_follow_the_setting(records):
    factory = Factory()
    rt = runtime_with()

    async def scenario():
        sup, app, opts = sup_for(rt, factory)
        sup.start()
        set_ra(rt, ON)
        await until(lambda: sup.server is not None)
        assert app.state.remote_access == {"bound": True, "bind": LAN, "port": 9444, "error": None}
        assert sup.allowed() == frozenset({EDGE}) and sup.server in opts.peers
        first = sup._sock
        set_ra(rt, {**ON, "port": 9555})
        await until(lambda: sup._endpoint == (LAN, 9555))
        assert first.closed
        set_ra(rt, {**ON, "port": 9555, "allow": ["192.168.1.2"]})  # same endpoint: no rebind, new allow at once
        await asyncio.sleep(0.05)
        assert sup._endpoint == (LAN, 9555) and sup.allowed() == frozenset({"192.168.1.2"})
        set_ra(rt, {**ON, "enabled": False})
        await until(lambda: sup.server is None and app.state.remote_access is None)
        assert sup.allowed() == frozenset()
        await sup.stop()

    asyncio.run(scenario())
    assert factory.calls == [(LAN, 9444), (LAN, 9555)]
    assert records[0]["bound"] and records[-1] is None


def test_a_bind_failure_is_retried_never_raised(records, caplog):
    factory = Factory(fail=3, err=errno.EADDRINUSE)

    async def scenario():
        sup, app, _ = sup_for(runtime_with(ON), factory)
        sup.start()
        await until(lambda: app.state.remote_access is not None)
        assert app.state.remote_access["bound"] is False and "in use" in app.state.remote_access["error"]
        await until(lambda: sup.server is not None)
        await until(lambda: len(records) >= 2)  # the bound state is recorded before stop clears it
        await sup.stop()

    with caplog.at_level("DEBUG", logger="stackhull.api.listeners"):
        asyncio.run(scenario())
    assert len([r for r in caplog.records if r.levelname == "WARNING"]) == 1
    assert records[0]["bound"] is False and records[-2]["bound"] is True and records[-1] is None  # cleared at stop


def test_a_clash_with_the_gateway_is_not_bound(records):
    factory = Factory()

    async def scenario():
        sup, app, _ = sup_for(runtime_with({**ON, "bind": "172.30.0.1"}), factory)
        sup.start()
        await until(lambda: app.state.remote_access is not None)
        assert "gateway" in app.state.remote_access["error"]
        await sup.stop()

    asyncio.run(scenario())
    assert factory.calls == []


# ------------------------------------------------------------------ the API and re-auth


def test_the_status_route(api, monkeypatch):
    monkeypatch.setattr(remote_access, "suggest_bind", lambda: LAN)
    s = api.client().get("/api/edge/remote-access").json()
    assert (s["enabled"], s["bound"], s["error"], s["suggested_bind"]) == (False, False, None, LAN)
    assert s["route_hints"] == ["hull routes add hub http://192.168.1.10:9444 --auth sso   # serves hub.example.com "
                                "on an edge site whose domain is example.com"]
    api.rt.store.update("edge", {"remote_access": ON}, actor="operator")
    s = api.client().get("/api/edge/remote-access").json()
    assert (s["enabled"], s["bound"], s["error"]) == (True, False, "not bound yet")
    api.app.state.remote_access = {"bound": True, "bind": LAN, "port": 9444, "error": None}
    s = api.client().get("/api/edge/remote-access").json()
    assert (s["bound"], s["allow"], s["hosts"][-1]) == (True, [EDGE], PANEL)
    assert api.client(token=False).get("/api/edge/remote-access").status_code == 401


def test_a_put_that_clashes_with_the_gateway_is_refused(api):
    r = api.client().put("/api/settings/edge", json={"remote_access": {**ON, "bind": "172.30.0.1"}})
    assert r.status_code == 422 and "gateway" in r.json()["message"]
    assert not api.rt.settings.edge.remote_access.enabled


def test_a_remote_access_change_needs_a_recent_reauth(api, monkeypatch):
    setup_admin(api)
    clock = freeze(monkeypatch)
    b = Browser(api)
    b.login()
    clock.advance(seconds=301)
    r = b.request("PUT", "/api/settings/edge", json={"remote_access": ON})
    assert (r.status_code, r.json()["code"]) == (403, "reauth_required")
    r = b.request("PUT", "/api/settings/edge", json={"remote_access": api.rt.settings.edge.remote_access.model_dump(
        mode="json")})
    assert r.status_code == 200  # an unchanged value needs none
    assert b.post("/api/auth/reauth", {"password": PASSWORD}).status_code == 200
    assert b.request("PUT", "/api/settings/edge", json={"remote_access": ON}).status_code == 200
    assert api.rt.settings.edge.remote_access.enabled


# ------------------------------------------------------------------ the CLI


@pytest.fixture
def run(cli, cheap_hash, monkeypatch):
    monkeypatch.setattr(remote_access, "suggest_bind", lambda: LAN)
    monkeypatch.setattr(edge_cli, "_BIND_WAIT", 0.0)
    cli.build()
    return cli


def test_cli_enable_picks_the_lan_address_adds_hosts_and_prints_the_route(run, capsys):
    assert run.run("edge", "remote-access", "enable", "--from", EDGE, "--host", "Hub.Example.com.") == 0
    out = capsys.readouterr().out
    assert f"binding {LAN}" in out and "hull routes add hub http://192.168.1.10:9444 --auth sso" in out
    assert "whose domain is example.com" in out
    ra = run.rt.settings.edge.remote_access
    assert (ra.enabled, str(ra.bind), ra.port, [str(a) for a in ra.allow]) == (True, LAN, 9444, [EDGE])
    assert run.rt.settings.edge.panel_hosts == [PANEL] and run.rt.settings.edge.panel_proxies == []
    assert run.run("edge", "remote-access", "status", "--json") == 1  # on, but no listener in this process
    s = json.loads(capsys.readouterr().out)
    assert s["enabled"] and not s["bound"] and s["allow"] == [EDGE]
    assert run.run("edge", "remote-access", "enable", "--port", "9555") == 0  # keeps allow and bind
    assert run.rt.settings.edge.remote_access.port == 9555
    assert run.run("edge", "remote-access", "disable") == 0
    ra = run.rt.settings.edge.remote_access
    assert not ra.enabled and [str(a) for a in ra.allow] == [EDGE]
    capsys.readouterr()
    assert run.run("edge", "remote-access", "disable") == 0
    assert "already off" in capsys.readouterr().out
    assert run.run("edge", "remote-access", "status") == 0
    assert "remote access: off" in capsys.readouterr().out


def test_cli_enable_needs_an_edge_address(run, capsys):
    assert run.run("edge", "remote-access", "enable") == 2
    assert "--from" in capsys.readouterr().err
    assert run.run("edge", "remote-access", "enable", "--from", "edge.example.com") == 2
    assert "'edge.example.com' is not an IPv4 address" in capsys.readouterr().err
    assert run.run("edge", "remote-access", "enable", "--from", EDGE, "--host", "hub") == 2
    assert "'hub' is not a host name" in capsys.readouterr().err
    assert not run.rt.settings.edge.remote_access.enabled


def test_cli_public_addresses_need_allow_public_and_no_public_default(run, capsys, monkeypatch):
    assert run.run("edge", "remote-access", "enable", "--from", "198.51.100.1") == 2
    assert "allow_public" in capsys.readouterr().err
    assert not run.rt.settings.edge.remote_access.enabled
    assert run.run("edge", "remote-access", "enable", "--from", "198.51.100.1", "--allow-public") == 0
    ra = run.rt.settings.edge.remote_access
    assert ra.enabled and ra.allow_public and [str(a) for a in ra.allow] == ["198.51.100.1"]
    assert run.run("edge", "remote-access", "enable", "--port", "9555") == 0  # allow_public is kept
    assert run.rt.settings.edge.remote_access.allow_public
    assert run.run("edge", "remote-access", "enable", "--from", EDGE, "--no-allow-public") == 0
    assert not run.rt.settings.edge.remote_access.allow_public  # cleared again
    assert run.run("edge", "remote-access", "enable", "--from", "198.51.100.1", "--no-allow-public") == 2
    capsys.readouterr()
    rows = run.rt.db.connection().execute(
        "SELECT detail_json FROM activity WHERE action = 'edge.remote_access' ORDER BY id").fetchall()
    last = json.loads(rows[-1]["detail_json"])
    assert (last["before"]["allow_public"], last["after"]["allow_public"], last["after"]["allow"]) == (
        True, False, [EDGE])
    monkeypatch.setattr(remote_access, "suggest_bind", lambda: None)  # only a public default route
    run.rt.store.update("edge", {"remote_access": {}}, actor="operator")
    capsys.readouterr()
    assert run.run("edge", "remote-access", "enable", "--from", EDGE) == 2
    assert "a public one is never picked" in capsys.readouterr().err


def test_cli_enable_surfaces_a_refused_address(run, capsys):
    assert run.run("edge", "remote-access", "enable", "--from", "127.0.0.1") == 2
    assert "not a unicast, non-loopback" in capsys.readouterr().err


# ------------------------------------------------------------------ the doctor


class Host:
    def __init__(self, legacy=False):
        self.legacy = legacy

    def run(self, argv):
        return (0, "active") if self.legacy else (3, "inactive")


def doctor(rt, legacy=False):
    ctx = dataclasses.replace(rt.check_context, host=Host(legacy))
    return run_checks(ctx, phase="doctor", ids=[remote_access.CHECK_ID])


def test_doctor_is_silent_when_off_and_names_a_hand_made_proxy(api):
    assert doctor(api.rt) == []
    [res] = doctor(api.rt, legacy=True)
    assert res.status == "info" and "remote-access enable" in res.hint


def test_doctor_warns_until_bound_then_is_ok(api):
    api.rt.store.update("edge", {"remote_access": ON}, actor="operator")
    [res] = doctor(api.rt)
    assert res.status == "warn" and "not bound yet" in res.summary
    runtime_state.put(api.rt.db, remote_access.KEY, {"bound": False, "bind": LAN, "port": 9444,
                                                     "error": "Address already in use"})
    [res] = doctor(api.rt, legacy=True)
    assert res.status == "warn" and "hull-panel-proxy.service" in res.hint
    remote_access.record(api.rt.db, {"bound": True, "bind": LAN, "port": 9444, "error": None})
    [res] = doctor(api.rt)
    assert res.status == "ok" and EDGE in res.summary
    [res] = doctor(api.rt, legacy=True)
    assert res.status == "info" and "disable --now" in res.hint
    runtime_state.put(api.rt.db, remote_access.KEY, {"bound": True, "bind": LAN, "port": 9444, "error": None,
                                                     "at": time.time() - remote_access.STALE_SECONDS - 1})
    [res] = doctor(api.rt)
    assert res.status == "warn" and "not bound yet" in res.summary  # a stopped process's record is stale


def test_doctor_warns_on_a_public_address(api):
    api.rt.store.update("edge", {"remote_access": {**ON, "allow": ["198.51.100.1"], "allow_public": True}},
                        actor="operator")  # fmt: skip
    remote_access.record(api.rt.db, {"bound": True, "bind": LAN, "port": 9444, "error": None})
    [res] = doctor(api.rt)
    assert res.status == "warn" and "198.51.100.1" in res.summary


# ------------------------------------------------------------------ the session across the edge hop


def test_the_remote_panel_session_survives_the_edge_and_the_edge_sso_does_not(api):
    """Browser -> edge forwardAuth filter -> remote listener: login, an authenticated call and a logout work."""
    from _auth_helpers import USER, cookies_of

    setup_admin(api)
    api.rt.store.update("edge", {"domain": "example.com", "panel_host": "hub", "panel_hosts": [], "remote_access": ON},
                        actor="operator")  # fmt: skip
    api_auth.invalidate_peer_cache()
    edge_sso = "hull_sso=the-edge-sites-session"  # Domain=.example.com: the browser sends it to every host
    jar: dict[str, str] = {}
    client = remote_client(api)

    def call(method, path, **kw):
        sent = "; ".join([edge_sso, "theme=dark", *(f"{k}={v}" for k, v in jar.items())])
        cookie = api_auth.filter_cookie_header([sent])  # what the edge's forwardAuth hands Traefik
        assert "hull_sso" not in cookie and "theme=dark" in cookie
        headers = {"Host": PANEL, "Cookie": cookie, "X-Forwarded-For": "203.0.113.7", **kw.pop("headers", {})}
        if "hull_csrf" in jar:
            headers.setdefault("X-CSRF-Token", jar["hull_csrf"])
        r = client.request(method, path, headers=headers, **kw)
        for name, morsel in cookies_of(r).items():
            assert name != "hull_sso", "a remote panel never sets or clears the edge's domain-wide cookie"
            if morsel.value:
                jar[name] = morsel.value
            else:
                jar.pop(name, None)
        return r

    assert call("GET", "/api/settings").status_code == 401
    r = call("POST", "/api/auth/login", json={"username": USER, "password": PASSWORD})
    assert r.status_code == 200, r.text
    assert {"hull_admin", "hull_csrf"} <= set(jar)
    assert call("GET", "/api/settings").status_code == 200  # the session arrived through the filter
    assert call("POST", "/api/auth/logout").status_code == 204  # a mutation: the CSRF pair arrived too
    assert call("GET", "/api/settings").status_code == 401
    assert api_auth.filter_cookie_header([f"{edge_sso}; a=1", "HULL_SSO=x"]) == "a=1"  # never to a backend


class _AnswersEverything:
    def run(self, argv):
        return (0, "")  # a probe that answers every command alike, like the e2e fake host


def test_doctor_does_not_take_a_blank_zero_exit_for_a_running_hand_made_proxy(api):
    ctx = dataclasses.replace(api.rt.check_context, host=_AnswersEverything())
    assert run_checks(ctx, phase="doctor", ids=[remote_access.CHECK_ID]) == []
