"""``hull observe``: agents and their tokens over the local API; a minted token is stdout's only line."""

from __future__ import annotations

import json

from test_cli_client import Fake, jdoc, run_with

from stackhull.core import observe_checks

AGENTS = "/api/observe/agents"
TOKEN = "hullpush_Synthetic-Token-That-Prints-Once-9f2c"
ROW = {"agent": {"id": "pve-a", "name": "pve-a", "kind": "node", "site": "home", "ingest_url": None,
                 "expected": True, "scrape": [], "probes": []},
       "live_count": 1, "first_push_at": None, "last_push_at": None, "last_error": None}  # fmt: skip


def _bodies(fake, method):
    return [(p, json.loads(b) if b else None) for m, p, _h, b in fake.calls if m == method]


def test_token_mint_prints_exactly_the_token_on_stdout(cli, capsys):
    fake = Fake({("POST", f"{AGENTS}/pve-a/tokens"): [jdoc({"id": 3, "agent_id": "pve-a",
                                                           "created_at": "2026-01-01T00:00:00Z", "value": TOKEN})]})  # fmt: skip
    assert run_with(cli, fake, "observe", "agent", "token", "mint", "pve-a") == 0
    out, err = capsys.readouterr()
    assert out == TOKEN + "\n"
    assert TOKEN not in err and "shown once" in err


def test_add_sends_the_agent_and_says_what_next(cli, capsys):
    fake = Fake({("POST", AGENTS): [jdoc(ROW, 201)]})
    assert run_with(cli, fake, "observe", "agent", "add", "pve-a", "--site", "home") == 0
    assert _bodies(fake, "POST") == [(AGENTS, {"id": "pve-a", "name": "pve-a", "kind": "node", "site": "home",
                                               "expected": True})]  # fmt: skip
    assert "token mint pve-a" in capsys.readouterr().out


def test_add_refuses_an_invalid_id_before_any_call(cli, capsys):
    fake = Fake({})
    assert run_with(cli, fake, "observe", "agent", "add", "Bad Id") == 2
    assert fake.calls == [] and "invalid agent" in capsys.readouterr().err


def test_list_and_show_name_an_agent_waiting_for_its_first_push(cli, capsys):
    row = {**ROW, "agent": {**ROW["agent"], "expected": False, "auto_expect": True}, "status": "pending"}
    fake = Fake({("GET", AGENTS): [jdoc([row])], ("GET", f"{AGENTS}/pve-a"): [jdoc(row)]})
    assert run_with(cli, fake, "observe", "agent", "list") == 0
    assert "(not expected until its first push)" in capsys.readouterr().out
    assert run_with(cli, fake, "observe", "agent", "show", "pve-a") == 0
    out = capsys.readouterr().out
    assert "expected: no, until its first push" in out and "status: waiting for its first push" in out
    quiet = {**row, "agent": {**row["agent"], "auto_expect": False}, "status": "disabled"}
    fake = Fake({("GET", AGENTS): [jdoc([quiet])], ("GET", f"{AGENTS}/pve-a"): [jdoc(quiet)]})
    assert run_with(cli, fake, "observe", "agent", "list") == 0
    assert "(not expected)" in capsys.readouterr().out
    assert run_with(cli, fake, "observe", "agent", "show", "pve-a") == 0
    assert "expected: no\n" in capsys.readouterr().out


def test_list_show_rm_and_tokens(cli, capsys):
    tok = [{"id": 3, "created_at": "2026-01-01T00:00:00Z", "revoked_at": None, "live": True}]
    fake = Fake({("GET", AGENTS): [jdoc([ROW])], ("GET", f"{AGENTS}/pve-a"): [jdoc(ROW)],
                 ("GET", f"{AGENTS}/pve-a/tokens"): [jdoc(tok)],
                 ("DELETE", f"{AGENTS}/pve-a/tokens/3"): [jdoc({"id": 3, "revoked": True})],
                 ("DELETE", f"{AGENTS}/pve-a"): [jdoc({"id": "pve-a", "removed": True, "revoked_count": 1})]})  # fmt: skip
    assert run_with(cli, fake, "observe", "agent", "list") == 0
    assert "pve-a  node  site home  1 live token(s)  never pushed" in capsys.readouterr().out
    assert run_with(cli, fake, "observe", "agent", "show", "pve-a") == 0
    assert "1 live token(s), never pushed" in capsys.readouterr().out
    assert run_with(cli, fake, "observe", "agent", "token", "list", "pve-a") == 0
    assert "3  created 2026-01-01T00:00:00Z  live" in capsys.readouterr().out
    assert run_with(cli, fake, "observe", "agent", "token", "revoke", "pve-a", "3") == 0
    assert "revoked token 3 of agent pve-a" in capsys.readouterr().out
    assert run_with(cli, fake, "observe", "agent", "rm", "pve-a") == 0
    assert "revoked 1 token(s)" in capsys.readouterr().out


