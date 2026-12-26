"""The self-update drill on a real host: cut the finisher off at each step and look at what is left.

It installs StackHull with ``install.sh``, updates and rolls back many times, and takes the service down. So it runs only
with ``HULL_UPDATE_DRILL=1``, as root, on a throw-away Linux machine without StackHull (the weekly ``Docker tests``
workflow), and it leaves the install behind. ``HULL_DRILL_WHEEL`` names the wheel built from this tree. Two copies of it
are installed, ``+drill.1`` and ``+drill.2``; the newer one brings a database migration, so the older one refuses a
database the newer one has opened.

A server restart is imitated: the finisher stands still at the step, then its unit and the service are stopped as in a
shutdown, and only the service is started again. What a real power cut does to unwritten pages is not covered.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
import zipfile
from functools import partial
from pathlib import Path

import pytest

HERE, REPO = Path(__file__).parent, Path(__file__).parents[2]
RUN, OPT, STATE = Path("/run/hull-drill"), Path("/opt/stackhull"), Path("/var/lib/stackhull")
WHEELS = Path("/srv/hull-drill")  # not in /tmp: the service has its own (PrivateTmp)
MIGRATION = 9990
ENV = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8", "HOME": "/root"}

pytestmark = pytest.mark.skipif(os.environ.get("HULL_UPDATE_DRILL") != "1", reason="the drill needs HULL_UPDATE_DRILL=1")


def sh(*argv, check=True, timeout=900):
    done = subprocess.run([str(a) for a in argv], env=ENV, capture_output=True, text=True, timeout=timeout, check=False,
                          stdin=subprocess.DEVNULL)  # fmt: skip
    print("$", *argv, f"-> {done.returncode}\n{done.stdout[-3000:]}{done.stderr[-3000:]}")
    assert not check or done.returncode == 0, argv
    return done


def until(what, found, wait=180.0):
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if out := found():
            return out
        time.sleep(1)
    sh("systemctl", "status", "stackhull", "--no-pager", check=False)
    sh("journalctl", "-n", "150", "--no-pager", check=False)
    pytest.fail(f"not within {wait:.0f}s: {what}")


def running():
    """The version the service answers with, or ``None``."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:8800/api/health", timeout=3) as resp:
            doc = json.load(resp)
        return doc["version"] if doc.get("status") == "ok" else None
    except (OSError, ValueError):
        return None


def records():
    rows = [(f.stem, f.parent.name == "rollback", json.loads(f.read_text()))
            for f in [*(STATE / "selfupdate").glob("*.json"), *(STATE / "selfupdate/rollback").glob("*.json")]]  # fmt: skip
    return sorted(rows, key=lambda r: r[0])


def last():
    return records()[-1]


def migrated():
    conn = sqlite3.connect(f"file:{STATE}/hull.db?mode=ro", uri=True)
    try:
        return bool(conn.execute("SELECT 1 FROM schema_version WHERE version = ?", (MIGRATION,)).fetchone())
    finally:
        conn.close()


def make_wheels(out):
    spec = importlib.util.spec_from_file_location("relabel_wheel", REPO / "tests/gate/relabel_wheel.py")
    tool = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = tool
    spec.loader.exec_module(tool)
    base = Path(os.environ["HULL_DRILL_WHEEL"])
    wheels = []
    for n in (1, 2):
        src = out / str(n) / base.name
        src.parent.mkdir(parents=True)
        shutil.copyfile(base, src)
        with zipfile.ZipFile(src, "a") as z:
            z.writestr("hull_drill.pth", "import hull_drill\n")
            z.write(HERE / "hull_drill.py", "hull_drill.py")
            if n == 2:
                z.writestr(f"stackhull/core/migrations/{MIGRATION}_drill.sql", "CREATE TABLE drill (id INTEGER);\n")
        wheels.append(tool.relabel(src, f"drill.{n}", out))
    return wheels


