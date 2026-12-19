"""Forgetting a removed app's stored secrets: its names only, refused while anything may read them, after a confirm."""

from __future__ import annotations

import json

import pytest
from _auth_helpers import Browser, freeze, setup_admin
from test_cli_client import Fake, jdoc, run_with

from stackhull.api.routers import credentials as cred_router
from stackhull.cli import commands
from stackhull.core.locks import acquire
from stackhull.core.secrets import SYSTEM_NAMESPACES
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


CORE = ("auth.totp_secret", "auth.totp_pending", "manager.csrf_key", "cloudflare.dns_token",
        "cloudflare.dns_token.mail", "certs.pfx_passphrase", "registry.ghcr.io", "backups.key", "notify.ops.token")


@pytest.mark.parametrize("ns", ["auth", "cloudflare", "registry", "manager", "certs", "backups", "notify"])
def test_stackhulls_own_secrets_are_never_forgotten(papi, ns):
    rt = papi.rt
    for name in CORE:
        rt.secrets.set(name, VALUE, kind="token")
    c, path = papi.client(), f"/api/apps/{ns}/credentials/forget"
    for r in (c.get(path), c.post(path, json={"names": list(CORE)})):
        assert r.status_code == 409 and "StackHull's own secrets" in r.json()["message"], r.text
    assert cred_router.forgettable(rt, ns) == []
    assert all(rt.secrets.exists(n) for n in CORE) and _activity(rt) == []


def test_no_app_id_is_a_system_namespace(papi):
    assert not SYSTEM_NAMESPACES & {m.id for m in papi.rt.registry.all()}


def test_an_id_that_is_no_app_finds_nothing(papi):
    rt = papi.rt
    rt.secrets.set("orphan.token", VALUE, kind="token")  # named like an app's, but no app is called that
    c, path = papi.client(), "/api/apps/orphan/credentials/forget"
    assert c.get(path).json() == {"app": "orphan", "names": []}
    assert c.post(path, json={"names": ["orphan.token"]}).json() == {"app": "orphan", "removed": [], "skipped": 1}
    assert rt.secrets.exists("orphan.token") and _activity(rt) == []


def test_a_prefixed_name_another_app_owns_is_not_this_apps(papi):
    rt = papi.rt
    _store(rt)
    rt.secrets.set(f"{APP}.shared", VALUE, kind="token", owner_app="grafana")
    assert f"{APP}.shared" not in cred_router.forgettable(rt, APP)
    papi.client().post(PATH, json={"names": [*MINE, f"{APP}.shared"]})
    assert rt.secrets.exists(f"{APP}.shared")


def _job(state, kind="app.remove", app=APP):
    return lambda rt: rt.runner._insert(kind, {}, app, "operator", state)


def _switch(state):
    def make(rt):
        sw = switch_state.create(rt.db, group="monitor", from_app=APP, to_app="gatus")
        switch_state.set_state(rt.db, sw, state)

    return make


BLOCKERS = {
    "queued job": (_job("queued"), "job"),
    "running job": (_job("running"), "job"),
    "another app's queued install": (_job("queued", "app.install", "grafana"), "install"),
    "another app's running install": (_job("running", "app.install", "grafana"), "install"),
    "switch running": (_switch("running"), "switch"),
    "switch parked": (_switch("parked"), "switch"),
    "switch interrupted": (_switch("interrupted"), "switch"),
    "switch rolling back": (_switch("rolling_back"), "switch"),
    "switch rolled back": (_switch("rolled_back"), "switch"),
}


@pytest.mark.parametrize("case", sorted(BLOCKERS))
def test_a_blocker_refuses_the_preview_and_the_delete(papi, case):
    rt = papi.rt
    _store(rt)
    make, word = BLOCKERS[case]
    make(rt)
    c = papi.client()
    for r in (c.get(PATH), c.post(PATH, json={"names": MINE})):
        assert r.status_code == 409 and word in r.json()["message"], (case, r.text)
    assert all(rt.secrets.exists(n) for n in MINE) and _activity(rt) == []


def test_an_unfinished_migration_refuses(papi, monkeypatch):
    _store(papi.rt)
    monkeypatch.setattr(cred_router, "_migrating", lambda _rt, app: {"app": app} if app == APP else None)
    c = papi.client()
    for r in (c.get(PATH), c.post(PATH, json={"names": MINE})):
        assert r.status_code == 409 and "migration" in r.json()["message"], r.text
    assert all(papi.rt.secrets.exists(n) for n in MINE) and _activity(papi.rt) == []


def test_the_vpn_and_a_custom_app_are_refused_over_http(papi, monkeypatch):
    c = papi.client()
    r = c.get("/api/apps/vpn/credentials/forget")
    assert r.status_code == 409 and "shared VPN" in r.json()["message"]
    monkeypatch.setattr(cred_router.custom, "row_of", lambda _db, app: object() if app == "custom-mine" else None)
    for r in (c.get("/api/apps/custom-mine/credentials/forget"),
              c.post("/api/apps/custom-mine/credentials/forget", json={"names": ["custom-mine.token"]})):  # fmt: skip
        assert r.status_code == 409 and "custom app" in r.json()["message"], r.text


def test_the_delete_is_refused_while_a_job_holds_the_apps_lock(papi):
    rt = papi.rt
    _store(rt)
    with acquire(f"app:{APP}", timeout=0, owner="test", paths=rt.paths):
        r = papi.client().post(PATH, json={"names": MINE})
    assert r.status_code == 409 and "job" in r.json()["message"], r.text
    assert all(rt.secrets.exists(n) for n in MINE) and _activity(rt) == []
    assert papi.client().post(PATH, json={"names": MINE}).json()["removed"] == MINE  # free again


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


def test_cli_warns_when_a_named_secret_was_not_deleted(cli, capsys):
    fake = Fake({("GET", PATH): [jdoc({"app": APP, "names": MINE})],
                 ("POST", PATH): [jdoc({"app": APP, "removed": MINE[:1], "skipped": 1})]})  # fmt: skip
    assert run_with(cli, fake, "credentials", "forget", APP, "--yes") == 0
    err = capsys.readouterr().err
    assert "1 were already gone" in err and "1 of the 3 named secret(s) were not deleted" in err