def test_list_empty_says_how_to_add(cli, capsys):
    assert run_with(cli, Fake({("GET", AGENTS): [jdoc([])]}), "observe", "agent", "list") == 0
    assert "hull observe agent add" in capsys.readouterr().out


def test_sync_queues_or_reports_one_already_queued(cli, capsys):
    assert run_with(cli, Fake({("POST", "/api/observe/sync"): [jdoc({"queued": True, "job_id": 9})]}),
                    "observe", "sync") == 0  # fmt: skip
    assert "queued observe sync (job 9)" in capsys.readouterr().out
    assert run_with(cli, Fake({("POST", "/api/observe/sync"): [jdoc({"queued": False, "job_id": None})]}),
                    "observe", "sync") == 0  # fmt: skip
    assert "already queued" in capsys.readouterr().out


def test_federation_status_shows_role_hub_url_and_push_state(cli, capsys, monkeypatch):
    monkeypatch.setattr(observe_checks, "RECEIVER_READY", False)  # an older hub's answer has no receiver_ready
    push = {"role": "spoke", "hub_url": "https://hub.example.com", "push_logs": True, "token_present": False}
    fake = Fake({("GET", "/api/settings/site"): [jdoc({"values": {"id": "node-b", "name": None}})],
                 ("GET", "/api/observe/push"): [jdoc(push)]})  # fmt: skip
    assert run_with(cli, fake, "federation", "status") == 0
    out = capsys.readouterr().out
    assert "role: spoke" in out and "hub url: https://hub.example.com" in out and "push token is unset" in out
    assert "next: nothing to do" in out  # no receiver yet: no token advice
    fake = Fake({("GET", "/api/settings/site"): [jdoc({"values": {"id": "node-b", "name": None}})],
                 ("GET", "/api/observe/push"): [jdoc({**push, "receiver_ready": True})]})  # fmt: skip
    assert run_with(cli, fake, "federation", "status") == 0
    assert "next: store the push token" in capsys.readouterr().out


def test_federation_role_spoke_with_hub_url(cli, capsys, monkeypatch):
    monkeypatch.setattr(observe_checks, "RECEIVER_READY", False)
    fake = Fake({("GET", "/api/settings/federation"): [jdoc({"values": {"role": "off", "hub_url": None}})],
                 ("PUT", "/api/settings/federation"): [jdoc({"values": {"role": "spoke",
                                                                        "hub_url": "https://hub.example.com"}})]})  # fmt: skip
    assert run_with(cli, fake, "federation", "role", "spoke", "--hub-url", "https://hub.example.com") == 0
    assert _bodies(fake, "PUT") == [("/api/settings/federation", {"role": "spoke", "hub_url": "https://hub.example.com"})]
    assert "mint" not in capsys.readouterr().out  # no receiver yet: nothing to mint
    assert run_with(cli, Fake({}), "federation", "role", "hub", "--hub-url", "https://hub.example.com") == 2
    monkeypatch.setattr(observe_checks, "RECEIVER_READY", True)  # this build: the next step is the token
    fake = Fake({("GET", "/api/settings/federation"): [jdoc({"values": {"role": "off", "hub_url": None}})],
                 ("PUT", "/api/settings/federation"): [jdoc({"values": {"role": "spoke",
                                                                        "hub_url": "https://hub.example.com"}})]})  # fmt: skip
    assert run_with(cli, fake, "federation", "role", "spoke", "--hub-url", "https://hub.example.com") == 0
    assert "then mint its push token" in capsys.readouterr().out


class _BrokenStdout:
    def write(self, _text):
        raise OSError("broken pipe")

    def flush(self):
        raise OSError("broken pipe")