class Host:
    def __init__(self, wheels):
        self.wheels = wheels
        self.old, self.new = (w.name.split("-")[1] for w in wheels)

    def act(self, *argv, cut=None, reboot=False):
        """Run one ``hull self-update ...``; return its record once it is final. ``busy`` (a start job runs) is retried."""
        for _ in range(12):
            before = last()[0] if records() else ""
            for name in ("cut", "at"):
                (RUN / name).unlink(missing_ok=True)
            if cut:
                (RUN / "cut").write_text(cut)
            with open(RUN / "cli.log", "w") as log:
                cli = subprocess.Popen(["/usr/local/bin/hull", "self-update", *map(str, argv)], env=ENV, stdout=log,
                                       stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)  # fmt: skip
            try:
                begun = until("the finisher began, or the command was refused", partial(self._begun, before, cli), 600)
                if begun == "refused":
                    print((RUN / "cli.log").read_text()[-2000:])
                    time.sleep(10)
                    continue
                if reboot:
                    until(f"the finisher stands at {cut}", lambda: (RUN / "at").exists())
                    self.check_unit()
                    self.reboot()
                if (RUN / "broken").exists() and reboot:
                    return last()[2]
                until("the record is closed", lambda: last()[2]["state"] in ("ok", "rolled_back", "failed"), 420)
                until("the service answers", running)
            finally:
                cli.kill()
                cli.wait()
            assert not cut or (RUN / "at").exists(), f"the finisher never came to {cut}"
            return last()[2]
        pytest.fail("the host never got quiet")

    @staticmethod
    def _begun(before, cli):
        rows = records()
        fresh = bool(rows) and rows[-1][0] > before
        if fresh and rows[-1][2]["state"] != "pending":
            return "refused" if rows[-1][2].get("reason") in ("busy", "state_changed") else "begun"
        return "refused" if cli.poll() is not None and not fresh else None

    def unit(self):
        ts, rollback, _doc = last()
        return f"hull-{'selfrollback' if rollback else 'selfupdate'}-{ts}.service"

    def check_unit(self):
        """systemd took the rules that start the finisher again."""
        out = sh("systemctl", "show", self.unit(), "-p", "Restart", "-p", "OnFailure", "-p", "StartLimitBurst").stdout
        assert "Restart=on-failure" in out and "OnFailure=stackhull.service" in out and "StartLimitBurst=5" in out

    def reboot(self):
        sh("systemctl", "stop", self.unit())
        sh("systemctl", "stop", "stackhull")
        assert sh("systemctl", "is-active", self.unit(), check=False).returncode != 0
        sh("systemctl", "start", "stackhull")

    def update(self, **k):
        return self.act("--wheel", self.wheels[1], "--yes", **k)

    def rollback(self, **k):
        return self.act("--rollback", "--confirm", **k)

    def on(self, version):
        """``version`` answers, is the installed one, and runs on a database of its own kind."""
        assert until("the service answers", running) == version
        assert os.readlink(OPT / "current") == f"venv-{version}"
        assert migrated() == (version == self.new)

    def back_to_old(self):
        doc = self.rollback()
        assert doc["state"] == "ok", doc
        self.on(self.old)


@pytest.fixture(scope="module")
def host():
    assert sys.platform == "linux" and os.geteuid() == 0 and Path("/run/systemd/system").is_dir(), "root and systemd"
    assert not OPT.exists() and not STATE.exists(), "StackHull is installed here: the drill needs a throw-away machine"
    h = Host(make_wheels(WHEELS))
    sh("bash", REPO / "install.sh", "--wheel", h.wheels[0], "--yes")
    RUN.mkdir(mode=0o700)
    h.on(h.old)
    return h


@pytest.fixture(autouse=True)
def tidy(request):
    yield
    if RUN.is_dir():
        for f in RUN.iterdir():
            f.unlink()


def test_an_update_nobody_cuts(host):
    doc = host.update()
    assert doc["state"] == "ok" and doc.get("reason") is None and "undoing" not in doc
    host.on(host.new)
    host.back_to_old()


@pytest.mark.parametrize("cut", ["running:1 KILL", "stop:1 KILL", "copy_live_db:1 KILL", "_swap:1 KILL", "start:1 KILL",
                                 "_swap:1 TERM"])  # fmt: skip
