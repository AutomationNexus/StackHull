"""Forgetting a removed app's stored secrets: its names only, refused while anything may read them, after a confirm."""

from __future__ import annotations

import json

from _auth_helpers import Browser, freeze, setup_admin
from test_cli_client import Fake, jdoc, run_with

from stackhull.api.routers import credentials as cred_router
from stackhull.cli import commands
from stackhull.lifecycle import records, switch_state

APP = "uptime-kuma"  # a retired app: no definition in this release
PATH = f"/api/apps/{APP}/credentials/forget"
VALUE = "Synthetic-Forget-Value-4b7e"  # never in any answer, log or output
OWNED = (f"{APP}.admin_password", f"{APP}.api_key")


def _store(rt):
    for name in OWNED:
        rt.secrets.set(name, VALUE + name, kind="password", owner_app=APP)
    rt.secrets.set(f"{APP}.notify_token", VALUE, kind="token")  # named for it, no owner recorded
    rt.secrets.set("grafana.admin_password", VALUE, kind="password", owner_app="grafana")
    rt.secrets.set("uptime-kuma-push.token", VALUE, kind="token", owner_app="uptime-kuma-push")  # a look-alike
    rt.secrets.set("observe-push-token", VALUE, kind="token")


MINE = sorted((*OWNED, f"{APP}.notify_token"))
OTHERS = ("grafana.admin_password", "uptime-kuma-push.token", "observe-push-token")


def _activity(rt):
    return [dict(r) for r in rt.db.connection().execute("SELECT * FROM activity WHERE action = 'secret.forget'")]


def _install(rt, app):
    records.upsert_app(rt.db, app, options={}, exposure="lan", auth_mode="none")
    records.mark_installed(rt.db, app, 1)


def test_the_preview_names_the_apps_secrets_only_and_no_value(papi):
    _store(papi.rt)
    r = papi.client().get(PATH)
    assert r.status_code == 200 and r.json() == {"app": APP, "names": MINE}
    assert VALUE not in r.text


def test_forget_deletes_the_retired_apps_secrets_and_leaves_the_others(papi):
    rt = papi.rt
    _store(rt)
    r = papi.client().post(PATH, json={"names": [*MINE, *OTHERS, f"{APP}.never_was"]})
    assert r.status_code == 200 and r.json() == {"app": APP, "removed": MINE, "skipped": 4}
    assert VALUE not in r.text
    assert not any(rt.secrets.exists(n) for n in MINE)
    assert all(rt.secrets.exists(n) for n in OTHERS)
    rows = _activity(rt)  # one row per deleted secret, targeting the app
    assert len(rows) == len(MINE) and {row["target"] for row in rows} == {APP}
    assert sorted(n for row in rows for n in json.loads(row["detail_json"])["removed"]) == MINE
    assert VALUE not in json.dumps(rows)


def test_a_name_left_off_the_confirmed_list_stays(papi):
    _store(papi.rt)
    r = papi.client().post(PATH, json={"names": [OWNED[0]]})
    assert r.json() == {"app": APP, "removed": [OWNED[0]], "skipped": 0}
    assert cred_router.forgettable(papi.rt, APP) == [n for n in MINE if n != OWNED[0]]


def test_an_installed_app_is_refused_and_keeps_its_secrets(papi):
    rt = papi.rt
    _store(rt)
    _install(rt, APP)
    c = papi.client()
    for r in (c.get(PATH), c.post(PATH, json={"names": MINE})):
        assert r.status_code == 409 and "remove it first" in r.json()["message"], r.text
    assert all(rt.secrets.exists(n) for n in MINE) and _activity(rt) == []


def test_an_unknown_app_has_nothing_to_forget_and_a_bad_id_is_404(papi):
    c = papi.client()
    assert c.get("/api/apps/never-installed/credentials/forget").json() == {"app": "never-installed", "names": []}
    assert c.get("/api/apps/Bad.Id/credentials/forget").status_code == 404


