"""``hull federation``: role, site identity, tokens (never echoed) and the hub's site list."""

from __future__ import annotations

import io
import json

from test_cli_client import Fake, jdoc, run_with

FED = "/api/settings/federation"
SITE = "/api/settings/site"
TOKEN = "/api/federation/token"
FLEET = "/api/federation/fleet"
LOGS_RUN = "/api/federation/logs/run"

HUB = {"role": "hub", "sites": [{"id": "prod", "name": "NexusServer", "target": "https://stackhull.example.com",
                                 "enabled": True}], "scrape_interval_s": 60}  # fmt: skip
OFF = {"role": "off", "sites": [], "scrape_interval_s": 60}
SPOKE = {"role": "spoke", "sites": [], "scrape_interval_s": 60}
SITE_HUB = {"id": "hub", "name": "Observers"}
NO_TOKEN = {"present": False, "rotated_hint": None}
ROW_OK = {"site": "prod", "name": "NexusServer", "target": "https://stackhull.example.com", "status": "ok",
          "token_present": True, "version": "1.5.0", "apps_total": 26, "apps_unhealthy": 0,
          "updates_available": 0, "checked_at": "2026-01-01T00:00:00Z", "error": None, "stale": False}  # fmt: skip


def _j(body):
    """The JSON body a LocalClient sent (the Fake records the encoded bytes)."""
    return json.loads(body) if isinstance(body, (bytes, bytearray, str)) else body


def _puts(fake):
    return [(p, _j(b)) for m, p, _h, b in fake.calls if m == "PUT"]


def _hub_routes(fed=HUB, fleet=(ROW_OK,)):
    return {("GET", FED): [jdoc({"values": fed})], ("GET", SITE): [jdoc({"values": SITE_HUB})],
            ("GET", TOKEN): [jdoc(NO_TOKEN)], ("GET", FLEET): [jdoc(list(fleet))]}  # fmt: skip


def test_status_shows_role_site_token_sites_and_next(cli, capsys):
    assert run_with(cli, Fake(_hub_routes()), "federation", "status") == 0
    out = capsys.readouterr().out
    assert "role: hub" in out and "site: hub (Observers)" in out and "token is unset" in out
    assert "sites: 1" in out and "prod  NexusServer  https://stackhull.example.com  ok" in out
    assert "next: `hull federation site list` shows the fleet" in out


def test_status_json_is_the_api_facts(cli, capsys):
    assert run_with(cli, Fake(_hub_routes()), "federation", "status", "--json") == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["role"] == "hub" and doc["site"]["name"] == "Observers"
    assert doc["fleet"][0]["status"] == "ok" and doc["token"]["present"] is False


def test_status_mint_hint_on_a_spoke_without_a_token(cli, capsys):
    routes = {("GET", FED): [jdoc({"values": SPOKE})], ("GET", SITE): [jdoc({"values": {"id": "node-b", "name": "HomeServer"}})],
              ("GET", TOKEN): [jdoc(NO_TOKEN)]}  # fmt: skip
    assert run_with(cli, Fake(routes), "federation", "status") == 0
    out = capsys.readouterr().out
    assert "role: spoke" in out and "site: node-b (HomeServer)" in out
    assert "hull federation token mint" in out


def test_status_survives_an_unreadable_fleet(cli, capsys):
    routes = _hub_routes()
    routes[("GET", FLEET)] = [(500, [json.dumps({"code": "internal", "message": "boom"}).encode()])]
    assert run_with(cli, Fake(routes), "federation", "status") == 0
    out = capsys.readouterr().out
    assert "prod  NexusServer  https://stackhull.example.com" in out and "  ok" not in out

def test_status_survives_a_fleet_timeout(cli, capsys):
    routes = _hub_routes()
    routes[("GET", FLEET)] = [(TimeoutError(), [])]
    assert run_with(cli, Fake(routes), "federation", "status") == 0
    out = capsys.readouterr().out
    assert "prod  NexusServer  https://stackhull.example.com" in out



