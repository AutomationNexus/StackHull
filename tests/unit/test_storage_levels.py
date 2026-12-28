"""``storage.data_usage`` and ``storage.virtual_mount``: advice that never blocks, and a look that never hangs."""

from __future__ import annotations

import errno
import os
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

import pytest
import yaml
from test_manifest import main_with, make
from test_storage_mountpoint import ROOT, Host, make_settings, nfs

from stackhull.apps.manifest import parse_manifest
from stackhull.core.checks import CheckContext
from stackhull.lifecycle import records
from stackhull.storage import preflight as pf
from stackhull.storage import virtual_probe

GIB = 1 << 30
VROOT = "/mnt/virtual"
CLYDE = ROOT + "90 22 0:77 / /mnt/virtual/clyde rw shared:9 - fuse.clyde clyde rw,user_id=0\n"
linux = pytest.mark.linux


def usage(tmp_path, monkeypatch, used_pct, total=10_000 * GIB, mounts=None, table=ROOT):
    (tmp_path / "data").mkdir(exist_ok=True)
    monkeypatch.setattr(pf, "_free", lambda _p: (int(total * (100 - used_pct) / 100), total))
    settings = make_settings(config=(tmp_path / "config").as_posix(), data=(tmp_path / "data").as_posix(), mounts=mounts)
    paths = SimpleNamespace(root=tmp_path / "state")
    return CheckContext(settings, None, paths, 8080, Host(table))


@pytest.mark.parametrize(("used", "status", "level"), [
    (0, "ok", "ok"), (69.9, "ok", "ok"), (70, "info", "candidates"), (79.9, "info", "candidates"),
    (80, "warn", "warning"), (85, "warn", "protect"), (89.9, "warn", "protect"), (90, "warn", "critical"),
])  # fmt: skip
def test_the_levels_of_the_data_root(tmp_path, monkeypatch, used, status, level):
    res = pf.check_data_usage(usage(tmp_path, monkeypatch, used))
    assert (res.status, res.data["level"]) == (status, level)
    assert f"{int(used)}% full" in res.summary and res.summary.startswith("critical:") is (level == "critical")
    assert (res.hint is None) is (level == "ok")


@pytest.mark.parametrize(("used", "total", "free_space"), [(96, 10_000 * GIB, "warn"), (85, 50 * GIB, "warn"),
                                                          (99.9, 500 * GIB, "fail")])  # fmt: skip
def test_one_full_disk_raises_one_alarm(tmp_path, monkeypatch, used, total, free_space):
    ctx = usage(tmp_path, monkeypatch, used, total)
    assert pf.check_free_space(ctx).status == free_space
    res = pf.check_data_usage(ctx)
    assert res.status == "info" and "storage.free_space" in res.summary and res.data["level"] != "ok"


def test_an_absent_external_data_root_is_not_measured(tmp_path, monkeypatch):
    ctx = usage(tmp_path, monkeypatch, 95, mounts={"data_root": nfs()})
    assert pf.check_data_usage(ctx) is None


def test_a_read_error_is_left_to_the_free_space_check(tmp_path, monkeypatch):
    ctx = usage(tmp_path, monkeypatch, 95)

    def gone(_path):
        raise OSError(errno.EIO, "I/O error")

    monkeypatch.setattr(pf, "_free", gone)
    assert pf.check_data_usage(ctx) is None


# ---------------------------------------------------------------- the streaming mount


def app(role, app_id):
    data = make(id=app_id, name=app_id.capitalize(),
                containers=main_with(mounts=[{"kind": "virtual", "role": role, "target": "/mnt/virtual"}]))  # fmt: skip
    return parse_manifest(yaml.safe_dump(data), f"{app_id}/app.yml")


def virtual(monkeypatch, tmp_path, *, root=VROOT, installed=("clyde",), table=CLYDE, why=None):
    """A context with one streaming app and one player, and the look replaced by its answer ``why``."""
    looked = []
    monkeypatch.setattr(records, "installed_apps", lambda _db: list(installed))
    monkeypatch.setattr(virtual_probe, "problem", lambda path, lock: looked.append((path, lock)) or why)
    settings = make_settings()
    settings.paths.virtual_root = root
    manifests = (app("provider", "clyde"), app("consumer", "player"))
    return CheckContext(settings, None, SimpleNamespace(locks=tmp_path / "locks"), 8080, Host(table), db=object(),
                        registry=SimpleNamespace(all=lambda: manifests)), looked  # fmt: skip