def test_other_users_of_the_secrets_refuse(papi, monkeypatch):
    rt = papi.rt
    assert cred_router._forget_refusal(rt, APP) is None
    assert "shared VPN" in cred_router._forget_refusal(rt, "vpn")
    sw = switch_state.create(rt.db, group="monitor", from_app=APP, to_app="gatus")
    switch_state.set_state(rt.db, sw, "parked")
    assert "switch" in cred_router._forget_refusal(rt, APP)
    switch_state.set_state(rt.db, sw, "finalized")
    assert cred_router._forget_refusal(rt, APP) is None
    rt.runner._insert("app.install", {}, APP, "operator", "running")
    assert "job" in cred_router._forget_refusal(rt, APP)
    monkeypatch.setattr(cred_router.custom, "row_of", lambda _db, app: object() if app == "mine" else None)
    assert "custom app" in cred_router._forget_refusal(rt, "mine")


def test_an_empty_or_oversized_body_is_refused(papi):
    c = papi.client()
    for body in ({"names": []}, {"names": ["x" * 129]}, {"names": ["a"] * 201}, {"names": ["a"], "all": True}, {}):
        assert c.post(PATH, json=body).status_code == 422, body


def test_forget_needs_a_fresh_password_confirmation_from_a_session(papi, monkeypatch):
    _store(papi.rt)
    setup_admin(papi)
    clock = freeze(monkeypatch)
    b = Browser(papi)
    b.login()
    clock.advance(seconds=400)
    r = b.request("POST", PATH, json={"names": MINE})
    assert (r.status_code, r.json()["code"]) == (403, "reauth_required")
    assert cred_router.forgettable(papi.rt, APP) == MINE and _activity(papi.rt) == []
    assert papi.client(token=False).post(PATH, json={"names": MINE}).status_code == 401
    assert papi.client(token=False).get(PATH).status_code == 401


# -- the CLI ---------------------------------------------------------------------------------


def _routes(names):
    return {("GET", PATH): [jdoc({"app": APP, "names": names})],
            ("POST", PATH): [jdoc({"app": APP, "removed": names, "skipped": 0})]}  # fmt: skip


def _posts(fake):
    return [(p, json.loads(b)) for m, p, _h, b in fake.calls if m == "POST"]


def test_cli_forget_off_a_terminal_needs_yes(cli, capsys, monkeypatch):
    monkeypatch.setattr(commands._common, "interactive", lambda: False)
    fake = Fake(_routes(MINE))
    assert run_with(cli, fake, "credentials", "forget", APP) == 2
    out, err = capsys.readouterr()
    assert _posts(fake) == [] and "--yes" in err and all(n in out for n in MINE)
    assert run_with(cli, fake, "credentials", "forget", APP, "--yes") == 0
    assert _posts(fake) == [(PATH, {"names": MINE})]
    out, err = capsys.readouterr()
    assert f"deleted 3 secret(s) of {APP}" in out and VALUE not in out + err


def test_cli_forget_asks_on_a_terminal(cli, capsys, monkeypatch):
    monkeypatch.setattr(commands._common, "interactive", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    fake = Fake(_routes(MINE))
    assert run_with(cli, fake, "credentials", "forget", APP) == commands._common.DECLINED
    assert _posts(fake) == [] and "cancelled" in capsys.readouterr().err
    monkeypatch.setattr("builtins.input", lambda _prompt: "yes")
    assert run_with(cli, fake, "credentials", "forget", APP) == 0
    assert _posts(fake) == [(PATH, {"names": MINE})]


def test_cli_with_nothing_stored_sends_no_delete(cli, capsys):
    fake = Fake(_routes([]))
    assert run_with(cli, fake, "credentials", "forget", APP) == 0
    assert _posts(fake) == [] and "nothing to forget" in capsys.readouterr().out


def test_cli_an_installed_app_exits_non_zero(cli, capsys):
    msg = f"{APP} is installed; remove it first (hull remove {APP})"
    fake = Fake({("GET", PATH): [jdoc({"code": "conflict", "message": msg}, status=409)]})
    assert run_with(cli, fake, "credentials", "forget", APP, "--yes") != 0
    assert _posts(fake) == [] and "remove it first" in capsys.readouterr().err
