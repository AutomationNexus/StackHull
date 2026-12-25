"""An app that runs outside its VPN is stopped, held and reported once; a healthy one is never touched."""

from __future__ import annotations

import pytest
from _lifecycle_helpers import StubCtx
from test_shared_vpn import MANAGED, on_tunnel
from test_shared_vpn import srt as _srt
from test_shared_vpn_boot_check import deployed_member, methods
from test_shared_vpn_fail_closed import plain_main

from stackhull import notify
from stackhull.apps import vpn
from stackhull.backups import run as backup_run
from stackhull.core import activity, locks
from stackhull.lifecycle import records, redeploy, shared_vpn, vpn_hold

srt = _srt  # the shared-VPN runtime fixture of test_shared_vpn


class Runner:
    accepting = False

    def __init__(self):
        self.submitted = []

    def submit(self, kind, params, **kw):
        self.submitted.append(kind)
        return len(self.submitted)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    shared_vpn._heal_reset()
    ticks = iter(range(10_000, 10_000_000, 1000))  # past the gap between two repairs on every look
    monkeypatch.setattr(shared_vpn, "_clock", lambda: next(ticks))
    monkeypatch.setattr(shared_vpn, "_sleep", lambda s: None)
    monkeypatch.setattr(shared_vpn, "health_gate", lambda c, m, **kw: None)
    monkeypatch.setattr(shared_vpn, "require_app_mounts", lambda c, a, **kw: None)
    yield
    shared_vpn._heal_reset()


@pytest.fixture
def sunk(monkeypatch):
    got = []
    monkeypatch.setattr(notify, "SINKS", [lambda event, data: got.append((event, data))])
    return got


def outside(rt, app_id="a", status="running"):
    """Put the member's main on a normal network, as an old compose file would."""
    deployed_member(rt, app_id)
    del rt.docker.containers[f"hull-{app_id}"]
    plain_main(rt, app_id)
    rt.docker.containers[f"hull-{app_id}"].status = status
    rt.runner = Runner()
    rt.docker.calls.clear()


def is_up(rt, app_id="a"):
    return rt.docker.inspect_container(f"hull-{app_id}")["State"]["Running"]


def test_an_app_outside_its_vpn_is_stopped_held_and_reported_once(srt, sunk):
    outside(srt)
    for _ in range(4):
        shared_vpn._watch(srt)
    assert not is_up(srt) and vpn_hold.held(srt) == {"a"}
    assert methods(srt).count("stop_container") == 1
    assert [e for e, _ in sunk] == ["vpn_outside"] and sunk[0][1]["app"] == "a"
    assert [r.target for r in activity.list_recent(srt.db, 9, action=shared_vpn.OUTSIDE)] == ["a"]
    assert records.wants_running(srt.db, "a")  # the operator's intent is untouched


def test_the_watch_never_starts_the_held_app_again(srt, sunk):
    outside(srt)
    for _ in range(6):  # a stopped app that should run is what the watch repairs, two looks later
        shared_vpn._watch(srt)
    assert srt.runner.submitted == []
    # another member asks for the check: the held one is left out of it
    assert shared_vpn._boot_check_job(StubCtx(srt), {}) == {"fixed": [], "stopped": []}
    assert not is_up(srt)


@pytest.mark.parametrize("start", [redeploy.start_app, redeploy.restart_app])
def test_a_start_or_restart_of_a_held_app_is_refused(srt, sunk, start):
    outside(srt)
    shared_vpn._watch(srt)
    with pytest.raises(redeploy.LifecycleError, match="hull redeploy a"):
        start(StubCtx(srt), "a")
    assert not is_up(srt)


def with_sidecar(rt, app_id="a"):
    """Give the member a running second container, as an app with its own database has."""
    rt.docker.add_container(f"hull-{app_id}-db", project=f"hull-{app_id}", service=f"{app_id}-db", labels=MANAGED)


def back_up(rt, monkeypatch, app_id="a"):
    """Stop the whole app for a copy and end the stop, as a backup does; return the gates it ran."""
    gates = []
    monkeypatch.setattr(backup_run, "health_gate", lambda ctx, m, **kw: gates.append(app_id))
    monkeypatch.setattr(backup_run.stack_net, "reapply_app", lambda *a: None)
    ctx = StubCtx(rt)
    with backup_run._stopper(ctx, rt, app_id, None, [])():
        assert not is_up(rt, app_id) and not is_up(rt, f"{app_id}-db")
    return gates


def test_a_backup_leaves_the_main_container_of_a_held_app_stopped(srt, sunk, monkeypatch):
    outside(srt)
    with_sidecar(srt)
    shared_vpn._watch(srt)
    assert vpn_hold.held(srt) == {"a"} and not is_up(srt) and is_up(srt, "a-db")
    assert back_up(srt, monkeypatch) == []  # no gate: the app is not up and is not meant to be
    assert not is_up(srt) and is_up(srt, "a-db")  # as the hold had left it
    shared_vpn._watch(srt)
    assert [e for e, _ in sunk] == ["vpn_outside"]  # and no second message


def test_a_backup_starts_a_healthy_member_again(srt, sunk, monkeypatch):
    deployed_member(srt)
    with_sidecar(srt)
    monkeypatch.setattr(srt.docker, "compose_start", lambda project, stack, **kw: [
        srt.docker.start_container(n) for n in ("hull-a", "hull-a-db")])  # fmt: skip
    assert back_up(srt, monkeypatch) == ["a"]
    assert is_up(srt) and is_up(srt, "a-db")


