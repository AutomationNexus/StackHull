"""The node agent's backup-metrics script reads a PVE schedule or says it cannot (never a guessed weekly)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

import stackhull.observe as observe_pkg
from stackhull.core import naming
from stackhull.observe import loki_login

SCRIPT = Path(observe_pkg.__file__).parent / "agent_files" / "hull-backup-metrics.py"
LOKI = Path(observe_pkg.__file__).parents[1] / "apps" / "loki"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("hull_backup_metrics", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(("schedule", "seconds"), [("daily", 86400), ("monthly", 31 * 86400), ("sat 02:00", 7 * 86400),
                                                    ("02:30", 86400), ("mon,thu 01:00", 4 * 86400)])  # fmt: skip
def test_a_readable_schedule_gives_its_longest_gap(script, schedule, seconds):
    assert script.interval(schedule) == seconds


@pytest.mark.parametrize("schedule", ["*-*-01 02:00", "2026-12-24 03:00", "sat 02:00 extra", "xx:yy"])
def test_an_unreadable_schedule_sets_no_interval(script, schedule):
    assert script.interval(schedule) is None


def test_a_template_is_not_reported_as_a_guest_without_a_backup_job(script, tmp_path, monkeypatch):
    node = script.socket.gethostname().split(".", 1)[0]
    guests = [{"vmid": 1, "node": node, "template": 0}, {"vmid": 2, "node": node}, {"vmid": 3, "node": node, "template": 1},
              {"vmid": 4, "node": "other-node"}]  # fmt: skip
    answers = {"/cluster/resources": guests, "/cluster/backup": [{"all": 1, "exclude": "2,3", "schedule": "daily"}],
               "/cluster/backup-info/not-backed-up": [{"vmid": 2}, {"vmid": 3}]}  # fmt: skip
    monkeypatch.setattr(script, "pvesh", lambda path, **params: answers.get(path, []))
    monkeypatch.setattr(script, "TEXTFILE_DIR", str(tmp_path))
    assert script.main() == 0
    text = (tmp_path / script.OUT).read_text(encoding="ascii")
    covered = [line for line in text.splitlines() if line.startswith("hull_backup_job_covered{")]
    assert covered == ['hull_backup_job_covered{vmid="1"} 1', 'hull_backup_job_covered{vmid="2"} 0']
    assert 'vmid="3"' not in text


def test_the_loki_login_user_is_the_one_its_bundle_names():
    # the health probe's auth user and the gateway's basic-auth user are written out in the bundle files
    app = (LOKI / "app.yml").read_text(encoding="utf-8")
    gateway = (LOKI / "files" / "gateway.yml.j2").read_text(encoding="utf-8")
    assert loki_login.USER == naming.SCRAPE_USER
    assert f"auth: {{ user: {loki_login.USER}, secret: {loki_login.SECRET} }}" in app
    assert f'- "{loki_login.USER}:{{{{ secret(\'{loki_login.SECRET}_hash\') }}}}"' in gateway
