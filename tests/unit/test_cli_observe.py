"""``hull observe``: the observe targets over the local API; a credential is never an argument or printed."""

from __future__ import annotations

import io
import json
import logging

import pytest
from test_cli_client import Fake, jdoc, run_with

from stackhull.cli.commands import observe as observe_cmd

SETTINGS = "/api/settings/observe"
TARGETS = "/api/observe/targets"
SECRET = "Pve-Token-Value-That-Must-Never-Print-4b8a"
EMPTY = {"targets": [], "scrape_interval_s": 60}
NAS = {"id": "nas", "kind": "node", "address": "192.168.10.20:9100", "enabled": False}


def _j(body):
    return json.loads(body) if isinstance(body, (bytes, bytearray, str)) else body


def _puts(fake):
    return [(p, _j(b)) for m, p, _h, b in fake.calls if m == "PUT"]


def _routes(values=EMPTY, extra=None):
    routes = {("GET", SETTINGS): [jdoc({"values": values})], ("PUT", SETTINGS): [jdoc({"values": values})]}
    routes.update(extra or {})
    return routes


PVE_ARGS = ("observe", "target", "add", "pve1", "--kind", "pve", "--address", "10.0.0.2",
            "--pve-user", "monitor@pve", "--pve-key-name", "prom")  # fmt: skip


def test_add_pve_with_piped_secret_writes_target_then_secret(cli, capsys, monkeypatch, caplog):
    monkeypatch.setattr("sys.stdin", io.StringIO(SECRET + "\n"))
    fake = Fake(_routes(extra={("PUT", f"{TARGETS}/pve1/secret"): [jdoc({"target": "pve1", "present": True})]}))
    with caplog.at_level(logging.DEBUG):
        assert run_with(cli, fake, *PVE_ARGS, "--no-verify-ssl", "--role", "hypervisor", "--secret-stdin") == 0
    puts = _puts(fake)
    assert puts[0][0] == SETTINGS
    [target] = puts[0][1]["targets"]
    assert target["id"] == "pve1" and target["address"] == "10.0.0.2:8006" and target["verify_ssl"] is False
    assert target["pve_key_name"] == "prom" and target["role"] == "hypervisor" and target["enabled"] is True
    assert puts[1] == (f"{TARGETS}/pve1/secret", {"value": SECRET})
    out, err = capsys.readouterr()
    assert "added observe target pve1 (pve) -> 10.0.0.2:8006" in out and "stored the credential" in out
    assert SECRET not in out + err + caplog.text


def test_add_node_without_auth_writes_only_the_target(cli, capsys):
    fake = Fake(_routes())
    assert run_with(cli, fake, "observe", "target", "add", "NAS", "--kind", "node", "--address", "192.168.10.20",
                    "--name", "Storage box", "--no-alerts") == 0  # fmt: skip
    [(path, body)] = _puts(fake)
    assert path == SETTINGS and body["targets"][0]["id"] == "nas" and body["targets"][0]["alerts"] is False
    assert "credential" not in capsys.readouterr().out


def test_add_replaces_a_target_with_the_same_id_and_keeps_its_enabled_state(cli, capsys):
    fake = Fake(_routes({"targets": [NAS], "scrape_interval_s": 60}))
    assert run_with(cli, fake, "observe", "target", "add", "nas", "--kind", "node", "--address", "192.168.10.21",
                    "--scheme", "https", "--no-tls-verify", "--path", "/node/nas/metrics") == 0  # fmt: skip
    [target] = _puts(fake)[0][1]["targets"]
    assert target["address"] == "192.168.10.21:9100" and target["enabled"] is False
    assert target["scheme"] == "https" and target["tls_verify"] is False and target["metrics_path"] == "/node/nas/metrics"
    assert "updated observe target nas" in capsys.readouterr().out


def _row(present):
    return {"id": "pve1", "kind": "pve", "needs_secret": True, "secret_present": present}


@pytest.mark.parametrize("rows", [None, [_row(False)], [{**_row(True), "id": "other"}]])
def test_add_a_target_that_needs_a_secret_without_one_says_how(cli, capsys, rows):
    fake = Fake(_routes(extra=None if rows is None else {("GET", TARGETS): [jdoc(rows)]}))
    assert run_with(cli, fake, *PVE_ARGS) == 0
    assert [p for p, _ in _puts(fake)] == [SETTINGS]
    assert "rerun with --secret-stdin" in capsys.readouterr().out


