"""The listener probe against real sockets on 127.0.0.1 (Linux only; skipped elsewhere)."""

import ipaddress
import socket
from pathlib import Path

import pytest

from stackhull.core.checks import SystemHostProbe
from stackhull.net.ports import HostListenerProbe, parse_proc

pytestmark = pytest.mark.linux


def _held(port, listeners):
    return [x for x in listeners if x.port == port and x.ip == ipaddress.ip_address("127.0.0.1")]


def test_a_real_listener_is_seen_by_ss_and_by_proc():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    port = s.getsockname()[1]
    try:
        assert _held(port, HostListenerProbe(SystemHostProbe()).listeners())
        files = {
            n: Path(f"/proc/net/{n}").read_text(encoding="utf-8")
            for n in ("tcp", "tcp6", "udp", "udp6")
        }
        assert _held(port, parse_proc(files))
    finally:
        s.close()
    assert not _held(port, HostListenerProbe(SystemHostProbe()).listeners())
