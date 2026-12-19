"""Purging the 1.x observe credentials the 2.0 upgrade kept: names only, only those, after a confirmation."""

from __future__ import annotations

import json

from _auth_helpers import Browser, freeze, setup_admin
from test_cli_client import Fake, jdoc, run_with

from stackhull.cli import commands
from stackhull.observe import upgrade

LEGACY = "/api/observe/legacy"
KEPT = ("federation-token", "federation-site-b", "observe-target-pve-a")
VALUE = "Synthetic-Legacy-Value-9f2c"  # never in any answer, log or output


def _store(rt):
    for name in KEPT:
        rt.secrets.set(name, VALUE + name, kind="token")
    rt.secrets.set("grafana.admin_password", VALUE, kind="password", owner_app="grafana")  # not a 1.x credential
    rt.secrets.set("observe-push-token", VALUE, kind="token")  # a 2.0 credential that looks alike


def _activity(rt):
    return [dict(r) for r in rt.db.connection().execute(
        "SELECT * FROM activity WHERE action = 'observe.legacy.purge'")]  # fmt: skip


def _doctor_names(rt):
    return upgrade.legacy_secrets(rt.secrets)  # the list the observe.legacy doctor check reports


def test_the_list_names_what_the_doctor_reports_and_no_value(papi):
    _store(papi.rt)
    r = papi.client().get(LEGACY)
    assert r.status_code == 200 and r.json() == {"names": sorted(KEPT)} == {"names": _doctor_names(papi.rt)}
    assert VALUE not in r.text


def test_the_purge_deletes_only_the_listed_1x_credentials(papi):
    rt = papi.rt
    _store(rt)
    sent = [*KEPT, "grafana.admin_password", "observe-push-token", "observe-target-never-was"]
    r = papi.client().post(f"{LEGACY}/purge", json={"names": sent})
    assert r.status_code == 200 and r.json() == {"removed": sorted(KEPT), "skipped": 3}
    assert VALUE not in r.text
    assert not any(rt.secrets.exists(name) for name in KEPT)
    assert rt.secrets.exists("grafana.admin_password") and rt.secrets.exists("observe-push-token")
    assert _doctor_names(rt) == []
    rows = _activity(rt)  # one row per deleted credential
    assert sorted(n for row in rows for n in json.loads(row["detail_json"])["removed"]) == sorted(KEPT)
    assert len(rows) == len(KEPT) and VALUE not in json.dumps(rows)


def test_a_name_left_off_the_confirmed_list_stays(papi):
    rt = papi.rt
    _store(rt)
    r = papi.client().post(f"{LEGACY}/purge", json={"names": ["federation-token"]})
    assert r.json() == {"removed": ["federation-token"], "skipped": 0}
    assert _doctor_names(rt) == ["federation-site-b", "observe-target-pve-a"]


def test_a_purge_with_nothing_to_delete_records_nothing(papi):
    r = papi.client().post(f"{LEGACY}/purge", json={"names": ["federation-token"]})
    assert r.json() == {"removed": [], "skipped": 1} and _activity(papi.rt) == []


def test_an_empty_or_oversized_body_is_refused(papi):
    c = papi.client()
    for body in ({"names": []}, {"names": ["x" * 65]}, {"names": ["a"] * 201}, {"names": ["a"], "all": True}, {}):
        assert c.post(f"{LEGACY}/purge", json=body).status_code == 422, body


def test_the_purge_needs_a_fresh_password_confirmation_from_a_session(papi, monkeypatch):
    _store(papi.rt)
    setup_admin(papi)
    clock = freeze(monkeypatch)
    b = Browser(papi)
    b.login()
    clock.advance(seconds=400)
    r = b.request("POST", f"{LEGACY}/purge", json={"names": list(KEPT)})
    assert (r.status_code, r.json()["code"]) == (403, "reauth_required")
    assert _doctor_names(papi.rt) == sorted(KEPT) and _activity(papi.rt) == []
    assert papi.client(token=False).post(f"{LEGACY}/purge", json={"names": list(KEPT)}).status_code == 401
    assert papi.client(token=False).get(LEGACY).status_code == 401


def _purged(names):
    return {("GET", LEGACY): [jdoc({"names": names})],
            ("POST", f"{LEGACY}/purge"): [jdoc({"removed": names, "skipped": 0})]}  # fmt: skip


def _posts(fake):
    return [(p, json.loads(b)) for m, p, _h, b in fake.calls if m == "POST"]


def test_cli_purge_off_a_terminal_needs_yes(cli, capsys, monkeypatch):
    monkeypatch.setattr(commands._common, "interactive", lambda: False)
    fake = Fake(_purged(list(KEPT)))
    assert run_with(cli, fake, "observe", "legacy", "purge") == 2
    out, err = capsys.readouterr()
    assert _posts(fake) == [] and "--yes" in err and all(name in out for name in KEPT)
    assert run_with(cli, fake, "observe", "legacy", "purge", "--yes") == 0
    assert _posts(fake) == [(f"{LEGACY}/purge", {"names": list(KEPT)})]
    assert "deleted 3 1.x observe credential(s)" in capsys.readouterr().out


def test_cli_purge_asks_on_a_terminal(cli, capsys, monkeypatch):
    monkeypatch.setattr(commands._common, "interactive", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    fake = Fake(_purged(list(KEPT)))
    assert run_with(cli, fake, "observe", "legacy", "purge") == commands._common.DECLINED
    assert _posts(fake) == [] and "cancelled" in capsys.readouterr().err
    monkeypatch.setattr("builtins.input", lambda _prompt: "yes")
    assert run_with(cli, fake, "observe", "legacy", "purge") == 0
    assert _posts(fake) == [(f"{LEGACY}/purge", {"names": list(KEPT)})]


def test_cli_with_nothing_stored_sends_no_purge(cli, capsys):
    fake = Fake(_purged([]))
    assert run_with(cli, fake, "observe", "legacy", "purge", "--yes") == 0
    assert _posts(fake) == [] and "nothing to delete" in capsys.readouterr().out
    assert run_with(cli, fake, "observe", "legacy", "list") == 0
    assert "no 1.x observe credential is stored" in capsys.readouterr().out


def test_cli_list_prints_names_one_per_line(cli, capsys):
    fake = Fake(_purged(list(KEPT)))
    assert run_with(cli, fake, "observe", "legacy", "list") == 0
    assert capsys.readouterr().out.splitlines() == list(KEPT)
    assert run_with(cli, fake, "observe", "legacy", "list", "--json") == 0
    assert json.loads(capsys.readouterr().out) == list(KEPT)