def test_add_keeps_quiet_about_the_secret_when_the_target_still_has_one(cli, capsys):
    fake = Fake(_routes(extra={("GET", TARGETS): [jdoc([_row(True)])]}))
    assert run_with(cli, fake, *PVE_ARGS) == 0
    assert [p for p, _ in _puts(fake)] == [SETTINGS]
    assert "credential" not in capsys.readouterr().out


@pytest.mark.parametrize("argv", [
    ("--kind", "node", "--address", "http://192.168.10.20/metrics"),
    ("--kind", "node", "--address", "192.168.10.20", "--auth", "basic"),
    ("--kind", "node", "--address", "192.168.10.20", "--pve-user", "monitor@pve"),
    ("--kind", "pve", "--address", "10.0.0.2"),
    ("--kind", "node", "--address", "192.168.10.20", "--interval", "5"),
])  # fmt: skip
def test_add_refuses_an_invalid_target_before_any_write(cli, capsys, argv):
    fake = Fake(_routes())
    assert run_with(cli, fake, "observe", "target", "add", "nas", *argv) == 2
    assert "invalid target" in capsys.readouterr().err and _puts(fake) == []


def test_add_refuses_a_secret_for_a_target_without_auth(cli, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(SECRET + "\n"))
    fake = Fake(_routes())
    assert run_with(cli, fake, "observe", "target", "add", "nas", "--kind", "node", "--address", "192.168.10.20",
                    "--secret-stdin") == 2  # fmt: skip
    assert "takes no credential" in capsys.readouterr().err and _puts(fake) == []


@pytest.mark.parametrize(("piped", "message"), [
    ("\n", "empty credential"),
    (f"two words {SECRET}\n", "invalid credential"),
    ("x" * 513 + "\n", "invalid credential"),
])  # fmt: skip
def test_add_refuses_a_bad_piped_secret_without_echo_or_write(cli, capsys, monkeypatch, piped, message):
    monkeypatch.setattr("sys.stdin", io.StringIO(piped))
    fake = Fake(_routes())
    assert run_with(cli, fake, *PVE_ARGS, "--secret-stdin") == 2
    out, err = capsys.readouterr()
    assert message in err and SECRET not in out + err and "two words" not in err and _puts(fake) == []