def test_a_held_app_started_past_stackhull_is_stopped_again(srt, sunk):
    outside(srt)
    shared_vpn._watch(srt)
    srt.docker.containers["hull-a"].status = "running"
    shared_vpn._watch(srt)
    assert not is_up(srt) and vpn_hold.held(srt) == {"a"}


def test_a_container_in_the_tunnel_ends_the_hold(srt, sunk):  # what a redeploy from the present settings makes
    outside(srt)
    shared_vpn._watch(srt)
    del srt.docker.containers["hull-a"]
    on_tunnel(srt, "a")
    assert vpn_hold.held(srt) == set()
    shared_vpn._watch(srt)
    assert is_up(srt) and vpn_hold._load(srt) == {}  # forgotten, so it never comes back


def test_a_leak_is_stopped_while_the_tunnel_is_down(srt, sunk):
    outside(srt)
    srt.docker.containers[vpn.SHARED_CONTAINER].status = "exited"
    shared_vpn._watch(srt)
    assert not is_up(srt) and [e for e, _ in sunk] == ["vpn_outside"]


# -- healthy: never stopped -------------------------------------------------------------------------


def assert_untouched(rt, sunk):
    for _ in range(3):
        shared_vpn._watch(rt)
    assert "stop_container" not in methods(rt) and vpn_hold._load(rt) == {} and sunk == []


@pytest.mark.parametrize("mode", [None, f"container:{vpn.SHARED_CONTAINER}", "service:gluetun", ""])
def test_a_member_in_a_tunnel_or_without_a_readable_network_is_left_running(srt, sunk, monkeypatch, mode):
    deployed_member(srt)
    srt.runner = Runner()
    srt.docker.calls.clear()
    if mode is not None:  # None: the tunnel's container id, as Docker reports it
        real = srt.docker.inspect_container

        def inspect(name):
            info = real(name)
            return {**info, "HostConfig": {"NetworkMode": mode}} if name == "hull-a" else info

        monkeypatch.setattr(srt.docker, "inspect_container", inspect)
    assert not vpn_hold.outside(srt, "a")
    shared_vpn._stop_outside(srt, ["a"])
    assert "stop_container" not in methods(srt) and sunk == [] and is_up(srt)


def test_a_vpn_saved_on_but_not_applied_yet_is_left_running(srt, sunk):
    deployed_member(srt, "b")
    plain_main(srt, "a")  # its group says on; the last render of the tunnel did not carry it
    srt.runner = Runner()
    srt.docker.calls.clear()
    assert_untouched(srt, sunk)
    shared_vpn._stop_outside(srt, ["a", "b"])
    assert is_up(srt) and is_up(srt, "b")


def test_a_vpn_saved_off_but_not_applied_yet_is_left_running(srt, sunk):
    outside(srt)
    records.upsert_app(srt.db, "a", options={"vpn": {"enabled": False}}, exposure="lan", auth_mode="none")
    assert "a" in shared_vpn.deployed(srt)
    assert_untouched(srt, sunk)
    assert is_up(srt)


def test_an_app_with_a_live_job_is_left_to_that_job(srt, sunk):
    outside(srt)
    with srt.db.transaction() as conn:
        conn.execute("INSERT INTO jobs(kind, app_id, params_json, status, created_at, actor, log_path) VALUES "
                     "('app.redeploy', 'a', '{}', 'running', '2026-01-01T00:00:00Z', 'operator', '')")
    assert_untouched(srt, sunk)
    assert is_up(srt)


def test_an_app_whose_lock_is_held_is_looked_at_on_the_next_tick(srt, sunk, monkeypatch):
    outside(srt)
    real = locks.acquire

    def busy(*names, **kw):
        raise locks.LockBusy(names[0])

    monkeypatch.setattr(locks, "acquire", busy)
    shared_vpn._watch(srt)
    assert is_up(srt) and sunk == []
    monkeypatch.setattr(locks, "acquire", real)
    shared_vpn._watch(srt)
    assert not is_up(srt)


# -- a tunnel that is not healthy after a boot ------------------------------------------------------


def unhealthy(rt):
    rt.docker.tunnel_health = "unhealthy"
    rt.docker.set_health(vpn.SHARED_CONTAINER, "unhealthy")


@pytest.mark.parametrize("status", ["running", "exited"])
def test_one_message_names_the_apps_an_unhealthy_tunnel_keeps_stopped(srt, sunk, status):
    deployed_member(srt, "a", status=status)
    unhealthy(srt)
    shared_vpn._boot_check_job(StubCtx(srt), {})
    assert not is_up(srt)
    assert [(e, d["stopped"]) for e, d in sunk] == [("vpn_boot_down", "a")]


def test_an_app_the_operator_stopped_is_not_named(srt, sunk):
    deployed_member(srt, "a", status="exited")
    records.set_desired_state(srt.db, "a", "stopped")
    unhealthy(srt)
    shared_vpn._boot_check_job(StubCtx(srt), {})
    assert sunk == []


def test_a_healthy_boot_sends_nothing(srt, sunk):
    deployed_member(srt)
    shared_vpn._boot_check_job(StubCtx(srt), {})
    assert sunk == [] and is_up(srt)