def test_a_killed_finisher_is_started_again_and_ends_the_update(host, cut):
    doc = host.update(cut=cut)
    assert doc["state"] == "ok" and doc.get("reason") is None
    host.on(host.new)
    host.back_to_old()


@pytest.mark.parametrize("step", ["running:1", "stop:1", "copy_live_db:1", "_swap:1", "start:1"])
def test_a_server_restart_in_the_update_closes_the_record(host, step):
    doc = host.update(cut=f"{step} HOLD", reboot=True)
    switched = step in ("_swap:1", "start:1")
    assert (doc["state"], doc["reason"]) == ("ok" if switched else "failed", "interrupted")
    host.on(host.new if switched else host.old)
    if switched:
        host.back_to_old()


def test_a_finisher_that_always_dies_does_not_keep_the_service_down(host):
    doc = host.update(cut="stop:1 ALWAYS")
    assert (doc["state"], doc["reason"]) == ("failed", "interrupted")
    host.on(host.old)


@pytest.mark.parametrize("cut", [None, "stop:2 KILL", "_restore_db:1 KILL", "_swap:2 KILL"])
def test_a_broken_new_version_is_undone(host, cut):
    (RUN / "broken").touch()
    doc = host.update(cut=cut)
    assert doc["state"] == "rolled_back"
    host.on(host.old)


@pytest.mark.parametrize("cut", ["stop:1 KILL", "copy_live_db:1 KILL", "_restore_db:1 KILL", "_swap:1 KILL"])
def test_a_killed_rollback_goes_on(host, cut):
    assert host.update()["state"] == "ok"
    assert host.rollback(cut=cut)["state"] == "ok"
    host.on(host.old)


@pytest.mark.parametrize("step", ["copy_live_db:1", "_restore_db:1", "_swap:1"])
def test_a_server_restart_in_the_rollback_closes_the_record(host, step):
    assert host.update()["state"] == "ok"
    doc = host.rollback(cut=f"{step} HOLD", reboot=True)
    switched = step == "_swap:1"
    assert (doc["state"], doc["reason"]) == ("ok" if switched else "failed", "interrupted")
    assert ("changes_in" in doc) == (step == "_restore_db:1")  # the newer version runs on the database of before
    host.on(host.old if switched else host.new)
    if not switched:
        host.back_to_old()  # the rollback can be started again


def test_the_hand_steps_bring_the_old_version_back(host):
    """The new version never starts and the finisher is gone, so nothing repairs it: these commands do."""
    (RUN / "broken").touch()
    host.update(cut="start:1 HOLD", reboot=True)
    time.sleep(15)
    assert running() is None and os.readlink(OPT / "current") == f"venv-{host.new}"
    ts = last()[0]
    # docs/troubleshooting.md, "StackHull does not start after an update", has the same commands: change both together
    steps = f"""
        set -eu
        systemctl stop stackhull
        ls -l /opt/stackhull
        ls -l /var/lib/stackhull/selfupdate
        ls -l /var/lib/stackhull/selfupdate/{ts}
        mkdir -m 700 /root/stackhull-before
        cp -a /var/lib/stackhull/hull.db* /root/stackhull-before/
        rm -f /var/lib/stackhull/hull.db-wal /var/lib/stackhull/hull.db-shm /var/lib/stackhull/hull.db-journal
        cp /var/lib/stackhull/selfupdate/{ts}/hull.db /var/lib/stackhull/hull.db
        chmod 600 /var/lib/stackhull/hull.db
        ln -sfn venv-{host.old} /opt/stackhull/current
        systemctl start stackhull
    """
    # the newer version ends before it opens the database here, so the copy step is proven on one it had migrated
    conn = sqlite3.connect(STATE / "hull.db")
    with conn:
        conn.execute("INSERT INTO schema_version VALUES (?, '2026-01-01T00:00:00Z')", (MIGRATION,))
    conn.close()
    sh("bash", "-c", steps)
    host.on(host.old)
    doc = until("the record is closed", lambda: last()[2]["state"] == "failed" and last()[2])
    assert doc["reason"] == "interrupted"
    (RUN / "broken").unlink()
    assert host.update()["state"] == "ok"  # and the next update works again
    host.on(host.new)
