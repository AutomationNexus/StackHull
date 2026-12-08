import json
import re
import socket
import subprocess
import sys

import pytest

from stackhull.core.settings import NetworkSettings, Settings
from stackhull.docker.controller import MANAGED_LABEL, Docker
from stackhull.docker.fake import FakeDocker
from stackhull.docker.images import HELPER_IMAGES, helper_image
from stackhull.net import probe_v6
from stackhull.net.ipam import ULA_WARNING
from stackhull.net.probe_v6 import ProbeRun, classify, parse_probe_output, run_probe

IP = re.compile(r"(\d{1,3}\.){3}\d{1,3}|[0-9a-f]{0,4}(:[0-9a-f]{0,4}){2,}", re.I)


def out(libc="musl", first="v6", v6=1, v4=1, egress=True, egress_v4=True, error=None):
    return {"libc": libc, "first_family": first, "v6_addrs": v6, "v4_addrs": v4,
            "egress": egress, "egress_v4": egress_v4, "error": error}  # fmt: skip


def run_of(libc="musl", output=None, **kw):
    return ProbeRun(libc, helper_image(f"probe-{libc}"), output=output, exit_code=kw.pop("exit_code", 0), **kw)


def settings(mode="nat66", target=None):
    v6 = {"nat66": "2001:db8:1:2:3::/80", "ula": "fd12:3456:789a::/80", "off": None}[mode]
    return Settings(network=NetworkSettings(v4_subnet="10.89.0.0/24", v6_mode=mode, v6_subnet=v6,
                                         probe_target=target))


def test_pins_are_python_alpine_and_slim():
    assert "python:3.12" in helper_image("probe-musl") and "alpine" in helper_image("probe-musl")
    assert "python:3.12" in helper_image("probe-glibc") and "slim" in helper_image("probe-glibc")
    assert {"probe-musl", "probe-glibc"} <= set(HELPER_IMAGES)


@pytest.mark.parametrize(
    ("libc", "o", "mode", "status", "needle"),
    [
        ("musl", out(), "nat66", "ok", "preferred"),
        ("glibc", out("glibc", "v4"), "nat66", "warn", "prefer IPv4"),
        ("glibc", out("glibc", "v4"), "routed", "warn", "prefer IPv4"),
        ("musl", out("musl", "v4"), "ula", "ok", ULA_WARNING),
        ("glibc", out("glibc", "v6"), "ula", "ok", "egress works"),
        ("musl", out(egress=False), "nat66", "fail", "egress failed"),
        ("musl", out(egress=False), "routed", "fail", "egress failed"),
        ("musl", out(v6=0, first="v4", egress=False), "nat66", "warn", "AAAA"),
        ("musl", out("glibc"), "nat66", "fail", "not musl"),
    ],
)  # fmt: skip
def test_classify_table(libc, o, mode, status, needle):
    res = classify(run_of(libc, o), mode)
    assert res.id == f"ipv6.probe.{libc}" and res.status == status
    assert needle in res.summary or needle in (res.hint or "")
    assert set(res.data) >= {"egress", "first_family", "egress_v4", "libc", "image_digest"}
    assert res.data["image_digest"].startswith("sha256:")


def test_egress_hint_depends_on_mode():
    nat = classify(run_of(output=out(egress=False)), "nat66")
    routed = classify(run_of(output=out(egress=False)), "routed")
    assert "masquerade" in nat.hint and "return route" in routed.hint


def test_failures_unparseable_timeout_exit():
    assert "no parseable output" in classify(run_of(output=None), "nat66").summary
    timeout = classify(run_of(timed_out=True, exit_code=None), "nat66")
    assert timeout.status == "fail" and "timed out" in timeout.summary
    nonzero = classify(run_of(output=out(), exit_code=2), "nat66")
    assert nonzero.status == "fail" and "exit code 2" in nonzero.summary


def test_off_is_ok_and_starts_no_container():
    docker = FakeDocker()
    run = run_probe(docker, "musl", settings("off"))
    res = classify(run, "off")
    assert res.status == "ok" and res.data["skipped"] is True
    assert not [c for c in docker.calls if c.method == "run_oneshot"]


def test_run_probe_arguments_and_parse():
    docker = FakeDocker()
    image = helper_image("probe-glibc")
    docker.script_oneshot(image, "noise\n" + json.dumps(out("glibc")) + "\n")
    run = run_probe(docker, "glibc", settings())
    assert run.output["libc"] == "glibc" and classify(run, "nat66").status == "ok"
    (call,) = [c for c in docker.calls if c.method == "run_oneshot"]
    a = call.args
    assert a["image_ref"] == image and a["network"] == "stackhull"
    assert a["user"] == "65534:65534"
    assert a["labels"] == {MANAGED_LABEL: "true", "io.stackhull.probe": "ipv6"}
    assert a["argv"][:3] == ["python3", "-c", probe_v6.PROBE_SCRIPT]
    assert a["argv"][3:] == ["www.google.com", "443"]


