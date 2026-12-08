"""Golden tests for the Traefik static config and dynamic files (WP-14a)."""

import difflib
import os
from pathlib import Path

import pytest

from stackhull.apps.manifest import load_manifest
from stackhull.certs.store import render_tls
from stackhull.core.settings import Settings
from stackhull.render.traefik import AppEdge, render_edge

HERE = Path(__file__).parent
FIXTURES = HERE / "fixtures" / "traefik"
EXPECTED = HERE / "traefik"
MODES = {"appsso": "sso", "appown": "app", "appbypass": "sso+bypass", "appinsecure": "sso"}
SETTINGS = {
    "network": {
        "v4_subnet": "172.30.0.0/24", "v4_gateway": "172.30.0.1",
        "v6_subnet": "2001:db8:30::/64", "v6_gateway": "2001:db8:30::1",
    },
    "edge": {"domain": "example.com"},
}


def render_all() -> dict[str, bytes]:
    apps = [AppEdge(load_manifest(FIXTURES / i / "app.yml"), "domain", m) for i, m in MODES.items()]
    out = render_edge(Settings.model_validate(SETTINGS), apps, ("172.30.0.1", 8800))
    files = {k.removeprefix("dynamic/"): v for k, v in out.files.items()}
    files["_tls.yml"] = render_tls("default", 3)  # WP-15: the store provider, at a fixed version
    return files


def test_traefik_goldens():
    actual = render_all()
    if os.environ.get("CS_UPDATE_GOLDENS") == "1":
        assert not os.environ.get("CI"), "CS_UPDATE_GOLDENS is refused when CI is set"
        for old in EXPECTED.glob("*.yml"):
            if not old.name.startswith("tcp-"):  # the tcp goldens belong to test_render_traefik_tcp.py
                old.unlink()
        EXPECTED.mkdir(parents=True, exist_ok=True)
        for name, data in actual.items():
            (EXPECTED / name).write_bytes(data)
        return
    on_disk = {p.name: p.read_bytes() for p in EXPECTED.iterdir() if p.is_file() and not p.name.startswith("tcp-")}
    assert sorted(on_disk) == sorted(actual), "golden file set differs"
    for name in sorted(actual):
        if on_disk[name] != actual[name]:
            diff = difflib.unified_diff(
                on_disk[name].decode().splitlines(), actual[name].decode().splitlines(),
                f"traefik/{name}", "actual", lineterm="",
            )
            pytest.fail("\n".join(diff))
