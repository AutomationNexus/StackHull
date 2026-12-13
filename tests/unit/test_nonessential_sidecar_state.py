"""A down ``essential: false`` sidecar never reads as its app down, outside the health gate too."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from stackhull.apps.manifest import load_manifest
from stackhull.lifecycle import health, startup, status

BUNDLED = Path(__file__).parents[2] / "src" / "stackhull" / "apps"


def test_the_real_exporter_manifests_feed_the_skip_set():
    # a real SidecarSpec, so a renamed field cannot silently default to essential
    assert health.nonessential(load_manifest(BUNDLED / "radarr" / "app.yml")) == frozenset({"hull-radarr-exporter"})


def test_a_looping_exporter_does_not_make_the_app_read_partial():
    skip = frozenset({"hull-radarr-exporter"})
    rows = [{"Name": "hull-radarr", "State": "running"}, {"Name": "hull-radarr-exporter", "State": "restarting"}]
    assert status._state(rows) == "partial"  # without the skip set (the old behaviour)
    assert status._state(rows, skip) == "running"
    assert status._state([{"Name": "hull-radarr", "State": "exited"}, rows[1]], skip) == "stopped"


def test_the_startup_sweep_does_not_start_an_app_for_its_exporter():
    containers = [SimpleNamespace(name="hull-radarr", status="running"),
                  SimpleNamespace(name="hull-radarr-exporter", status="restarting")]  # fmt: skip
    rt = SimpleNamespace(docker=SimpleNamespace(list_containers=lambda labels: containers))
    assert startup._not_running(rt, "radarr") == ["hull-radarr-exporter"]
    assert startup._not_running(rt, "radarr", frozenset({"hull-radarr-exporter"})) == []
    containers[0].status = "exited"
    assert startup._not_running(rt, "radarr", frozenset({"hull-radarr-exporter"})) == ["hull-radarr"]
