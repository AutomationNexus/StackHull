"""FU-1: containers still bound to the old state dir after an adoption."""

from __future__ import annotations

from _adopt_helpers import FakeDocker, bind
from stackhull.adopt import legacy_mounts as lm
from stackhull.adopt.ledger import Ledger
from stackhull.core import checks
from stackhull.core.checks import CheckContext

APP = "io.stackhull.app"
LEGACY_APP = "io.cognitivesystems.app"


def _ctx(docker) -> CheckContext:
    return CheckContext(settings=None, docker=docker, paths=None, listen_port=0, host=None)


def _ledger(tmp_path, old, state="applied"):
    led = Ledger.create(tmp_path / "runs", source={"port": 8800, "state": str(old), "apps": []})
    led.set_state(state)
    return led


def _old(tmp_path):
    return tmp_path / "var/lib/cognitivesystems"


def test_reports_each_app_bound_to_the_old_root(tmp_path):
    old = _old(tmp_path)
    docker = FakeDocker(
        ("sonarr", "radarr", "sonarr-exporter", "plex"),
        mounts={
            "sonarr": [bind(f"{old}/stacks/sonarr/config")],
            "sonarr-exporter": [bind(f"{old}/stacks/sonarr/exporter")],
            "radarr": [bind(str(tmp_path / "var/lib/stackhull/stacks/radarr"))],
            "plex": [{"Type": "volume", "Source": f"{old}/volumes/plex", "Destination": "/data"}],
        },
        labels={"sonarr": {APP: "sonarr"}, "sonarr-exporter": {APP: "sonarr"}, "radarr": {APP: "radarr"}},
    )
    binds = lm.legacy_binds(docker, old)
    assert [b.container for b in binds] == ["sonarr", "sonarr-exporter"]
    assert lm.apps_of(binds) == ["sonarr"]
    assert docker.filters[0]["all"] is True


def test_legacy_labelled_containers_are_matched(tmp_path):
    old = _old(tmp_path)
    docker = FakeDocker(("old",), mounts={"old": [bind(f"{old}/stacks/old")]}, labels={"old": {LEGACY_APP: "oldapp"}})
    (found,) = lm.legacy_binds(docker, old)
    assert found.app == "oldapp"


def test_a_sibling_directory_with_the_same_prefix_is_not_matched(tmp_path):
    old = _old(tmp_path)
    docker = FakeDocker(("x",), mounts={"x": [bind(f"{old}-old/stacks/x"), bind(f"{old}2")]}, labels={"x": {APP: "x"}})
    assert lm.legacy_binds(docker, old) == []


def test_the_root_itself_counts(tmp_path):
    old = _old(tmp_path)
    docker = FakeDocker(("x",), mounts={"x": [bind(str(old))]}, labels={"x": {APP: "x"}})
    assert [b.container for b in lm.legacy_binds(docker, old)] == ["x"]


def test_legacy_root_is_the_newest_applied_or_purged_source(tmp_path):
    runs = tmp_path / "runs"
    assert lm.legacy_root(runs) is None
    _ledger(tmp_path, "/var/lib/a", state="running")
    assert lm.legacy_root(runs) is None
    led = _ledger(tmp_path, "/var/lib/b", state="applied")
    assert str(lm.legacy_root(runs)).replace("\\", "/").endswith("/var/lib/b")
    led.set_state("purged")
    assert lm.legacy_root(runs) is not None
    _ledger(tmp_path, "/var/lib/c", state="rolled_back")
    assert lm.legacy_root(runs) is None


def test_check_is_silent_without_an_adoption_ledger(tmp_path):
    assert lm.check_legacy_mounts(_ctx(FakeDocker()), root=tmp_path / "none") is None


def test_check_is_a_skipped_warn_when_docker_is_down(tmp_path):
    _ledger(tmp_path, _old(tmp_path))
    for docker in (FakeDocker(down=True), None):
        res = lm.check_legacy_mounts(_ctx(docker), root=tmp_path / "runs")
        assert res is not None and res.status == "warn" and "skipped" in res.summary


def test_check_is_ok_when_nothing_is_bound(tmp_path):
    _ledger(tmp_path, _old(tmp_path))
    res = lm.check_legacy_mounts(_ctx(FakeDocker()), root=tmp_path / "runs")
    assert res is not None and res.status == "ok"


def test_check_warns_with_the_redeploy_hint(tmp_path):
    old = _old(tmp_path)
    _ledger(tmp_path, old)
    docker = FakeDocker(
        ("sonarr", "radarr"),
        mounts={"sonarr": [bind(f"{old}/a")], "radarr": [bind(f"{old}/b")]},
        labels={"sonarr": {APP: "sonarr"}, "radarr": {APP: "radarr"}},
    )
    res = lm.check_legacy_mounts(_ctx(docker), root=tmp_path / "runs")
    assert res is not None and res.status == "warn"
    assert "radarr" in res.summary and "sonarr" in res.summary
    assert "restart or reboot" in res.summary and "redeployed" in res.summary
    assert res.hint == "hull redeploy radarr; hull redeploy sonarr"
    assert res.data["apps"] == ["radarr", "sonarr"]


def test_redeploy_lines_are_sorted_and_end_with_the_purge():
    assert lm.redeploy_lines(["b", "a"]) == ["hull redeploy a", "hull redeploy b", "then `hull adopt --purge-old`"]


def test_the_check_is_registered_for_the_doctor_phase():
    import stackhull.adopt.resume  # noqa: F401  (what open_runtime imports; it pulls in apply -> legacy_mounts)

    reg = checks._REGISTRY[lm.CHECK_ID]
    assert reg.order == 62 and reg.phases == frozenset({"doctor"})



def test_check_is_a_skipped_warn_when_docker_answers_with_an_error(tmp_path):
    _ledger(tmp_path, _old(tmp_path))
    docker = FakeDocker(("a",), error_on_inspect=True)
    res = lm.check_legacy_mounts(_ctx(docker), root=tmp_path / "runs")
    assert res is not None and res.status == "warn" and "skipped" in res.summary and "DockerError" in res.summary


def test_redeploy_lines_name_containers_when_there_are_no_app_ids():
    assert lm.redeploy_lines([], ["b", "a"]) == [
        "redeploy the app that owns container a", "redeploy the app that owns container b",
        "then `hull adopt --purge-old`",
    ]
    assert lm.redeploy_lines(["x"], ["a"]) == ["hull redeploy x", "then `hull adopt --purge-old`"]


def test_check_names_containers_without_an_app_label(tmp_path):
    old = _old(tmp_path)
    _ledger(tmp_path, old)
    docker = FakeDocker(("loose",), mounts={"loose": [bind(f"{old}/stacks/loose")]})
    res = lm.check_legacy_mounts(_ctx(docker), root=tmp_path / "runs")
    assert res is not None and res.status == "warn" and "loose" in res.summary and "owns each container" in res.hint
