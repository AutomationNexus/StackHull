"""``storage.network_share``: the share of an app, mounted on the host through PID 1 and kept right."""

from __future__ import annotations

import errno
import json
import os
import subprocess
from types import SimpleNamespace

import pytest
import yaml
from _lifecycle_helpers import ProbeDocker, StubCtx, hold, make_runtime
from test_manifest import bad, main_with, make

from stackhull.apps import registry
from stackhull.apps.manifest import parse_manifest
from stackhull.apps.registry import Registry, RegistryError
from stackhull.core.checks import CheckContext
from stackhull.core.jobs import JobConflict
from stackhull.core.systemd import Systemd, SystemdError
from stackhull.lifecycle import network_share as ns
from stackhull.lifecycle import records, redeploy, remove
from stackhull.render.compose import RenderError, render_app
from stackhull.storage import layout, preflight, virtual_probe
from stackhull.storage.virtual_probe import Look

IP, NEW_IP = "172.30.0.7", "172.30.0.9"
OPTIONS = ("ip={ip},guest,sec=none,ro,nosuid,nodev,noexec,vers=3.0,soft,uid=911,gid=911,file_mode=0444,dir_mode=0555,"
           "echo_interval=10,cache=loose,rasize=16777216,actimeo=30")  # fmt: skip


def run_argv(unit, *argv):
    return ["/usr/bin/systemd-run", "--unit", unit, "--collect", "--wait", "--pipe", "--quiet",
            "--property=RuntimeMaxSec=20", "--property=TimeoutStopSec=5", *argv]  # fmt: skip


class Host:
    """PID 1's mount table and the commands that change it."""

    def __init__(self):
        self.mounts: list[tuple[int, str, str, str]] = []  # id, target, fstype, source
        self.next_id, self.calls = 100, []
        self.cifs, self.port_open, self.loadable = True, True, True
        self.readable = True
        self.busy = False  # an open file: only a lazy umount works
        self.fail: dict[str, object] = {}  # program name -> stderr text or an exception
        self.lands: list[str] = []  # where the next mount ends up instead of at its target

    def add(self, target, source, fstype="cifs"):
        self.next_id += 1
        self.mounts.append((self.next_id, target, fstype, source))

    # the seam under ``SystemHostProbe``
    def read_text(self, path):
        if path == "/proc/filesystems":
            return "nodev\tproc\n\text4\n" + ("nodev\tcifs\n" if self.cifs else "")
        if not self.readable:
            return None
        rows = [f"{i} 1 0:{i} / {t} ro,relatime shared:1 - {f} {s} ro" for i, t, f, s in self.mounts]
        return "\n".join(["1 0 8:1 / / rw - ext4 /dev/sda1 rw", *rows]) + "\n"

    def tcp_open(self, host, port):
        assert port == 445
        return self.port_open

    def run(self, argv):
        self.calls.append(argv)
        program, *args = argv[argv.index("--property=TimeoutStopSec=5") + 1:]
        what = program.rpartition("/")[2]
        failure = self.fail.get(what)
        if isinstance(failure, BaseException):
            raise failure
        if failure is not None:
            return subprocess.CompletedProcess(argv, 32, "", f"noise\n{failure}\n")
        if what == "modprobe":
            self.cifs = self.loadable
        elif what == "mount":
            for place in self.lands or [args[-1]]:
                self.add(place, args[-2])
        elif self.busy and "-l" not in args:
            return subprocess.CompletedProcess(argv, 32, "", "umount: target is busy.\n")
        else:
            top = next(m for m in reversed(self.mounts) if m[1] == args[-1])
            self.mounts.remove(top)
        return subprocess.CompletedProcess(argv, 0, "", "")

    @property
    def verbs(self):
        """The unit of each command that ran."""
        return [c[2].removeprefix("hull-share-") for c in self.calls]


@pytest.fixture
def host(monkeypatch):
    h = Host()
    system = ns.System()
    system.systemd, system.host = Systemd(h.run), h
    h.answers = []  # what each look says; empty means it reads fine
    system.look = lambda folder, lock: h.answers.pop(0) if h.answers else Look()
    system.wait = lambda: None
    monkeypatch.setattr(ns, "system", system)
    monkeypatch.setattr(ns, "_remounted", {})
    monkeypatch.setattr(layout, "_only_root_writes", lambda st: True)
    return h