def test_role_sets_hub_and_prints_the_next_command(cli, capsys):
    fed = Fake({("GET", FED): [jdoc({"values": OFF})],
                ("PUT", FED): [jdoc({"values": {**OFF, "role": "hub"}})]})  # fmt: skip
    assert run_with(cli, fed, "federation", "role", "hub") == 0
    assert _j(fed.calls[-1][3]) == {"role": "hub"}
    out = capsys.readouterr().out
    assert "federation role set to hub" in out and "site add" in out


def test_role_same_role_is_a_no_op(cli, capsys):
    fed = Fake({("GET", FED): [jdoc({"values": SPOKE})]})
    assert run_with(cli, fed, "federation", "role", "spoke") == 0
    assert "already spoke" in capsys.readouterr().out and fed.paths("PUT") == []


def test_role_refuses_to_drop_a_hub_with_sites(cli, capsys):
    fed = Fake({("GET", FED): [jdoc({"values": HUB})]})
    assert run_with(cli, fed, "federation", "role", "spoke") == 2
    assert "still lists site(s) prod" in capsys.readouterr().err and fed.paths("PUT") == []


def test_token_mint_prints_the_token_once(cli, capsys):
    secret = "minted-token-value-0001"
    fed = Fake({("GET", FED): [jdoc({"values": SPOKE})], ("POST", TOKEN): [jdoc({"token": secret})]})
    assert run_with(cli, fed, "federation", "token", "mint") == 0
    out = capsys.readouterr().out
    assert out.count(secret) == 1 and "shown once" in out and "site token" in out


def test_token_mint_json_prints_the_raw_token(cli, capsys):
    secret = "minted-token-value-0002"
    fed = Fake({("GET", FED): [jdoc({"values": SPOKE})], ("POST", TOKEN): [jdoc({"token": secret})]})
    assert run_with(cli, fed, "federation", "token", "mint", "--json") == 0
    assert json.loads(capsys.readouterr().out) == {"token": secret}


def test_token_mint_needs_a_role(cli, capsys):
    fed = Fake({("GET", FED): [jdoc({"values": OFF})]})
    assert run_with(cli, fed, "federation", "token", "mint") == 2
    assert "federation is off" in capsys.readouterr().err and fed.paths("POST") == []


def test_site_list_text_and_json(cli, capsys):
    routes = {("GET", FED): [jdoc({"values": HUB})], ("GET", FLEET): [(200, [json.dumps([ROW_OK]).encode()])]}
    assert run_with(cli, Fake(routes), "federation", "site", "list") == 0
    out = capsys.readouterr().out
    assert "prod  NexusServer  https://stackhull.example.com  enabled  ok" in out
    assert run_with(cli, Fake(routes), "federation", "site", "list", "--json") == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc[0]["id"] == "prod" and doc[0]["status"] == "ok" and doc[0]["token_present"] is True


def test_site_list_on_a_spoke_says_it_is_not_a_hub(cli, capsys):
    fed = Fake({("GET", FED): [jdoc({"values": SPOKE})]})
    assert run_with(cli, fed, "federation", "site", "list", "--json") == 0
    assert json.loads(capsys.readouterr().out) == []
    assert run_with(cli, fed, "federation", "site", "list") == 0
    assert "not a hub (role: spoke)" in capsys.readouterr().out


def test_site_add_with_piped_token_writes_site_then_token(cli, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("site-token-value-0003\n"))
    lab = {"id": "lab", "name": "Lab", "target": "http://10.10.10.50:8800", "enabled": True}
    routes = {
        ("GET", FED): [jdoc({"values": OFF_HUB})],
        ("PUT", FED): [jdoc({"values": {**OFF_HUB, "sites": [lab]}})],
        ("PUT", "/api/federation/sites/lab/token"): [jdoc({"site": "lab", "present": True})],
    }
    fed = Fake(routes)
    assert run_with(cli, fed, "federation", "site", "add", "Lab", "Lab", "http://10.10.10.50:8800/", "--token-stdin") == 0
    puts = _puts(fed)
    assert puts[0] == (FED, {"sites": [lab]})
    assert puts[1] == ("/api/federation/sites/lab/token", {"token": "site-token-value-0003"})
    out = capsys.readouterr().out
    assert "added site lab (Lab)" in out and "stored the token for site lab" in out and "site-token-value-0003" not in out


