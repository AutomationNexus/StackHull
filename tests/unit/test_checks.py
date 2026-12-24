import pytest

from stackhull.core import checks
from stackhull.core.checks import (
    CheckContext,
    CheckResult,
    SystemHostProbe,
    register_check,
    run_checks,
)


@pytest.fixture(autouse=True)
def registry(monkeypatch):
    monkeypatch.setattr(checks, "_REGISTRY", {})


@pytest.fixture
def ctx():
    return CheckContext(settings=None, docker=None, paths=None, listen_port=8080,
                        host=SystemHostProbe())  # fmt: skip


def ok(id):
    return lambda c: CheckResult(id, "ok", "fine")


def test_ordered_by_order_then_id(ctx):
    register_check("b.second", ok("b.second"), order=20, phases=["doctor"])
    register_check("z.first", ok("z.first"), order=10, phases=["doctor"])
    register_check("a.second", ok("a.second"), order=20, phases=["doctor"])
    assert [r.id for r in run_checks(ctx, phase="doctor")] == ["z.first", "a.second", "b.second"]


def test_crash_becomes_fail_without_exception_text(ctx):
    def boom(c):
        raise RuntimeError("secret-token-value")

    register_check("x.boom", boom, order=1, phases=["setup"])
    register_check("x.fine", ok("x.fine"), order=2, phases=["setup"])
    boom_r, fine_r = run_checks(ctx, phase="setup")
    assert (boom_r.status, boom_r.summary) == ("fail", "check crashed: RuntimeError")
    assert "secret" not in repr(boom_r)
    assert fine_r.status == "ok"


def test_docker_error_summary_carries_status_not_text(ctx, caplog):
    from stackhull.docker.controller import DockerError

    def boom(c):
        raise DockerError(404, "hunter2-secret-looking")

    register_check("x.dock", boom, order=1, phases=["setup"])
    with caplog.at_level("DEBUG"):
        (res,) = run_checks(ctx, phase="setup")
    assert (res.status, res.summary) == ("fail", "check crashed: DockerError 404")
    assert "hunter2" not in repr(res) and "hunter2" not in caplog.text
    assert "DockerError 404" in caplog.text


def test_duplicate_id_raises():
    register_check("x.one", ok("x.one"), order=1, phases=["setup"])
    with pytest.raises(ValueError, match="duplicate"):
        register_check("x.one", ok("x.one"), order=2, phases=["setup"])


@pytest.mark.parametrize("bad", ["NoDots", "Upper.case", "x..y", ".x"])
def test_bad_ids_and_phases_rejected(bad):
    with pytest.raises(ValueError):
        register_check(bad, ok(bad), order=1, phases=["setup"])
    with pytest.raises(ValueError):
        register_check("x.y", ok("x.y"), order=1, phases=["nope"])
    with pytest.raises(ValueError):
        register_check("x.y", ok("x.y"), order=1, phases=[])


def test_phase_and_id_filtering(ctx):
    register_check("s.only", ok("s.only"), order=1, phases=["setup"])
    register_check("d.only", ok("d.only"), order=1, phases=["doctor"])
    register_check("both.x", ok("both.x"), order=2, phases=["setup", "doctor"])
    assert [r.id for r in run_checks(ctx, phase="setup")] == ["s.only", "both.x"]
    assert [r.id for r in run_checks(ctx, phase="doctor", ids=["both.x"])] == ["both.x"]
    assert run_checks(ctx, phase="install") == []


def test_summary_and_hint_are_redacted():
    r = CheckResult("x.y", "warn", "see https://user:hunter2pw@example.com/", "token=abcdef123456")
    assert "hunter2pw" not in r.summary
    assert "abcdef123456" not in r.hint


def test_a_problem_carries_the_page_that_fixes_it_and_ok_carries_none():
    doc = checks.checks_document([
        CheckResult("storage.free_space", "warn", "low"),
        CheckResult("edge.external_routes", "fail", "unservable"),
        CheckResult("vpn.applied", "ok", "all tunneled"),
        CheckResult("os.kernel", "warn", "old"),  # no page speaks to this: no link
    ])
    by_id = {c["id"]: c["link"] for c in doc["checks"]}
    assert by_id == {"storage.free_space": "/settings/storage", "edge.external_routes":
                     "/settings/external-routes", "vpn.applied": None, "os.kernel": None}


def test_an_info_note_never_carries_a_fix_link():
    doc = checks.checks_document([CheckResult("storage.fs_type", "info", "cifs: SMB share")])
    assert doc["checks"][0]["status"] == "info" and doc["checks"][0]["link"] is None
    assert doc["summary"] == {"ok": 0, "info": 1, "warn": 0, "fail": 0}


def test_the_first_matching_fix_prefix_wins():
    assert checks.fix_link("edge.external_routes") == "/settings/external-routes"
    assert checks.fix_link("edge.app_login_off") == "/settings/auth"
    assert checks.fix_link("edge.raw_tcp") == "/settings/domain"
    assert checks.fix_link("edge.panel_proxy_refused") == "/settings/domain"
    assert checks.fix_link("edge.remote_access") == "/settings/remote-access"
    assert checks.fix_link("certs.renewal") == "/settings/certificates"
    assert checks.fix_link("backups.recovery_key_unsaved") == "/settings/backups"
    assert checks.fix_link("something.new") is None