def share_app(root, app_id="demo"):
    d = root / app_id
    d.mkdir(parents=True, exist_ok=True)
    data = make(id=app_id, containers=main_with(network_share={"kind": "smb", "share": "media"}))
    (d / "app.yml").write_text(yaml.safe_dump(data), encoding="utf-8")


@pytest.fixture
def world(state_dir, tmp_path, monkeypatch, host):
    monkeypatch.setattr(registry, "NETWORK_SHARE_ALLOWED", frozenset({("demo", "main")}))
    share_app(tmp_path / "apps")
    docker = ProbeDocker(ip=IP)
    rt = make_runtime(state_dir, tmp_path / "apps", docker)
    root = (tmp_path / "v").as_posix()
    object.__setattr__(rt.settings.paths, "virtual_root", root)
    records.upsert_app(rt.db, "demo", options={}, exposure="internal", auth_mode="none")
    records.mark_installed(rt.db, "demo", 1)
    records.set_desired_state(rt.db, "demo", "running")
    w = SimpleNamespace(rt=rt, docker=docker, host=host, root=root, target=f"{root}/demo", running=True, labels="hull-demo")

    def inspect(name, **_):
        if w.running is None:
            return None
        return {"State": {"Running": w.running}, "Config": {"Labels": {"com.docker.compose.project": w.labels}},
                "HostConfig": {}, "NetworkSettings": {"Networks": {rt.settings.network.name: {"IPAddress": docker.ip}}}}  # fmt: skip

    monkeypatch.setattr(docker, "inspect_container", inspect)

    def settle():
        ctx = StubCtx(rt)
        host.calls.clear()
        ns.reconcile(ctx)
        return ctx

    w.settle = settle
    w.why = lambda: ns.load_state(rt.paths).get("demo", {}).get("why")
    return w


# ---------------------------------------------------------------- the commands


def test_an_absent_share_is_mounted_by_pid_1_with_the_fixed_options(world):
    ctx = world.settle()
    assert world.host.calls == [run_argv(
        "hull-share-demo-mount", "/usr/bin/mount", "-i", "-t", "cifs", "-o", OPTIONS.format(ip=IP),
        f"//{IP}/media", world.target)]  # fmt: skip
    assert os.path.isdir(world.target) and ctx.acted
    assert ns.load_state(world.rt.paths) == {"demo": {"target": world.target, "sources": [f"//{IP}/media"], "why": None}}


def test_the_mounts_owner_is_the_media_identity(world):
    object.__setattr__(world.rt.settings.media, "puid", 1234)
    object.__setattr__(world.rt.settings.media, "pgid", 2345)
    world.settle()
    assert ",uid=1234,gid=2345," in world.host.calls[0][-3]


def test_a_healthy_mount_is_left_alone_and_leaves_no_trace(world):
    world.settle()
    before = (world.rt.paths.root / ns.STATE).stat().st_mtime_ns
    ctx = world.settle()
    assert world.host.calls == [] and not ctx.acted
    assert (world.rt.paths.root / ns.STATE).stat().st_mtime_ns == before


def test_the_kernel_module_is_loaded_when_it_is_not_there(world):
    world.host.cifs = False
    world.settle()
    assert world.host.calls[0] == run_argv("hull-share-cifs-load", "/usr/sbin/modprobe", "cifs")
    assert world.host.verbs == ["cifs-load", "demo-mount"] and world.why() is None


def test_a_missing_kernel_module_is_named_and_nothing_is_mounted(world):
    world.host.cifs = world.host.loadable = False
    world.settle()
    assert world.host.verbs == ["cifs-load"]
    assert "the module cifs is missing" in world.why()


# ---------------------------------------------------------------- stale and moved