def test_site_add_without_a_token_only_writes_the_site(cli, capsys):
    fed = Fake({("GET", FED): [jdoc({"values": OFF_HUB})], ("PUT", FED): [jdoc({"values": HUB})]})
    assert run_with(cli, fed, "federation", "site", "add", "prod", "NexusServer", "https://stackhull.example.com") == 0
    assert fed.paths("PUT") == [FED] and "stored the token" not in capsys.readouterr().out


def test_site_add_refuses_a_bad_target_duplicate_and_non_hub(cli, capsys):
    fed = Fake({("GET", FED): [jdoc({"values": OFF_HUB})]})
    assert run_with(cli, fed, "federation", "site", "add", "lab", "Lab", "http://10.10.10.50:8800/path") == 2
    assert "invalid site" in capsys.readouterr().err and fed.paths("PUT") == []
    fed = Fake({("GET", FED): [jdoc({"values": HUB})]})
    assert run_with(cli, fed, "federation", "site", "add", "prod", "Again", "https://stackhull.example.com") == 2
    assert "already listed" in capsys.readouterr().err and fed.paths("PUT") == []
    fed = Fake({("GET", FED): [jdoc({"values": SPOKE})]})
    assert run_with(cli, fed, "federation", "site", "add", "lab", "Lab", "http://10.10.10.50:8800") == 2
    assert "not a hub (role: spoke)" in capsys.readouterr().err


def test_site_add_empty_stdin_token_changes_nothing(cli, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("\n"))
    fed = Fake({("GET", FED): [jdoc({"values": OFF_HUB})]})
    assert run_with(cli, fed, "federation", "site", "add", "lab", "Lab", "http://10.10.10.50:8800",
                    "--token-stdin") == 2  # fmt: skip
    assert "empty token" in capsys.readouterr().err and fed.paths("PUT") == []

def test_site_add_refuses_a_token_the_hub_would_reject(cli, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("bad token with spaces\n"))
    fed = Fake({("GET", FED): [jdoc({"values": OFF_HUB})]})
    assert run_with(cli, fed, "federation", "site", "add", "lab", "Lab", "http://10.10.10.50:8800",
                    "--token-stdin") == 2  # fmt: skip
    err = capsys.readouterr().err
    assert "invalid token" in err and "spaces" not in err.replace("without spaces", "") and fed.paths("PUT") == []


def test_site_token_refuses_an_overlong_stdin_token(cli, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("x" * 513 + "\n"))
    fed = Fake({("GET", FED): [jdoc({"values": HUB})]})
    assert run_with(cli, fed, "federation", "site", "token", "prod", "--stdin") == 2
    assert "invalid token" in capsys.readouterr().err and fed.paths("PUT") == []



def test_site_set_target_change_says_the_token_was_removed(cli, capsys):
    fed = Fake({("GET", FED): [jdoc({"values": HUB})],
                ("PUT", FED): [jdoc({"values": HUB})]})  # fmt: skip
    assert run_with(cli, fed, "federation", "site", "set", "prod", "--target", "https://new.example.com") == 0
    body = _puts(fed)[0][1]
    assert body["sites"][0]["target"] == "https://new.example.com"
    out = capsys.readouterr().out
    assert "stored token for prod was removed" in out and "hull federation site token prod --stdin" in out


