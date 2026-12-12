"""The unit's ``ExecStart``: pointed at the current entry point once at ``serve`` start, and ``install.unit_exec``."""

from __future__ import annotations

import os
import subprocess
from types import SimpleNamespace

import pytest

import stackhull.api.listeners as listeners
import stackhull.cli as cli
from stackhull.core import unit, unit_exec_check
from stackhull.core.checks import CheckContext

OLD = "/opt/stackhull/current/bin/cs"
NEW = "/opt/stackhull/current/bin/stackhull"


class Recorder:
    """A systemd that records every call; only ``daemon_reload`` is expected."""

    calls: list[str] = []

    def __init__(self, *a, **k) -> None:
        pass

    def daemon_reload(self) -> None:
        Recorder.calls.append("daemon-reload")

    def __getattr__(self, name):
        def record(*a, **k):
            Recorder.calls.append(name)

        return record


@pytest.fixture
def host(tmp_path, monkeypatch):
    """An /opt/stackhull install root holding the unit an earlier install wrote."""
    monkeypatch.setenv("CS_INSTALL_ROOT", str(tmp_path))
    monkeypatch.setattr(unit_exec_check, "is_opt_install", lambda: True)
    Recorder.calls = []
    monkeypatch.setattr(unit, "Systemd", Recorder)
    path = tmp_path / "etc/systemd/system/stackhull.service"
    path.parent.mkdir(parents=True)
    path.write_bytes(unit.render_unit(OLD).encode())
    return SimpleNamespace(root=tmp_path, unit=path)


def started(monkeypatch):
    runs = []
    monkeypatch.setattr(listeners, "serve", lambda port: runs.append(port) or 0)
    monkeypatch.setattr(cli, "raise_fd_limit", lambda: None)
    return lambda: cli._serve(SimpleNamespace(port=8800))


def ctx():
    return CheckContext(None, None, None, 8800, None)


def test_exec_path_follows_the_install_target():
    assert unit.EXEC_PATH == NEW
    assert f"ExecStart={NEW} serve\n" in unit.render_unit()


def test_unit_exec_is_rewritten_once_at_start(host, monkeypatch):
    serve = started(monkeypatch)
    assert serve() == 0
    assert host.unit.read_bytes().decode() == unit.render_unit()  # only the executable changed
    assert Recorder.calls == ["daemon-reload"]
    before = host.unit.stat().st_mtime_ns
    assert serve() == 0
    assert Recorder.calls == ["daemon-reload"] and host.unit.stat().st_mtime_ns == before  # nothing the second time


def test_unit_rewrite_keeps_a_custom_config(host):
    text = unit.render_unit(OLD).replace(f"ExecStart={OLD} serve", f"ExecStart=-{OLD} serve --port 8810 --config /etc/x")
    text = text.replace("RestartSec=5", "RestartSec=9\nEnvironment=LANG=C.UTF-8")
    host.unit.write_bytes(text.encode())
    assert unit.ensure_unit_exec(host.unit)
    assert host.unit.read_bytes().decode() == text.replace(f"-{OLD} ", f"-{NEW} ")
    assert unit.unit_exec(host.unit) == ("ok", NEW)


@pytest.mark.parametrize("exec_start", [
    "/usr/local/bin/cs serve",                  # outside current/bin/
    "/opt/stackhull/venv-1.0.2/bin/cs serve",   # a pinned venv
    "/opt/stackhull/current/bin/python -m stackhull serve",  # another file in current/bin/
    "/usr/bin/env cs serve",
])  # fmt: skip
def test_a_custom_exec_start_is_left_alone(host, exec_start):
    text = unit.render_unit(OLD).replace(f"{OLD} serve", exec_start)
    host.unit.write_bytes(text.encode())
    assert unit.unit_exec(host.unit)[0] == "custom"
    assert not unit.ensure_unit_exec(host.unit)
    assert host.unit.read_bytes().decode() == text and Recorder.calls == []


def test_two_exec_start_lines_are_left_alone(host):
    text = unit.render_unit(OLD).replace(f"ExecStart={OLD} serve", f"ExecStart=\nExecStart={OLD} serve")
    host.unit.write_bytes(text.encode())
    assert unit.unit_exec(host.unit) == ("custom", None)
    assert not unit.ensure_unit_exec(host.unit) and host.unit.read_bytes().decode() == text


def test_the_unit_rewrite_never_restarts_anything(host, monkeypatch):
    started(monkeypatch)()
    assert Recorder.calls == ["daemon-reload"]  # no stop, start, restart or enable