def test_add_asks_on_a_terminal_with_echo_off(cli, capsys, monkeypatch):
    class Tty(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setattr("sys.stdin", Tty(""))
    monkeypatch.setattr(observe_cmd.getpass, "getpass", lambda prompt: SECRET)
    fake = Fake(_routes(extra={("PUT", f"{TARGETS}/pve1/secret"): [jdoc({"target": "pve1", "present": True})]}))
    assert run_with(cli, fake, *PVE_ARGS, "--secret-stdin") == 0
    assert _puts(fake)[1] == (f"{TARGETS}/pve1/secret", {"value": SECRET})
    assert SECRET not in capsys.readouterr().out


@pytest.mark.parametrize("argv", [
    ("observe",), ("observe", "target"), ("observe", "target", "add", "nas"),
    ("observe", "target", "add", "nas", "--kind", "snmp", "--address", "192.168.10.20"),
    ("observe", "target", "add", "nas", "--kind", "pve", "--address", "10.0.0.2", "--pve-token", SECRET),
    ("observe", "target", "remove"),
])  # fmt: skip
def test_usage_errors_exit_2_and_never_print_a_secret_argument(cli, capsys, argv):
    fake = Fake({})
    assert run_with(cli, fake, *argv) == 2
    out, err = capsys.readouterr()
    assert SECRET not in out and fake.calls == []


def test_list_shows_kind_address_state_and_secret_presence(cli, capsys):
    rows = [{"id": "pve1", "kind": "pve", "address": "10.0.0.2:8006", "name": None, "enabled": True,
             "needs_secret": True, "secret_present": False},
            {"id": "nas", "kind": "node", "address": "192.168.10.20:9100", "name": None, "enabled": False,
             "needs_secret": False, "secret_present": False},
            {"id": "lab", "kind": "node", "address": "10.0.0.5:9100", "name": "Lab", "enabled": True,
             "needs_secret": True, "secret_present": True}]  # fmt: skip
    assert run_with(cli, Fake({("GET", TARGETS): [jdoc(rows)]}), "observe", "target", "list") == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["pve1  pve  10.0.0.2:8006  enabled  credential missing",
                   "nas  node  192.168.10.20:9100  disabled  no credential",
                   "lab  node  10.0.0.5:9100  enabled  credential stored"]  # fmt: skip
    assert run_with(cli, Fake({("GET", TARGETS): [jdoc(rows)]}), "observe", "target", "list", "--json") == 0
    assert json.loads(capsys.readouterr().out) == rows


def test_add_warns_when_a_credential_would_go_over_plain_http_but_still_saves(cli, capsys):
    fake = Fake(_routes())
    assert run_with(cli, fake, "observe", "target", "add", "lab", "--kind", "node", "--address", "10.0.0.5",
                    "--auth", "bearer") == 0  # fmt: skip
    assert [p for p, _ in _puts(fake)] == [SETTINGS]
    assert "warning: target lab sends its credential over plain HTTP" in capsys.readouterr().err
    assert run_with(cli, Fake(_routes()), "observe", "target", "add", "lab", "--kind", "node", "--address",
                    "10.0.0.5", "--auth", "bearer", "--scheme", "https") == 0  # fmt: skip
    assert "plain HTTP" not in capsys.readouterr().err


def test_list_warns_about_a_credential_over_plain_http(cli, capsys):
    rows = [{"id": "lab", "kind": "node", "address": "10.0.0.5:9100", "name": None, "enabled": True,
             "needs_secret": True, "secret_present": True, "credential_over_http": True}]  # fmt: skip
    assert run_with(cli, Fake({("GET", TARGETS): [jdoc(rows)]}), "observe", "target", "list") == 0
    assert capsys.readouterr().out.splitlines() == [
        "lab  node  10.0.0.5:9100  enabled  credential stored  warning: credential over plain HTTP"]


def test_list_empty_says_how_to_add(cli, capsys):
    assert run_with(cli, Fake({("GET", TARGETS): [jdoc([])]}), "observe", "target", "list") == 0
    assert "hull observe target add" in capsys.readouterr().out


def test_remove_writes_the_list_without_the_target(cli, capsys):
    fake = Fake(_routes({"targets": [NAS, {**NAS, "id": "lab"}], "scrape_interval_s": 60}))
    assert run_with(cli, fake, "observe", "target", "remove", "NAS") == 0
    assert [t["id"] for t in _puts(fake)[0][1]["targets"]] == ["lab"]
    assert "removed observe target nas" in capsys.readouterr().out


def test_remove_an_unknown_target_is_a_usage_error(cli, capsys):
    fake = Fake(_routes({"targets": [NAS], "scrape_interval_s": 60}))
    assert run_with(cli, fake, "observe", "target", "remove", "ghost") == 2
    assert "unknown observe target" in capsys.readouterr().err and _puts(fake) == []


def test_test_reports_the_verdict_and_exit_code(cli, capsys):
    path = f"{TARGETS}/pve1/test"
    ok = Fake({("POST", path): [jdoc({"ok": True, "status": 200, "detail": "Proxmox VE 8.4.1 answered"})]})
    assert run_with(cli, ok, "observe", "target", "test", "pve1") == 0
    assert capsys.readouterr().out.strip() == "pve1: ok: Proxmox VE 8.4.1 answered (HTTP 200)"
    assert ok.timeouts[0][2] == observe_cmd.TEST_TIMEOUT
    bad = Fake({("POST", path): [jdoc({"ok": False, "status": 401,
                                       "detail": "the target refused the credential (HTTP 401)"})]})  # fmt: skip
    assert run_with(cli, bad, "observe", "target", "test", "pve1") == 1
    assert capsys.readouterr().out.strip() == "pve1: failed: the target refused the credential (HTTP 401)"


def test_sync_queues_or_reports_one_already_queued(cli, capsys):
    assert run_with(cli, Fake({("POST", "/api/observe/sync"): [jdoc({"queued": True, "job_id": 9})]}),
                    "observe", "sync") == 0  # fmt: skip
    assert "queued observe sync (job 9)" in capsys.readouterr().out
    assert run_with(cli, Fake({("POST", "/api/observe/sync"): [jdoc({"queued": False, "job_id": None})]}),
                    "observe", "sync") == 0  # fmt: skip
    assert "already queued" in capsys.readouterr().out