@pytest.mark.parametrize("change", [{"root": None}, {"installed": ()}, {"installed": ("player",)}])
def test_silent_without_the_setting_or_a_streaming_app(monkeypatch, tmp_path, change):
    ctx, looked = virtual(monkeypatch, tmp_path, **change)
    assert pf.check_virtual_mount(ctx) is None and looked == []


def test_a_readable_mount_is_ok(monkeypatch, tmp_path):
    ctx, looked = virtual(monkeypatch, tmp_path)
    res = pf.check_virtual_mount(ctx)
    assert res.status == "ok" and "Clyde" in res.summary
    assert looked == [("/mnt/virtual/clyde", str(tmp_path / "locks" / "virtual-mount-clyde.lock"))]


def test_a_dead_mount_warns_and_names_the_app(monkeypatch, tmp_path):
    ctx, _ = virtual(monkeypatch, tmp_path, why="it did not answer within 5 seconds")
    res = pf.check_virtual_mount(ctx)
    assert res.status == "warn" and "Clyde (/mnt/virtual/clyde): it did not answer" in res.summary
    assert "hull restart clyde" in res.hint and res.data == {"apps": ["clyde"]}


def test_a_folder_without_a_mount_is_never_taken_for_a_live_one(monkeypatch, tmp_path):
    """The empty folder below would read fine."""
    ctx, looked = virtual(monkeypatch, tmp_path, table=ROOT)
    res = pf.check_virtual_mount(ctx)
    assert res.status == "warn" and "nothing is mounted there" in res.summary and looked == []


def test_an_unreadable_mount_table_is_a_warning(monkeypatch, tmp_path):
    ctx, looked = virtual(monkeypatch, tmp_path, table=None)
    assert pf.check_virtual_mount(ctx).status == "warn" and looked == []


def test_a_look_that_hangs_is_ended_within_its_limit(monkeypatch, tmp_path):
    started = []
    real = subprocess.Popen
    monkeypatch.setattr(virtual_probe.subprocess, "Popen", lambda *a, **k: started.append(real(*a, **k)) or started[-1])
    monkeypatch.setattr(virtual_probe, "_SCRIPT", "import time; time.sleep(120)")
    monkeypatch.setattr(virtual_probe, "LIMIT_S", 1.0)
    before = time.monotonic()
    assert virtual_probe.problem(str(tmp_path), str(tmp_path / "lock")) == "it did not answer within 1 seconds"
    assert time.monotonic() - before < 30 and started[0].poll() is not None  # no child is left


def test_a_child_that_survives_the_kill_does_not_hold_the_check(monkeypatch, tmp_path):
    """A process that waits in the kernel does not die from a kill: the check goes on without it."""
    class Stuck:
        killed = False

        def __init__(self, *_a, **_k):
            pass

        def wait(self, timeout):
            raise subprocess.TimeoutExpired("probe", timeout)

        def kill(self):
            Stuck.killed = True

    monkeypatch.setattr(virtual_probe.subprocess, "Popen", Stuck)
    assert "did not answer" in virtual_probe.problem(str(tmp_path), str(tmp_path / "lock")) and Stuck.killed


@pytest.mark.parametrize(("code", "text"), [(errno.ENOTCONN, "ENOTCONN"), (errno.EACCES, "EACCES"), (200, "earlier check"),
                                            (201, "could not be checked"), (-9, "could not be checked"), (1, "could not be checked")])  # fmt: skip
def test_the_answer_says_why(monkeypatch, tmp_path, code, text):
    monkeypatch.setattr(virtual_probe.subprocess, "Popen", lambda *_a, **_k: SimpleNamespace(wait=lambda _t: code))
    assert text in virtual_probe.problem(str(tmp_path), str(tmp_path / "lock"))
    assert virtual_probe.look(str(tmp_path), str(tmp_path / "lock")).dead is text.startswith("E")  # only the folder's own error