def test_custom_and_invalid_probe_target():
    docker = FakeDocker()
    run_probe(docker, "musl", settings(target="probe.example.com:8443"))
    assert docker.calls[-1].args["argv"][3:] == ["probe.example.com", "8443"]
    bad = run_probe(FakeDocker(), "musl", settings(target="no port here"))
    assert classify(bad, "nat66").status == "fail"


def test_parse_whitelists_and_sanitises():
    raw = {**out(error="OSError at 192.0.2.1!"), "addr": "192.0.2.1"}
    parsed = parse_probe_output(json.dumps(raw))
    assert "addr" not in parsed and parsed["error"] == "invalid"
    assert IP.search(json.dumps(parsed)) is None
    assert parse_probe_output(json.dumps(out(error="TimeoutError")))["error"] == "TimeoutError"
    assert parse_probe_output("garbage") is None
    assert parse_probe_output(json.dumps({"libc": "musl"})) is None
    assert parse_probe_output(json.dumps(out(first="v5"))) is None


def test_real_run_oneshot_hardening(monkeypatch):
    created = []

    class Container:
        def start(self):
            pass

        def wait(self, timeout):
            return {"StatusCode": 0}

        def logs(self, stdout=True, stderr=True):
            return json.dumps(out()).encode() if stdout else b""

        def remove(self, force=False):
            created.append("removed")

    class Containers:
        def create(self, image, **kw):
            created.append((image, kw))
            return Container()

    class Client:
        containers = Containers()

    docker = Docker()
    monkeypatch.setattr(docker, "_sdk", lambda: Client())
    run = run_probe(docker, "musl", settings())
    assert classify(run, "nat66").status == "ok"
    image, kw = created[0]
    assert image == helper_image("probe-musl")
    assert kw["cap_drop"] == ["ALL"] and kw["read_only"] is True
    assert kw["security_opt"] == ["no-new-privileges"] and kw["user"] == "65534:65534"
    assert kw["labels"] == {MANAGED_LABEL: "true", "io.stackhull.probe": "ipv6"}
    assert created[-1] == "removed"


def test_probe_script_prints_no_ip_address():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]
    try:
        done = subprocess.run(
            [sys.executable, "-I", "-c", probe_v6.PROBE_SCRIPT, "localhost", str(port)],
            capture_output=True, text=True, timeout=60, check=True,
        )  # fmt: skip
    finally:
        srv.close()
    line = done.stdout.strip()
    assert len(line.splitlines()) == 1 and not done.stderr
    assert IP.search(line) is None, "the probe must never print an address"
    parsed = parse_probe_output(line)
    assert parsed is not None and parsed["v4_addrs"] + parsed["v6_addrs"] >= 1


def test_no_host_egress_is_a_warn_naming_the_off_switch():
    res = classify(run_of(output=out(egress=False)), "nat66", host_egress=False)
    assert res.status == "warn" and "this host has no IPv6 egress" in res.summary
    assert "--v6-mode off" in res.hint and "masquerade" not in res.hint


def test_host_with_egress_keeps_the_masquerade_fail():
    res = classify(run_of(output=out(egress=False)), "nat66", host_egress=True)
    assert res.status == "fail" and "masquerade" in res.hint
    assert classify(run_of(output=out(egress=False)), "nat66", host_egress=None).status == "fail"


def test_check_asks_the_host_only_when_the_container_failed(monkeypatch):
    from types import SimpleNamespace

    calls = []
    monkeypatch.setattr(probe_v6, "host_v6_egress", lambda target: calls.append(target) or False)
    docker = FakeDocker()
    docker.script_oneshot(helper_image("probe-musl"), json.dumps(out(egress=False)))
    docker.script_oneshot(helper_image("probe-glibc"), json.dumps(out("glibc")))
    ctx = SimpleNamespace(settings=settings(), docker=docker)
    monkeypatch.setattr(docker, "network_inspect", lambda name: {"Name": name}, raising=False)
    assert probe_v6._check("musl")(ctx).status == "warn"
    assert probe_v6._check("glibc")(ctx).status == "ok"
    assert calls == [None]


def test_host_v6_egress_handles_resolution_and_connect_failures(monkeypatch):
    assert probe_v6.host_v6_egress("no port here") is False

    def boom(*a, **k):
        raise socket.gaierror("no")

    monkeypatch.setattr(socket, "getaddrinfo", boom)
    assert probe_v6.host_v6_egress("probe.example.com:443") is False
