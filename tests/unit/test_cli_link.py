"""``install.cli_link``: the ``stackhull`` command on an /opt/stackhull install, and ``cs doctor --fix`` for it."""

from __future__ import annotations

import json
import os
import sys

import pytest
from _cli_helpers import CliHost

from stackhull.core import cli_link
from stackhull.core.checks import CheckContext

TARGET = "/opt/stackhull/current/bin/cs"


@pytest.fixture
def host(tmp_path, monkeypatch):
    """A fake install root whose process runs from /opt/stackhull, with an empty PATH."""
    prefix = tmp_path / "opt/stackhull/venv-1.0.1"
    prefix.mkdir(parents=True)
    (tmp_path / "usr/local/bin").mkdir(parents=True)
    monkeypatch.setenv("CS_INSTALL_ROOT", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setattr(sys, "argv", ["cs"])
    probe = tmp_path / "probe"
    try:
        probe.symlink_to(TARGET)
    except OSError:
        pytest.skip("symlinks unavailable")
    probe.unlink()
    return tmp_path


def ctx():
    return CheckContext(None, None, None, 8800, CliHost())


def link_path(root):
    return root / "usr/local/bin/stackhull"


def test_warns_when_an_opt_install_has_no_command(host):
    res = cli_link.check_cli_link(ctx())
    assert res.id == "install.cli_link" and res.status == "warn"
    assert "--fix install.cli_link" in res.hint


def test_nothing_to_report_on_a_dev_or_pip_install(host, monkeypatch):
    monkeypatch.setattr(sys, "prefix", str(host / "venv"))
    assert cli_link.check_cli_link(ctx()) is None


def test_ok_when_the_link_exists_even_off_the_process_path(host):
    link_path(host).symlink_to(TARGET)
    assert cli_link.check_cli_link(ctx()).status == "ok"  # PATH lacks usr/local/bin: the standard dirs count


def test_ok_when_a_foreign_command_provides_it(host):
    link_path(host).write_text("#!/bin/sh\n")
    assert cli_link.check_cli_link(ctx()).status == "ok"


def test_the_fix_creates_the_link_and_is_idempotent(host):
    assert "linked" in cli_link.fix_cli_link(euid=0)
    assert os.readlink(link_path(host)) == TARGET
    assert cli_link.fix_cli_link(euid=0) == "already linked"
    assert cli_link.check_cli_link(ctx()).status == "ok"


def test_the_fix_leaves_a_foreign_file_or_link_alone(host):
    link_path(host).write_text("mine")
    with pytest.raises(RuntimeError):
        cli_link.fix_cli_link(euid=0)
    assert link_path(host).read_text() == "mine"
    link_path(host).unlink()
    link_path(host).symlink_to("/somewhere/else")
    with pytest.raises(RuntimeError):
        cli_link.fix_cli_link(euid=0)
    assert os.readlink(link_path(host)) == "/somewhere/else"


def test_the_fix_leaves_a_command_elsewhere_on_the_path_alone(host, monkeypatch):
    other = host / "other"
    other.mkdir()
    exe = other / "stackhull"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(other))
    if not os.access(exe, os.X_OK):
        pytest.skip("no exec bit on this filesystem")
    with pytest.raises(RuntimeError):
        cli_link.fix_cli_link(euid=0)
    assert not link_path(host).is_symlink()


def test_the_fix_refuses_without_root(host):
    with pytest.raises(PermissionError):
        cli_link.fix_cli_link(euid=1000)
    assert not link_path(host).is_symlink()


def test_cs_doctor_fix_wires_through_the_cli(cli, host, capsys):
    cli.build()
    assert cli.run("doctor", "--fix", "install.cli_link", "--yes") == 0
    assert os.readlink(link_path(host)) == TARGET
    capsys.readouterr()
    assert cli.run("doctor", "--fix", "install.cli_link", "--yes") == 0
    assert "nothing to fix" in capsys.readouterr().out
    cli.run("doctor", "--json")
    checks = {c["id"]: c for c in json.loads(capsys.readouterr().out)["checks"]}
    assert checks["install.cli_link"]["status"] == "ok"


def test_cs_doctor_fix_as_non_root_is_refused_cleanly(cli, host, capsys):
    cli.build(host=CliHost(uid=1000))
    assert cli.run("doctor", "--fix", "install.cli_link", "--yes") == 1
    assert "run as root" in capsys.readouterr().err
    assert not link_path(host).is_symlink()