def test_site_set_name_only_keeps_the_token_and_reports_no_change(cli, capsys):
    fed = Fake({("GET", FED): [jdoc({"values": HUB})], ("PUT", FED): [jdoc({"values": HUB})]})
    assert run_with(cli, fed, "federation", "site", "set", "prod", "--name", "Nexus") == 0
    assert "stored token" not in capsys.readouterr().out
    fed = Fake({("GET", FED): [jdoc({"values": HUB})]})
    assert run_with(cli, fed, "federation", "site", "set", "prod", "--name", "NexusServer") == 0
    assert "unchanged" in capsys.readouterr().out and fed.paths("PUT") == []


def test_site_set_usage_errors(cli, capsys):
    fed = Fake({("GET", FED): [jdoc({"values": HUB})]})
    assert run_with(cli, fed, "federation", "site", "set", "prod") == 2
    assert "nothing to change" in capsys.readouterr().err
    assert run_with(cli, fed, "federation", "site", "set", "nope", "--enable") == 2
    assert "unknown site" in capsys.readouterr().err and fed.paths("PUT") == []


def test_site_token_reads_stdin_and_never_echoes_it(cli, capsys, monkeypatch):
    secret = "site-token-value-0004"
    monkeypatch.setattr("sys.stdin", io.StringIO(secret + "\r\n"))
    fed = Fake({("GET", FED): [jdoc({"values": HUB})],
                ("PUT", "/api/federation/sites/prod/token"): [jdoc({"site": "prod", "present": True})]})  # fmt: skip
    assert run_with(cli, fed, "federation", "site", "token", "prod", "--stdin") == 0
    assert _j(fed.calls[-1][3]) == {"token": secret}
    out = capsys.readouterr().out
    assert "stored the token for site prod" in out and secret not in out


def test_site_token_usage_errors(cli, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    fed = Fake({("GET", FED): [jdoc({"values": HUB})]})
    assert run_with(cli, fed, "federation", "site", "token", "nope", "--stdin") == 2
    assert "unknown site" in capsys.readouterr().err
    assert run_with(cli, fed, "federation", "site", "token", "prod", "--stdin") == 2
    assert "empty token" in capsys.readouterr().err and fed.paths("PUT") == []


def test_site_token_asks_on_a_terminal_with_echo_off(cli, capsys, monkeypatch):
    secret = "site-token-value-0005"
    from stackhull.cli.commands import _common

    monkeypatch.setattr(_common, "interactive", lambda: True)
    monkeypatch.setattr("getpass.getpass", lambda prompt="": secret)
    fed = Fake({("GET", FED): [jdoc({"values": HUB})],
                ("PUT", "/api/federation/sites/prod/token"): [jdoc({"site": "prod", "present": True})]})  # fmt: skip
    assert run_with(cli, fed, "federation", "site", "token", "prod") == 0
    assert _j(fed.calls[-1][3]) == {"token": secret}


def test_site_rm_removes_the_site_and_reports_unknown(cli, capsys):
    fed = Fake({("GET", FED): [jdoc({"values": HUB})], ("PUT", FED): [jdoc({"values": OFF_HUB})]})
    assert run_with(cli, fed, "federation", "site", "rm", "prod") == 0
    assert _puts(fed)[0][1] == {"sites": []}
    assert "removed site prod" in capsys.readouterr().out
    fed = Fake({("GET", FED): [jdoc({"values": HUB})]})
    assert run_with(cli, fed, "federation", "site", "rm", "nope") == 2
    assert "unknown site" in capsys.readouterr().err and fed.paths("PUT") == []


def test_logs_run_queued_and_already_running(cli, capsys):
    fed = Fake({("POST", LOGS_RUN): [jdoc({"queued": True, "job_id": 42}), jdoc({"queued": False})]})
    assert run_with(cli, fed, "federation", "logs", "run") == 0
    assert "queued site log pull (job 42)" in capsys.readouterr().out
    assert run_with(cli, fed, "federation", "logs", "run") == 0
    assert "already queued or running" in capsys.readouterr().out


OFF_HUB = {"role": "hub", "sites": [], "scrape_interval_s": 60}