def test_token_mint_names_the_revoke_command_when_the_revoke_fails_too(cli, capsys, monkeypatch):
    import sys

    fake = Fake({("POST", f"{AGENTS}/pve-a/tokens"): [jdoc({"id": 7, "agent_id": "pve-a",
                                                           "created_at": "2026-01-01T00:00:00Z", "value": TOKEN})],
                 ("DELETE", f"{AGENTS}/pve-a/tokens/7"): [(ConnectionRefusedError("daemon gone"), [])]})  # fmt: skip
    monkeypatch.setattr(sys, "stdout", _BrokenStdout())
    assert run_with(cli, fake, "observe", "agent", "token", "mint", "pve-a") == 1
    err = capsys.readouterr().err
    assert "still live" in err and "`hull observe agent token revoke pve-a 7`" in err and TOKEN not in err


PUSH_TOKEN = "/api/observe/push/token"


def _piped(monkeypatch, text):
    import io

    from stackhull.cli import commands

    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    monkeypatch.setattr(commands._common, "interactive", lambda: False)


def test_push_token_set_reads_one_stdin_line_and_never_prints_it(cli, capsys, monkeypatch):
    _piped(monkeypatch, f"{TOKEN}\r\nnext line\n")
    fake = Fake({("PUT", PUSH_TOKEN): [jdoc({"token_present": True, "removed": False, "job_id": 7})]})
    assert run_with(cli, fake, "federation", "push-token", "set") == 0
    assert _bodies(fake, "PUT") == [(PUSH_TOKEN, {"token": TOKEN})]
    out, err = capsys.readouterr()
    assert "push token stored; queued a links sync (job 7)" in out
    assert TOKEN not in out + err


def test_push_token_set_asks_twice_with_echo_off_on_a_terminal(cli, capsys, monkeypatch):
    import getpass

    from stackhull.cli import commands

    answers = iter([TOKEN, TOKEN + "x"])
    monkeypatch.setattr(commands._common, "interactive", lambda: True)
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": next(answers))
    fake = Fake({})
    assert run_with(cli, fake, "federation", "push-token", "set") == 2  # the two answers differ
    assert fake.calls == [] and "do not match" in capsys.readouterr().err


def test_push_token_set_refuses_an_argument_and_an_empty_line(cli, capsys, monkeypatch):
    _piped(monkeypatch, f"{TOKEN}\n")
    fake = Fake({})
    assert run_with(cli, fake, "federation", "push-token", "set", TOKEN) == 2
    out, err = capsys.readouterr()
    assert fake.calls == [] and "never taken from an argument" in err and TOKEN not in out + err
    for blank in ("\n", "  \t \n"):
        _piped(monkeypatch, blank)
        assert run_with(cli, fake, "federation", "push-token", "set") == 2
        assert fake.calls == [] and "empty" in capsys.readouterr().err


def test_push_token_set_drops_blanks_around_a_pasted_value(cli, capsys, monkeypatch):
    import getpass

    from stackhull.cli import commands

    monkeypatch.setattr(commands._common, "interactive", lambda: True)
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": f"  {TOKEN}\t ")
    fake = Fake({("PUT", PUSH_TOKEN): [jdoc({"token_present": True, "removed": False, "job_id": None})] * 2})
    assert run_with(cli, fake, "federation", "push-token", "set") == 0
    _piped(monkeypatch, f" {TOKEN} \n")
    assert run_with(cli, fake, "federation", "push-token", "set") == 0
    assert _bodies(fake, "PUT") == [(PUSH_TOKEN, {"token": TOKEN})] * 2
    out, err = capsys.readouterr()
    assert "push token stored" in out and TOKEN not in out + err


def test_push_token_clear_needs_yes_off_a_terminal(cli, capsys, monkeypatch):
    _piped(monkeypatch, "")
    fake = Fake({("DELETE", PUSH_TOKEN): [jdoc({"token_present": False, "removed": True, "job_id": 8}),
                                          jdoc({"token_present": False, "removed": False, "job_id": None})]})  # fmt: skip
    assert run_with(cli, fake, "federation", "push-token", "clear") == 2
    assert fake.calls == [] and "--yes" in capsys.readouterr().err
    assert run_with(cli, fake, "federation", "push-token", "clear", "--yes") == 0
    assert "push token removed; queued a links sync (job 8)" in capsys.readouterr().out
    assert run_with(cli, fake, "federation", "push-token", "clear", "--yes") == 0
    assert "no push token was stored" in capsys.readouterr().out