def test_a_dead_mount_is_replaced_after_a_second_look_but_not_again_at_once(world, monkeypatch):
    now, dead = [1000.0], Look("it did not answer", dead=True)
    monkeypatch.setattr(ns.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(ns, "LOCK_WAIT_S", 0)
    world.settle()
    world.host.answers = [dead, Look()]
    world.settle()
    assert world.host.calls == []  # it recovered by itself
    world.host.answers = [dead] * 2
    world.settle()
    assert world.host.calls[0] == run_argv("hull-share-demo-umount", "/usr/bin/umount", "-i", "-c", world.target)
    assert world.host.verbs == ["demo-umount", "demo-mount"] and world.why() is None
    world.host.answers = [dead] * 2
    world.settle()
    assert world.host.calls == [] and world.why() == "it did not answer"
    now[0] += ns.REMOUNT_EVERY_S
    world.host.answers = [dead] * 2
    world.settle()
    assert world.host.verbs == ["demo-umount", "demo-mount"]


def probe_ends(world, monkeypatch, end):
    """Let the real probe answer, with a child process that ends with ``end`` (an exit code or an exception)."""
    def child(*_a, **_k):
        def wait(_limit):
            if isinstance(end, BaseException):
                raise end
            return end

        if isinstance(end, OSError):
            raise end
        return SimpleNamespace(wait=wait, kill=lambda: None)

    monkeypatch.setattr(virtual_probe.subprocess, "Popen", child)
    del ns.system.look  # the fixture's; the method of the class is the real one


@pytest.mark.parametrize(("end", "why"), [
    (200, "an earlier check still waits"), (201, "could not be checked"), (-9, "could not be checked"),
    (1, "could not be checked"), (OSError(errno.EAGAIN, "no process"), "could not be checked (EAGAIN)")])  # fmt: skip
def test_a_look_that_learned_nothing_keeps_the_mount(world, monkeypatch, end, why):
    world.settle()
    probe_ends(world, monkeypatch, end)
    for _ in range(3):
        world.settle()
        assert world.host.calls == [] and why in world.why()


@pytest.mark.parametrize("end", [errno.EIO, errno.ENOTCONN, subprocess.TimeoutExpired("probe", 5)])
def test_an_error_or_no_answer_of_the_folder_itself_replaces_the_mount(world, monkeypatch, end):
    world.settle()
    probe_ends(world, monkeypatch, end)
    world.settle()
    assert world.host.verbs == ["demo-umount", "demo-mount"]


def test_a_new_address_moves_the_mount(world):
    world.settle()
    world.docker.ip = NEW_IP
    world.settle()
    assert world.host.verbs == ["demo-umount", "demo-mount"]
    assert [m[1:] for m in world.host.mounts] == [(world.target, "cifs", f"//{NEW_IP}/media")]


def test_a_busy_mount_is_detached_only_after_the_plain_try(world):
    world.settle()
    world.docker.ip, world.host.busy = NEW_IP, True
    world.settle()
    assert world.host.verbs == ["demo-umount", "demo-detach", "demo-mount"]
    assert world.host.calls[1] == run_argv(
        "hull-share-demo-detach", "/usr/bin/umount", "-i", "-c", "-l", world.target)  # fmt: skip


def test_an_app_that_is_down_for_a_moment_keeps_its_mount(world):
    world.settle()
    world.running = False
    world.settle()
    assert world.host.calls == [] and len(world.host.mounts) == 1
    assert world.why() == "the app is not running"


# ---------------------------------------------------------------- never somebody else's


@pytest.mark.parametrize(("fstype", "source"), [
    ("ext4", "/dev/sdb1"), ("cifs", "//192.0.2.9/media"), ("cifs", f"//{IP}/other"), ("fuse", f"//{IP}/media")])  # fmt: skip
def test_a_foreign_mount_is_never_touched(world, fstype, source):
    world.host.add(world.target, source, fstype)
    world.settle()
    assert world.host.calls == [] and "StackHull did not mount" in world.why()
    records.set_desired_state(world.rt.db, "demo", "stopped")
    world.settle()
    with hold(world.rt, "app:demo"):
        ns.release(StubCtx(world.rt), "demo")
    assert world.host.calls == [] and len(world.host.mounts) == 1


def test_a_foreign_mount_on_top_of_ours_stops_the_unmount(world):
    world.settle()
    world.host.add(world.target, "/dev/sdb1", "ext4")
    records.set_desired_state(world.rt.db, "demo", "stopped")
    for _ in range(2):  # the record stays, with the reason: ours is still below
        world.settle()
        assert world.host.calls == [] and len(world.host.mounts) == 2
        row = ns.load_state(world.rt.paths)["demo"]
        assert row["sources"] == [f"//{IP}/media"] and "StackHull did not mount" in row["why"]
    world.host.mounts.pop()  # its owner takes the foreign one away
    world.settle()
    assert world.host.verbs == ["demo-umount"] and world.host.mounts == []
    assert ns.load_state(world.rt.paths) == {}


def test_a_folder_that_holds_a_file_is_not_mounted_over(world):
    os.makedirs(world.target)
    with open(f"{world.target}/mine.txt", "w", encoding="utf-8") as f:
        f.write("x")
    world.settle()
    assert world.host.calls == [] and "not empty (it holds 'mine.txt')" in world.why()


def test_a_file_in_the_folders_place_is_refused(world):
    os.makedirs(world.root)
    with open(world.target, "w", encoding="utf-8") as f:
        f.write("x")
    world.settle()
    assert world.host.calls == [] and "a link or a file" in world.why()


@pytest.mark.skipif(os.name != "posix", reason="links and modes")
def test_a_link_in_the_folders_place_is_refused_and_its_target_left_alone(world, tmp_path):
    os.makedirs(world.root)
    other = tmp_path / "other"
    other.mkdir(mode=0o700)
    os.symlink(other, world.target)
    world.settle()
    assert world.host.calls == [] and "a link or a file" in world.why()
    assert other.stat().st_mode & 0o777 == 0o700


@pytest.mark.skipif(os.name != "posix", reason="links and modes")
def test_the_new_folder_can_be_passed_by_the_containers_whatever_the_umask(world):
    old = os.umask(0o077)
    try:
        world.settle()
    finally:
        os.umask(old)
    assert os.stat(world.target).st_mode & 0o777 == 0o755


@pytest.mark.skipif(os.name != "posix", reason="links and modes")
def test_a_folder_swapped_for_a_link_before_it_is_opened_is_refused(world, tmp_path, monkeypatch):
    other, real = tmp_path / "other", os.mkdir
    other.mkdir(mode=0o700)

    def mkdir(path, *a, dir_fd=None, **k):
        if dir_fd is None:
            return real(path, *a, **k)
        os.symlink(other, path, dir_fd=dir_fd)

    monkeypatch.setattr(os, "mkdir", mkdir)
    world.settle()
    assert world.host.calls == [] and "a link or a file" in world.why()
    assert other.stat().st_mode & 0o777 == 0o700


def test_a_mount_that_landed_behind_a_link_is_taken_away_there(world):
    world.host.add("/srv/other", f"//{IP}/media")  # there before: not from this command
    world.host.lands = ["/srv/swapped"]
    world.settle()
    assert world.host.calls[1] == run_argv("hull-share-demo-umount", "/usr/bin/umount", "-i", "-c", "/srv/swapped")
    assert [m[1] for m in world.host.mounts] == ["/srv/other"]
    assert "swapped for a link" in world.why()


def test_a_copy_of_the_mount_under_another_name_of_the_folder_stays(world):
    world.host.lands = [world.target, "/srv/peer"]  # the folder is bound there too, with shared propagation
    world.settle()
    assert world.host.verbs == ["demo-mount"] and world.why() is None


def test_an_unreadable_mount_table_changes_nothing(world):
    world.settle()
    world.host.readable, world.docker.ip = False, NEW_IP
    world.settle()
    assert world.host.calls == [] and "could not be checked" in world.why()


def test_a_mount_of_the_services_own_namespace_is_not_looked_into(world, monkeypatch):
    real = ns.system.table
    seen = SimpleNamespace(available=True, truncated=False, records=[SimpleNamespace(mount_point=world.target)])
    monkeypatch.setattr(ns.system, "table", lambda path=ns.HOST_MOUNTINFO: seen if path == ns.MOUNTINFO else real(path))
    monkeypatch.setattr(os, "listdir", lambda p: pytest.fail("a dead mount would hang here"))
    world.settle()
    assert world.host.calls == [] and "still being taken away" in world.why()


# ---------------------------------------------------------------- failures


def test_a_failed_mount_gives_the_last_line_and_is_tried_again(world):
    world.host.fail["mount"] = "mount: permission denied"
    world.settle()
    assert "mount: permission denied" in world.why() and world.host.mounts == []
    assert not world.settle().acted  # the same reason once more is no news
    del world.host.fail["mount"]
    world.settle()
    assert world.why() is None


def test_a_command_without_an_answer_is_a_reason_and_a_late_mount_is_still_ours(world):
    world.host.fail["mount"] = subprocess.TimeoutExpired("systemd-run", 45)
    world.settle()
    assert "did not end in time" in world.why()
    world.host.fail.clear()
    world.host.add(world.target, f"//{IP}/media")  # it did end, later
    world.docker.ip = NEW_IP
    world.settle()
    assert world.host.verbs == ["demo-umount", "demo-mount"]


def test_a_late_mount_from_an_earlier_address_is_still_ours(world):
    world.host.fail["mount"] = subprocess.TimeoutExpired("systemd-run", 45)
    world.settle()
    world.docker.ip = NEW_IP
    world.settle()
    both = [f"//{IP}/media", f"//{NEW_IP}/media"]
    assert ns.load_state(world.rt.paths)["demo"]["sources"] == both
    world.host.fail.clear()
    world.host.add(world.target, both[0])  # the first command did end, later
    world.settle()
    assert world.host.verbs == ["demo-umount", "demo-mount"] and world.why() is None
    assert [m[3] for m in world.host.mounts] == both[1:]
    assert ns.load_state(world.rt.paths)["demo"]["sources"] == both[1:]  # the table shows that the first one is gone


def test_the_remembered_sources_are_bounded(world):
    world.host.fail["mount"] = "mount: no"
    for n in range(ns.SOURCES + 4):
        world.docker.ip = f"172.30.0.{n + 10}"
        world.settle()
    assert len(ns.load_state(world.rt.paths)["demo"]["sources"]) == ns.SOURCES


def test_a_mount_that_cannot_be_taken_away_is_not_mounted_over(world):
    world.settle()
    world.docker.ip, world.host.fail = NEW_IP, {"umount": "umount: no"}
    world.settle()
    assert world.host.verbs == ["demo-umount", "demo-detach"]
    assert "can't be taken away" in world.why() and len(world.host.mounts) == 1


def test_a_share_that_does_not_answer_yet_is_not_mounted(world):
    world.host.port_open = False
    world.settle()
    assert world.host.calls == [] and "does not answer yet" in world.why()


def test_docker_without_an_answer_changes_nothing(world, monkeypatch):
    world.settle()
    monkeypatch.setattr(world.docker, "inspect_container", lambda *a, **k: 1 / 0)
    world.settle()
    assert world.host.calls == [] and len(world.host.mounts) == 1 and "could not be checked" in world.why()


@pytest.mark.parametrize(("ip", "labels"), [("127.0.0.1", "hull-demo"), ("", "hull-demo"), ("not-an-ip", "hull-demo"),
                                            ("169.254.1.1", "hull-demo"), (IP, "somebody")])  # fmt: skip
def test_only_the_bridge_address_of_the_apps_own_container_is_used(world, ip, labels):
    world.docker.ip, world.labels = ip, labels
    world.settle()
    assert world.host.calls == [] and world.why()


def test_a_busy_app_is_left_for_the_next_run(world, monkeypatch):
    monkeypatch.setattr(ns, "LOCK_WAIT_S", 0)
    busy = ns.LockBusy("app:demo")

    def acquire(*a, **k):
        raise busy

    monkeypatch.setattr(ns, "acquire", acquire)
    assert "another job works on it" in world.settle().text and world.host.calls == []


# ---------------------------------------------------------------- no longer wanted


@pytest.mark.parametrize("how", ["stopped", "removed", "root_unset"])
def test_an_unwanted_share_is_unmounted_and_forgotten(world, how):
    world.settle()
    if how == "stopped":
        records.set_desired_state(world.rt.db, "demo", "stopped")
    elif how == "removed":
        records.mark_removed(world.rt.db, "demo")
    else:
        object.__setattr__(world.rt.settings.paths, "virtual_root", None)
    world.settle()
    assert world.host.verbs == ["demo-umount"] and world.host.mounts == []
    assert ns.load_state(world.rt.paths) == {}


def test_a_changed_virtual_root_moves_the_mount(world, tmp_path):
    world.settle()
    object.__setattr__(world.rt.settings.paths, "virtual_root", (tmp_path / "w").as_posix())
    world.settle()
    assert world.host.verbs == ["demo-umount", "demo-mount"]
    assert [m[1] for m in world.host.mounts] == [f"{(tmp_path / 'w').as_posix()}/demo"]


def test_a_stop_unmounts_before_the_container_goes(world, monkeypatch):
    world.settle()
    order = []
    monkeypatch.setattr(redeploy, "_compose", lambda ctx, verb, *a: order.append((verb, len(world.host.mounts))))
    monkeypatch.setattr(redeploy, "stop_stale_gluetun", lambda *a: None)
    monkeypatch.setattr(redeploy, "release_holds", lambda *a, **k: None)
    with hold(world.rt, "app:demo"):
        redeploy.stop_app(StubCtx(world.rt), "demo", keep_intent=True)
        assert order == [("stop", 1)]  # a stop the job undoes keeps the mount
        redeploy.stop_app(StubCtx(world.rt), "demo")
    assert order[-1] == ("stop", 0)


def test_a_removal_unmounts_before_the_containers_go(world, monkeypatch):
    world.settle()
    stack = world.rt.paths.stacks / "demo"
    stack.mkdir(parents=True)
    (stack / "compose.yml").write_text("services: {}\n", encoding="utf-8")
    seen = []
    monkeypatch.setattr(remove.reconcile, "on_app_removing", lambda *a: None)

    def compose(ctx, verb, *a):
        seen.append((verb, len(world.host.mounts)))
        raise RuntimeError("enough")

    monkeypatch.setattr(remove, "_compose", compose)
    with hold(world.rt, "app:demo"), pytest.raises(RuntimeError, match="enough"):
        remove.remove_app(StubCtx(world.rt), "demo")
    assert seen == [("down", 0)]


def test_a_release_never_fails_the_stop(world):
    world.settle()
    world.host.fail["umount"] = OSError("no systemd here")
    ctx = StubCtx(world.rt)
    ns.release(ctx, "demo")
    assert "warning: the share of demo" in ctx.text


def test_an_uninstall_takes_every_recorded_mount_away(world):
    world.settle()
    assert ns.release_all(world.rt.paths) == [f"share unmounted from {world.target}"]
    assert world.host.mounts == []


# ---------------------------------------------------------------- triggers


class Runner:
    def __init__(self):
        self.sent, self.jobs, self.listeners = [], {}, []

    def submit(self, kind, params, *, actor):
        self.sent.append((kind, actor))
        if kind != ns.KIND:
            raise AssertionError(kind)
        if len(self.sent) > 3:
            raise JobConflict("busy")

    def add_listener(self, fn):
        self.listeners.append(fn)

    def get(self, job_id):
        return self.jobs[job_id]


def test_the_job_runs_at_the_start_every_minute_and_after_each_job_of_the_app(world):
    rt, runner = world.rt, Runner()
    rt.runner = runner
    ns.start_triggers(rt)
    assert runner.sent == [(ns.KIND, "system")]
    (listener,) = runner.listeners

    def ends(kind, app, status="succeeded"):
        runner.sent.clear()
        runner.jobs[5] = SimpleNamespace(kind=kind, app_id=app)
        listener(SimpleNamespace(type="status", job_id=5, data={"status": status}))
        return len(runner.sent)

    assert ends("app.install", "demo") == ends("app.redeploy", "demo", "failed") == 1
    assert ends("app.install", "demo", "running") == ends("app.install", "other") == ends(ns.KIND, "demo") == 0
    schedules = {}
    ns.register_schedule(SimpleNamespace(register=lambda name, trigger, fn: schedules.update({name: (trigger, fn)})))
    trigger, tick = schedules[ns.KIND]
    assert trigger.seconds == 60
    runner.sent.clear()
    tick(rt)
    assert runner.sent == [(ns.KIND, "scheduler")]
    runner.sent = [None] * 3
    tick(rt)  # one is running: no error
    records.mark_removed(rt.db, "demo")
    runner.sent.clear()
    tick(rt)
    assert runner.sent == []  # nothing recorded and nothing installed: no job


# ---------------------------------------------------------------- the doctor


def doctor(world, monkeypatch):
    rt = world.rt
    monkeypatch.setattr(preflight.virtual_probe, "problem", lambda folder, lock: None)
    ctx = CheckContext(rt.settings, rt.docker, rt.paths, 8080, world.host, db=rt.db, registry=rt.registry)
    return preflight.check_virtual_mount(ctx)


def test_the_doctor_says_why_the_share_is_away(world, monkeypatch):
    assert "not mounted yet" in doctor(world, monkeypatch).summary
    world.host.cifs = world.host.loadable = False
    world.settle()
    got = doctor(world, monkeypatch)
    assert got.status == "warn" and "the module cifs is missing" in got.summary
    assert "again every minute" in got.hint
    world.host.loadable = True
    world.settle()
    assert doctor(world, monkeypatch).status == "ok"
    records.set_desired_state(world.rt.db, "demo", "stopped")
    world.settle()
    assert "the app is stopped" in doctor(world, monkeypatch).summary


# ---------------------------------------------------------------- the manifest


def test_only_an_allowlisted_app_may_have_a_share(tmp_path, monkeypatch):
    share_app(tmp_path)
    with pytest.raises(RegistryError, match="network_share is not allowed"):
        Registry.load(tmp_path)
    monkeypatch.setattr(registry, "NETWORK_SHARE_ALLOWED", frozenset({("demo", "main")}))
    m = Registry.load(tmp_path).get("demo")
    assert m.streams
    custom = m.model_copy(update={"group": "custom"})
    assert list(registry._privilege_problems(custom)) == ["demo: containers.main.network_share is not allowed"]


def test_the_shipped_allowlist_names_one_container():
    assert registry.NETWORK_SHARE_ALLOWED == {("mycelium", "main")}


@pytest.mark.parametrize("share", ["../x", "a/b", "media,uid=0", "Media", "", "$x", "a b"])
def test_a_share_name_cannot_carry_anything_else(share):
    bad(make(containers=main_with(network_share={"kind": "smb", "share": share})), "share")


@pytest.mark.parametrize("extra", ["options", "target", "address", "port"])
def test_an_app_cannot_choose_the_mount(extra):
    bad(make(containers=main_with(network_share={"kind": "smb", "share": "media", extra: "x"})), extra)


@pytest.mark.parametrize("port", [139, 445, 2049])
def test_the_file_sharing_ports_are_never_published(port):
    share = {"kind": "smb", "share": "media"}
    bad(make(containers=main_with(network_share=share, ports=[{"container": port}])), "file sharing port")
    bad(make(containers=main_with(network_share=share, ports=[{"container": 9000, "default_host": port}])), "file sharing port")


def test_a_sidecar_cannot_have_a_share():
    side = {"image": "example.com/x", "runs_as": "image", "network_share": {"kind": "smb", "share": "media"}}
    bad(make(sidecars={"side": side}), "must not set network_share")


def test_a_share_app_is_refused_without_the_virtual_media_folder():
    from _render_helpers import ctx, settings

    m = parse_manifest(yaml.safe_dump(make(containers=main_with(network_share={"kind": "smb", "share": "media"}))), "x")
    s = settings()

    def render(root):
        return render_app(m, ctx(settings=s.model_copy(update={"paths": s.paths.model_copy(update={"virtual_root": root})})), {})

    with pytest.raises(RenderError, match=r"paths\.virtual_root"):
        render(None)
    assert b"/mnt/virtual" not in render("/mnt/virtual").compose_yaml  # the container itself never sees the folder


# ---------------------------------------------------------------- systemd-run


def test_run_wait_escapes_a_dollar_and_never_starts_a_relative_program():
    seen = []
    Systemd(lambda argv: seen.append(argv) or subprocess.CompletedProcess(argv, 0, "", "")).run_wait(
        "hull-x", ["/bin/a", "$HOME/x"], seconds=20)  # fmt: skip
    assert seen == [run_argv("hull-x", "/bin/a", "$$HOME/x")]
    with pytest.raises(ValueError, match="absolute"):
        Systemd(seen.append).run_wait("hull-x", ["mount"], seconds=20)
    with pytest.raises(SystemdError, match="could not be started"):
        Systemd(lambda argv: open("/no/such/file")).run_wait("hull-x", ["/bin/a"], seconds=20)


def test_the_record_holds_no_more_than_it_needs(world):
    world.settle()
    assert set(json.loads((world.rt.paths.root / ns.STATE).read_bytes())["demo"]) == {"target", "sources", "why"}
