"""One run before a release: the version on PyPI updates to the wheel of this tree, goes back and updates again.

``HULL_DRILL_INSTALLER`` names the ``install.sh`` of the released version. The other drill starts from a wheel of this
tree, so the helper of the released version is only seen here.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from functools import partial
from pathlib import Path

import pytest
from drill import test_update_cut_off as d

HULL = "/usr/local/bin/hull"
OLD, NEW = "2.4.2", "2.6.0"
MARKED = f"{OLD}+drill.1"
FROM = d.WHEELS / "from"

pytestmark = d.pytestmark


class Released(d.Host):
    def __init__(self, old, new):
        self.wheels, self.old, self.new = [old, new], OLD, NEW

    def on(self, version):
        assert d.until("the service answers", d.running) == version
        assert os.readlink(d.OPT / "current") == f"venv-{version}"


def doctor():
    """The status of each check; 2.4.2 can hide a value without quotes, so its JSON is not always valid."""
    out = d.sh(HULL, "doctor", "--json", check=False).stdout
    try:
        json.loads(out)
    except json.JSONDecodeError as e:
        print("NOT JSON", repr(out[max(0, e.pos - 60):e.pos + 60]))
    found = re.findall(r'"id": "([^"]+)",\s*"status": "([^"]+)"', out)
    assert len(found) > 40, len(found)
    return dict(found)


def containers():
    ids = d.sh("docker", "ps", "-aq", "--no-trunc").stdout.split()
    assert ids
    fmt = "{{.Name}} {{.Id}} {{.State.StartedAt}} {{.State.Status}}"
    return sorted(line for line in d.sh("docker", "inspect", "-f", fmt, *ids).stdout.split("\n") if line)


def errors(since):
    out = d.sh("journalctl", "-u", "stackhull", "--since", f"@{since:.0f}", "--no-pager").stdout
    return [line for line in out.splitlines() if any(w in line for w in ("ERROR", "CRITICAL", "Traceback"))]


def marked(old):
    """The released wheel with the drill's cut points; the older module lacks some of the names."""
    src = FROM / "marked" / old.name
    src.parent.mkdir()
    shutil.copyfile(old, src)
    text = (d.HERE / "hull_drill.py").read_text()
    line = "    real = getattr(owner, attr)\n"
    assert text.count(line) == 1
    text = text.replace(line, "    real = getattr(owner, attr, None)\n    if real is None:\n        return\n")
    with zipfile.ZipFile(src, "a") as z:
        z.writestr("hull_drill.pth", "import hull_drill\n")
        z.writestr("hull_drill.py", text)
    spec = d.importlib.util.spec_from_file_location("relabel_wheel", d.REPO / "tests/gate/relabel_wheel.py")
    tool = d.importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = tool
    spec.loader.exec_module(tool)
    return tool.relabel(src, "drill.1", FROM)


def cut(host, where):
    """Start the update and kill the released helper after ``where``: the service must be left stopped."""
    for _ in range(12):
        before = d.last()[0]
        (d.RUN / "at").unlink(missing_ok=True)
        (d.RUN / "cut").write_text(where)
        with open(d.RUN / "cli.log", "w") as log:
            cli = subprocess.Popen([HULL, "self-update", "--wheel", str(host.wheels[1]), "--yes"], env=d.ENV, stdout=log,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)  # fmt: skip
        try:
            if d.until("the helper began, or was refused", partial(host._begun, before, cli), 600) == "refused":
                print((d.RUN / "cli.log").read_text()[-2000:])
                time.sleep(10)
                continue
            d.until(f"the helper was cut at {where}", (d.RUN / "at").exists, 300)
            time.sleep(20)
            assert d.running() is None, "the service came back by itself"
            return
        finally:
            cli.kill()
            cli.wait()
    pytest.fail("the host never got quiet")


@pytest.fixture(scope="module")
def host():
    assert sys.platform == "linux" and os.geteuid() == 0 and Path("/run/systemd/system").is_dir(), "root and systemd"
    assert not d.OPT.exists() and not d.STATE.exists(), "StackHull is installed here"
    FROM.mkdir(parents=True)
    d.sh(sys.executable, "-m", "pip", "download", "--no-deps", "--dest", FROM, f"stackhull=={OLD}")
    old = next(FROM.glob(f"stackhull-{OLD}-*.whl"))
    built = Path(os.environ["HULL_DRILL_WHEEL"])
    assert built.name.split("-")[1] == NEW
    new = FROM / built.name
    shutil.copyfile(built, new)
    d.sh("bash", os.environ["HULL_DRILL_INSTALLER"], "--wheel", old, "--yes")
    d.RUN.mkdir(mode=0o700)
    h = Released(old, new)
    h.on(OLD)
    d.sh(HULL, "setup", "--yes", "--config-root", d.WHEELS / "config", "--data-root", d.WHEELS / "data", "--v6-mode", "off")
    d.sh(HULL, "install", "heimdall", "--yes", "--exposure", "internal", timeout=1200)
    return h


def test_the_released_version_updates_goes_back_and_updates_again(host):
    odd, apps, checks, begun = [], containers(), doctor(), time.time()

    def same(when):
        if (now := containers()) != apps:
            odd.append(f"containers changed {when}: {apps} -> {now}")

    doc = host.update()
    assert doc["state"] == "ok" and not doc.get("reason"), doc
    host.on(NEW)
    same("by the update")
    now = doctor()
    odd += [f"doctor {k}: {checks.get(k)} -> {v}" for k, v in now.items() if v in ("warn", "fail") and checks.get(k) != v]
    print("DOCTOR", {s: list(now.values()).count(s) for s in sorted(set(now.values()))}, "new", sorted(set(now) - set(checks)))
    doc = host.rollback()
    assert doc["state"] == "ok", doc
    host.on(OLD)
    same("by the rollback")
    assert host.update()["state"] == "ok"
    host.on(NEW)
    same("by the second update")
    odd += errors(begun)
    d.sh(HULL, "redeploy", "heimdall", timeout=1200)
    d.sh(HULL, "backup", "run", timeout=1200)
    print("AFTER", *containers(), sep="\n")
    assert host.rollback()["state"] == "ok"
    host.on(OLD)
    print("ODD", len(odd), *odd, sep="\n")
    assert not odd


def test_a_cut_after_the_switch_ends_on_the_new_version(host):
    """The documented way out: ``systemctl start stackhull``."""
    host.wheels[1], new = marked(host.wheels[0]), host.wheels[1]
    assert host.update()["state"] == "ok"
    host.on(MARKED)
    host.wheels[1], apps = new, containers()
    cut(host, "_swap:1 KILL")
    assert os.readlink(d.OPT / "current") == f"venv-{NEW}"
    d.sh("systemctl", "start", "stackhull")
    host.on(NEW)
    doc = d.until("the record is closed", lambda: d.last()[2]["state"] in ("ok", "failed") and d.last()[2])
    assert (doc["state"], doc.get("reason")) == ("ok", "interrupted"), doc
    assert containers() == apps
    back = host.rollback()
    assert back["state"] == "ok", back
    host.on(MARKED)
    assert containers() == apps


def test_a_cut_before_the_switch_leaves_the_old_version_and_a_later_update_works(host):
    """The documented way out: start the service, wait 15 minutes, update again."""
    apps = containers()
    cut(host, "stop:1 KILL")
    assert os.readlink(d.OPT / "current") == f"venv-{MARKED}"
    d.sh("systemctl", "start", "stackhull")
    host.on(MARKED)
    time.sleep(15 * 60 + 15)
    assert host.update()["state"] == "ok"
    host.on(NEW)
    assert containers() == apps
