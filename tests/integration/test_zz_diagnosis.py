"""Temporary: shows what happens to the alias after the tunnel drops. Removed again before review."""

import subprocess
import time

import pytest

from integration.test_vpn_killswitch import _SERVER, TEST_ALPINE, _custom, _sh, _wait_healthy, lab  # noqa: F401
from integration.test_qbittorrent_ipv6_announce_capture import QBIT

pytestmark = [pytest.mark.linux, pytest.mark.docker, pytest.mark.docker_heavy]


def test_diagnosis(lab):  # noqa: F811
    out = []
    t0 = time.time()

    def note(what, c, cmd):
        code, text = _sh(c, cmd)
        out.append(f"--- {time.time() - t0:.1f}s {what}: {cmd} -> {code}\n{text}")

    lab.client.images.pull(TEST_ALPINE)
    server = lab.start(TEST_ALPINE, "cs-test-vpn-wgserver", command=["sleep", "600"], network=lab.net.name,
                       cap_add=["NET_ADMIN"], sysctls={"net.ipv4.ip_forward": "1"})  # fmt: skip
    _, keys = _sh(server, _SERVER)
    pub, priv = keys.split()[-2:]
    peer = lab.peer()
    note("peer without VPN", peer, "ping -c 1 -W 3 1.1.1.1")
    note("peer without VPN", peer, "nc -z -w 3 1.1.1.1 443")
    note("peer without VPN", peer, "cat /etc/resolv.conf")
    gluetun = lab.gluetun(_custom(lab.ip(server), pub), priv)
    out.append(f"healthy: {_wait_healthy(gluetun)}")
    probe = lab.probe(gluetun)
    names = f"nslookup {peer.name}; echo A; nslookup -type=a {peer.name}; echo AAAA; nslookup -type=aaaa {peer.name}; ping -c 1 -W 2 {peer.name}"
    note("up", probe, "cat /etc/resolv.conf")
    note("up", probe, names)
    note("up", probe, f"nslookup {peer.name}")
    _sh(server, "ip link set wg0 down")
    out.append(f"--- {time.time() - t0:.1f}s tunnel down")
    note("down", probe, f"nslookup {peer.name}")
    note("down", probe, "nslookup example.net")
    for _ in range(8):
        note("down", probe, f"nslookup {peer.name}")
        note("down", probe, "cat /etc/resolv.conf")
        time.sleep(5)
    note("down", probe, names)
    out.append(gluetun.logs(timestamps=True).decode(errors="replace"))
    for cmd in (["docker", "pull", QBIT], ["df", "-h", "/"]):
        done = subprocess.run(cmd, capture_output=True, text=True, check=False)
        out.append(f"--- {cmd} -> {done.returncode}\n{done.stdout[-600:]}{done.stderr[-600:]}")
    pytest.fail("\n".join(out), pytrace=False)