def test_no_unit_and_a_dev_install_change_nothing(host, monkeypatch):
    host.unit.unlink()
    assert unit.unit_exec(host.unit) == ("missing", None)
    assert not unit_exec_check.ensure_at_start() and Recorder.calls == []
    host.unit.write_bytes(unit.render_unit(OLD).encode())
    monkeypatch.setattr(unit_exec_check, "is_opt_install", lambda: False)
    assert not unit_exec_check.ensure_at_start()
    assert unit.unit_exec(host.unit)[0] == "old" and unit_exec_check.check_unit_exec(ctx()) is None


def test_a_failed_rewrite_does_not_stop_the_start(host, monkeypatch):
    def deny(*a, **k):
        raise PermissionError(13, "denied")

    monkeypatch.setattr(unit, "atomic_write", deny)
    assert started(monkeypatch)() == 0
    assert unit.unit_exec(host.unit)[0] == "old" and Recorder.calls == []


def test_a_unit_that_is_not_utf8_is_left_alone_and_the_start_goes_on(host, monkeypatch):
    raw = unit.render_unit(OLD).replace("Stackhull manager", "Stackhull \xe9").encode("latin-1")
    host.unit.write_bytes(raw)
    assert started(monkeypatch)() == 0  # nothing escapes into serve
    assert host.unit.read_bytes() == raw and Recorder.calls == []
    assert unit.unit_exec(host.unit) == ("custom", None)


def test_a_reload_that_times_out_does_not_stop_the_start(host, monkeypatch):
    def slow(self):
        raise subprocess.TimeoutExpired(["systemctl", "daemon-reload"], 120)

    monkeypatch.setattr(Recorder, "daemon_reload", slow)
    assert started(monkeypatch)() == 0
    assert unit.unit_exec(host.unit)[0] == "ok"  # the file was written before the reload ran past its time


def test_an_unexpected_error_in_the_link_step_does_not_stop_the_start(host, monkeypatch):
    def boom():
        raise ValueError("unexpected")

    monkeypatch.setattr(unit_exec_check, "repoint_links", boom)
    assert started(monkeypatch)() == 0
    assert unit.unit_exec(host.unit)[0] == "ok" and Recorder.calls == ["daemon-reload"]


def test_doctor_reports_the_unit_exec(host):
    res = unit_exec_check.check_unit_exec(ctx())
    assert (res.id, res.status) == ("install.unit_exec", "warn") and OLD in res.summary
    assert "systemctl restart stackhull" in res.hint
    unit.ensure_unit_exec(host.unit)
    assert unit_exec_check.check_unit_exec(ctx()).status == "ok"
    host.unit.write_bytes(unit.render_unit("/usr/local/bin/mine").encode())
    res = unit_exec_check.check_unit_exec(ctx())
    assert res.status == "ok" and "left alone" in res.summary
    host.unit.unlink()
    assert unit_exec_check.check_unit_exec(ctx()) is None


def test_the_start_also_repoints_the_command_links(host, monkeypatch):
    bin_dir = host.root / "usr/local/bin"
    bin_dir.mkdir(parents=True)
    try:
        (bin_dir / "cs").symlink_to(OLD)
    except OSError:
        pytest.skip("symlinks unavailable")
    (bin_dir / "stackhull").symlink_to("/somewhere/else")
    started(monkeypatch)()
    assert os.readlink(bin_dir / "cs") == NEW and os.readlink(bin_dir / "stackhull") == "/somewhere/else"
    assert Recorder.calls == ["daemon-reload"]


def _dropin(host, name, text):
    d = host.unit.with_name(host.unit.name + ".d")
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(text)


def test_doctor_lists_variables_a_drop_in_sets(host):
    _dropin(host, "state.conf", '[Service]\nEnvironment="CS_STATE_DIR=/srv/state" OTHER=1\n')
    _dropin(host, "log.conf", "[Service]\nEnvironment=CS_LOG_LEVEL=debug\nEnvironment=HULL_STATE_DIR=/srv/s\n")
    res = unit_exec_check.check_legacy_env(ctx())
    assert res.status == "ok"
    assert res.data["variables"] == {"CS_LOG_LEVEL": ["log.conf"], "CS_STATE_DIR": ["state.conf"],
                                     "HULL_STATE_DIR": ["log.conf"]}  # fmt: skip


def test_no_drop_in_variables_means_no_report(host):
    _dropin(host, "limits.conf", "[Service]\nLimitNOFILE=65536\nEnvironment=OTHER=1\n")
    assert unit_exec_check.check_legacy_env(ctx()) is None