@linux
def test_the_real_look_lists_the_folder_and_opens_no_file(tmp_path):
    media = tmp_path / "mount"
    media.mkdir()
    os.mkfifo(media / "film.mkv")  # opening it to read would block until the limit
    lock = tmp_path / "lock"
    assert virtual_probe.problem(str(media), str(lock)) is None
    assert "ENOENT" in virtual_probe.problem(str(tmp_path / "gone"), str(lock))
    assert "could not be checked" in virtual_probe.problem(str(media), str(tmp_path / "no" / "lock"))


@linux
def test_which_local_files_exist(tmp_path):
    root, lock = tmp_path / "data", str(tmp_path / "lock")
    for name in ("full", "emptied"):
        (root / name).mkdir(parents=True)
    (root / "full/film.mkv").write_bytes(b"x")
    (root / "full/none.mkv").write_bytes(b"")
    (root / "full/dangling.mkv").symlink_to(root / "nowhere")
    files = {n: str(root / n) for n in ("full/film.mkv", "full/none.mkv", "full/dangling.mkv", "full/gone.mkv")}
    folders = [str(root / n) for n in ("full", "emptied", "missing")]
    state, away = virtual_probe.existing(files.values(), folders, str(root), "/mnt/virtual", lock)
    assert {n: state[p] for n, p in files.items()} == {"full/film.mkv": "yes", "full/none.mkv": "no",
                                                       "full/dangling.mkv": "unknown", "full/gone.mkv": "no"}  # fmt: skip
    assert away == {str(root / "missing")}  # the emptied folder is on the disk of the media folder
    empty = tmp_path / "empty"
    (empty / "movies").mkdir(parents=True)
    (empty / "movies").rmdir()
    assert virtual_probe.existing([], [], str(empty), "/mnt/virtual", lock)[1] == {str(empty)}


@linux
@pytest.mark.parametrize("broken", ["raise OSError(5, 'broken')", "return b''"])
def test_a_local_file_that_cannot_be_read_is_not_proven(monkeypatch, tmp_path, broken):
    film = tmp_path / "film.mkv"
    film.write_bytes(b"x")
    begin = f"import os\ndef _read(*_a):\n    {broken}\nos.read = _read\n"
    monkeypatch.setattr(virtual_probe, "_EXISTING", begin + virtual_probe._EXISTING)
    state, _ = virtual_probe.existing([str(film)], [], str(tmp_path), "/mnt/virtual", str(tmp_path / "lock"))
    assert state == {str(film): "unknown"}


@linux
def test_a_local_file_whose_reading_hangs_ends_the_look(monkeypatch, tmp_path):
    (tmp_path / "film.mkv").write_bytes(b"x")
    begin = "import os, time\nos.read = lambda *_a: time.sleep(300)\n"
    monkeypatch.setattr(virtual_probe, "_EXISTING", begin + virtual_probe._EXISTING)
    monkeypatch.setattr(virtual_probe, "LONG_LIMIT_S", 1.0)
    with pytest.raises(virtual_probe.ProbeError, match="within 1 seconds"):
        virtual_probe.existing([str(tmp_path / "film.mkv")], [], str(tmp_path), "/mnt/virtual", str(tmp_path / "lock"))


@linux
def test_an_empty_folder_on_another_disk_may_be_unmounted(tmp_path):
    with tempfile.TemporaryDirectory(dir="/dev/shm") as other:
        if os.stat(other).st_dev == os.stat(tmp_path).st_dev:
            pytest.skip("no second filesystem here")
        (tmp_path / "x").write_bytes(b"x")
        assert virtual_probe.existing([], [other], str(tmp_path), "/mnt/virtual", str(tmp_path / "lock"))[1] == {other}


@linux
@pytest.mark.parametrize("script", ["_LISTING", "_EXISTING"])
def test_a_long_look_that_sleeps_is_ended_and_gives_its_lock_back(monkeypatch, tmp_path, script):
    lock = str(tmp_path / "lock")

    def ask():
        if script == "_LISTING":
            return virtual_probe.listing(str(tmp_path), [], lock)
        return virtual_probe.existing([], [], str(tmp_path), "/mnt/virtual", lock)

    with monkeypatch.context() as m:
        m.setattr(virtual_probe, script, virtual_probe._LOCKED + "time.sleep(300)\n")
        m.setattr(virtual_probe, "LONG_LIMIT_S", 1.0)
        with pytest.raises(virtual_probe.ProbeError, match="within 1 seconds"):
            ask()
    assert ask()  # nobody holds the lock any more


@linux
def test_a_stuck_look_keeps_the_next_one_from_starting(tmp_path):
    """The lock lives as long as the stuck process, whichever process started it."""
    lock = tmp_path / "lock"
    hold = "import fcntl, os, sys, time\nfd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)\n" \
           "fcntl.flock(fd, fcntl.LOCK_EX)\nprint('held', flush=True)\ntime.sleep(120)\n"
    child = subprocess.Popen([sys.executable, "-c", hold, str(lock)], stdout=subprocess.PIPE)
    try:
        assert child.stdout.readline().strip() == b"held"
        assert "an earlier check" in virtual_probe.problem(str(tmp_path), str(lock))
    finally:
        child.kill()
        child.wait()
        child.stdout.close()
    assert virtual_probe.problem(str(tmp_path), str(lock)) is None


def test_a_long_question_ends_too_and_says_why(monkeypatch, tmp_path):
    class Stuck:
        stdin = stdout = SimpleNamespace(close=lambda: None)
        killed = False

        def __init__(self, *_a, **_k):
            pass

        def communicate(self, _question, limit):
            raise subprocess.TimeoutExpired("look", limit)

        def kill(self):
            Stuck.killed = True

        def wait(self, limit):  # not even the kill ends it
            raise subprocess.TimeoutExpired("look", limit)

    monkeypatch.setattr(virtual_probe.subprocess, "Popen", Stuck)
    with pytest.raises(virtual_probe.ProbeError, match="did not answer within 90 seconds"):
        virtual_probe.listing(str(tmp_path), {"a"}, str(tmp_path / "lock"))
    assert Stuck.killed

    def ended(code, out=b""):
        monkeypatch.setattr(virtual_probe.subprocess, "Popen",
                            lambda *_a, **_k: SimpleNamespace(communicate=lambda _q, _t: (out, None), returncode=code))  # fmt: skip

    for code, out, why in ((errno.ENOTCONN, b"", "ENOTCONN"), (200, b"", "earlier check"), (0, b"[1, {", "cut off")):
        ended(code, out)
        with pytest.raises(virtual_probe.ProbeError, match=why):
            virtual_probe.existing({"/a"}, {"/"}, "/", str(tmp_path), str(tmp_path / "lock"))


@linux
def test_the_listing_reads_the_wanted_folders_and_opens_no_file(tmp_path):
    mount, lock = tmp_path / "mount", str(tmp_path / "lock")
    for folder in ("Film", "Film (2)", "Other"):
        (mount / folder).mkdir(parents=True)
    (mount / "Film" / "a.mkv").write_bytes(b"123")
    os.mkfifo(mount / "Film" / "pipe.mkv")
    (mount / "Film" / "link.mkv").symlink_to("a.mkv")
    (mount / "loose.mkv").write_bytes(b"1")
    assert virtual_probe.listing(str(mount), {"Film", "loose.mkv", "gone"}, lock) == (4, {"Film": {"a.mkv": 3}, "Film (2)": {}})
    with pytest.raises(virtual_probe.ProbeError, match="ENOENT"):
        virtual_probe.listing(str(tmp_path / "gone"), {"Film"}, lock)


@linux
def test_a_file_is_gone_only_when_that_is_certain(tmp_path):
    data, virtual = tmp_path / "data", tmp_path / "virtual"
    for folder in (data / "films", data / "empty", virtual / "clyde"):
        folder.mkdir(parents=True)
    (data / "films" / "here.mkv").write_bytes(b"1")
    (virtual / "clyde" / "far.mkv").write_bytes(b"1")
    (data / "films" / "far.mkv").symlink_to(virtual / "clyde" / "far.mkv")
    (data / "films" / "dead.mkv").symlink_to("/nowhere")
    (data / "films" / "good.mkv").symlink_to("here.mkv")
    names = {n: str(data / "films" / f"{n}.mkv") for n in ("here", "far", "dead", "good", "gone")}
    state, away = virtual_probe.existing(names.values(), [str(data / "empty"), str(data / "no")], str(data), str(virtual),
                                         str(tmp_path / "lock"))  # fmt: skip
    assert {n: state[p] for n, p in names.items()} == {
        "here": "yes", "good": "yes", "gone": "no", "far": "unknown", "dead": "unknown"}
    assert away == {str(data / "no")}
