"""Forgetting a removed app's stored secrets: its names only, refused while anything may read them, after a confirm."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from _auth_helpers import Browser, freeze, setup_admin
from test_cli_client import Fake, jdoc, run_with

from stackhull.api.routers import credentials as cred_router
from stackhull.cli import commands
from stackhull.core import runtime_state
from stackhull.core.locks import acquire
from stackhull.core.secrets import SYSTEM_NAMESPACES
from stackhull.lifecycle import records, rotate, switch_state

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


def test_forget_drops_the_rotation_marks_of_the_deleted_secrets_only(papi):
    rt = papi.rt
    _store(rt)
    for app, name in ((APP, "admin_password"), (APP, "api_key"), ("uptime-kuma-push", "token")):
        rotate._mark(SimpleNamespace(runtime=rt), app, name)
    assert papi.client().post(PATH, json={"names": [f"{APP}.admin_password"]}).status_code == 200
    assert runtime_state.keys(rt.db, rotate.MARK) == [f"{rotate.MARK}uptime-kuma-push:token", f"{rotate.MARK}{APP}:api_key"]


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


def _retired_v1_app(rt):
    shipped = {m.id for m in rt.registry.all()}
    return next((i for i in sorted(cred_router.V1_APP_IDS) if i not in shipped and records.get_app(rt.db, i) is None),
                None)  # fmt: skip


def test_a_retired_v1_app_with_only_ownerless_secrets_is_found_and_forgotten(papi):
    rt = papi.rt
    app = _retired_v1_app(rt)
    if app is None:
        pytest.skip("every 1.x app id is shipped by this fixture registry")
    rt.secrets.set(f"{app}.api_key", VALUE, kind="api_key")  # what a v1 migration copies: no owner
    path = f"/api/apps/{app}/credentials/forget"
    c = papi.client()
    assert c.get(path).json() == {"app": app, "names": [f"{app}.api_key"]}
    assert c.post(path, json={"names": [f"{app}.api_key"]}).json() == {"app": app, "removed": [f"{app}.api_key"],
                                                                         "skipped": 0}  # fmt: skip
    assert not rt.secrets.exists(f"{app}.api_key")
    r = c.get("/api/apps/auth/credentials/forget")
    assert r.status_code == 409 and "StackHull's own secrets" in r.json()["message"]


def test_no_v1_app_id_is_a_system_namespace():
    assert cred_router.V1_APP_IDS and not cred_router.V1_APP_IDS & SYSTEM_NAMESPACES


def _core_ownerless_names():
    """The ownerless secret names StackHull's core writes (constants and the shapes of the generated ones)."""
    from stackhull.api.routers.observe_agents import PUSH_SECRET
    from stackhull.backups import keys
    from stackhull.certs.lego import TOKEN_SECRET
    from stackhull.certs.store import PFX_SECRET
    from stackhull.core.auth import CSRF_KEY, TOTP_PENDING, TOTP_SECRET
    from stackhull.links.daemon_scrape import NAME as SCRAPE
    from stackhull.migrate.v1_reader import SECRET_MAP
    from stackhull.notify.channels import secret_name as notify_secret

    return {TOTP_SECRET, TOTP_PENDING, CSRF_KEY, PFX_SECRET, TOKEN_SECRET, f"{TOKEN_SECRET}.mail", PUSH_SECRET, SCRAPE,
            keys.NAME, notify_secret("ops", "token"), "registry.ghcr.io", *(r.new_name for r in SECRET_MAP)}


def test_every_ownerless_core_secret_is_out_of_a_forgets_reach(papi):
    """A core secret has no dot, or its prefix is reserved, or it is a v1 app's own (named for that app)."""
    rt = papi.rt
    names = _core_ownerless_names()
    # any other ownerless write in the source with a literal ``<prefix>.`` name must be reserved too
    src = Path(cred_router.__file__).resolve().parents[2]
    call = re.compile(r"\.(?:set|generate)\(\s*f?\"([a-z][a-z0-9-]*)\.")
    for py in src.rglob("*.py"):
        for line in py.read_text(encoding="utf-8").splitlines():
            if (m := call.search(line)) and "owner_app" not in line and "{" not in m.group(1):
                names.add(f"{m.group(1)}.x")
    for name in sorted(names):
        prefix = name.split(".", 1)[0] if "." in name else None
        assert prefix is None or prefix in SYSTEM_NAMESPACES or prefix in cred_router.V1_APP_IDS, name
        if prefix in SYSTEM_NAMESPACES:
            rt.secrets.set(name, VALUE, kind="token")
            assert name not in cred_router.forgettable(rt, prefix)


def test_a_prefixed_name_another_app_owns_is_not_this_apps(papi):
    rt = papi.rt
    _store(rt)
    rt.secrets.set(f"{APP}.shared", VALUE, kind="token", owner_app="grafana")
    assert f"{APP}.shared" not in cred_router.forgettable(rt, APP)
    papi.client().post(PATH, json={"names": [*MINE, f"{APP}.shared"]})
    assert rt.secrets.exists(f"{APP}.shared")


def _job(state, kind="app.remove", app=APP, params=None):
    return lambda rt: rt.runner._insert(kind, params or {}, app, "operator", state)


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
    # a switch away from it, queued before its switch row exists: the job's app is the target
    "queued switch from it": (_job("queued", "app.switch", "gatus", {"app": "gatus", "from": APP, "to": "gatus"}),
                              "job of"),
    "queued switch rollback": (_job("queued", "app.switch.rollback", None, {"switch_id": 7}), "app.switch.rollback"),
    "running switch finalize": (_job("running", "app.switch.finalize", None, {"switch_id": 7, "app": "gatus"}),
                                "app.switch.finalize"),
    "queued restore of it": (_job("queued", "backup.restore", APP, {"set": "s1", "app": APP}), "job of"),
    "running v1 migration": (_job("running", "migrate.apply", None, {"report_id": 1}), "migrate.apply"),
    "queued 1.x dry run": (_job("queued", "migrate.dryrun", None), "migrate.dryrun"),
    "queued host rename": (_job("queued", "migration.host_rename", None), "migration.host_rename"),
    "a job naming it in its params": (_job("queued", "app.restart", None, {"app": APP}), "job of"),
}  # fmt: skip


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


def test_a_job_of_another_app_that_never_touches_these_secrets_does_not_refuse(papi):
    rt = papi.rt
    _store(rt)
    for kind in ("app.restart", "backup.restore", "app.generation_upgrade"):
        rt.runner._insert(kind, {"app": "grafana"}, "grafana", "operator", "queued")
    assert cred_router._forget_refusal(rt, APP) is None
    assert papi.client().post(PATH, json={"names": MINE}).json()["removed"] == MINE


def _dry_run(rt, *apps):
    from stackhull.migrate.reports import store_report

    store_report(rt.db, {"id": "-".join(("r", *apps)), "generated_at": "2026-12-19T00:00:00Z", "v1_version": "1.0", "plan_hash": "h",
                         "blockers": [], "plan": {"apps": [{"app_id": a} for a in apps]}}, "cli")  # fmt: skip


def test_an_app_the_pending_dry_run_lists_is_refused_before_any_apply(papi):
    rt = papi.rt
    _store(rt)
    _dry_run(rt, APP)  # a stored dry-run report and no migration run
    c = papi.client()
    for r in (c.get(PATH), c.post(PATH, json={"names": MINE})):
        msg = r.json()["message"]
        assert r.status_code == 409 and "dry run" in msg and "--ignore-pending-migration" in msg, r.text
    assert all(rt.secrets.exists(n) for n in MINE) and _activity(rt) == []
    _dry_run(rt, "grafana")  # a newer dry run that no longer lists it
    assert cred_router._forget_refusal(rt, APP) is None


def test_ignore_pending_migration_skips_only_the_dry_run_check(papi):
    rt = papi.rt
    _store(rt)
    _dry_run(rt, APP, "auth")
    c, q = papi.client(), "?ignore_pending_migration=true"
    assert c.get(PATH + q).json() == {"app": APP, "names": MINE}
    rt.runner._insert("app.remove", {}, APP, "operator", "queued")  # every other check still refuses
    assert c.post(PATH + q, json={"names": MINE}).status_code == 409
    rt.db.connection().execute("UPDATE jobs SET status = 'succeeded'")
    rt.db.connection().commit()
    assert c.post(PATH + q, json={"names": MINE}).json()["removed"] == MINE
    r = c.get("/api/apps/auth/credentials/forget" + q)
    assert r.status_code == 409 and "StackHull's own secrets" in r.json()["message"]


def test_cli_ignore_pending_migration_sends_the_flag(cli):
    q = "?ignore_pending_migration=true"
    fake = Fake({("GET", PATH + q): [jdoc({"app": APP, "names": MINE})],
                 ("POST", PATH + q): [jdoc({"app": APP, "removed": MINE, "skipped": 0})]})  # fmt: skip
    assert run_with(cli, fake, "credentials", "forget", APP, "--yes", "--ignore-pending-migration") == 0
    assert _posts(fake) == [(PATH + q, {"names": MINE})]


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


def test_cli_a_bad_app_id_is_a_usage_error_and_sends_nothing(cli, capsys):
    fake = Fake({})
    assert run_with(cli, fake, "credentials", "forget", "Bad/../id", "--yes") == 2
    assert fake.calls == [] and "not an app id" in capsys.readouterr().err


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


# -- an install storing one-shot inputs ------------------------------------------------------


def test_a_job_holding_the_apps_lock_never_makes_an_install_with_inputs_wait(bundled):
    from _api_helpers import Api

    with acquire("app:plex", timeout=0, owner="job:1", paths=bundled.paths):  # e.g. a remove or pack upgrade
        r = Api(bundled).client().post("/api/apps/plex/install", json={"secrets": {"claim": VALUE}})
    assert r.status_code == 202, r.text
    assert bundled.secrets.exists("plex.claim")


def test_an_install_storing_one_shot_inputs_holds_the_secrets_lock_against_a_forget(bundled):
    from _api_helpers import Api

    c, body = Api(bundled).client(), {"secrets": {"claim": VALUE}}
    with acquire("secrets:plex", timeout=0, owner=cred_router.FORGET_KIND, paths=bundled.paths):  # a forget in flight
        r = c.post("/api/apps/plex/install", json=body)
    assert r.status_code == 409 and "forget" in r.json()["message"] and VALUE not in r.text, r.text
    assert not bundled.secrets.exists("plex.claim") and bundled.runner.list(kind="app.install") == []
    r = c.post("/api/apps/plex/install", json=body)  # free again: stored and queued in one step
    assert r.status_code == 202, r.text
    assert bundled.secrets.exists("plex.claim") and bundled.runner.list(kind="app.install", status="queued")
    with acquire("secrets:plex", timeout=0, owner="test", paths=bundled.paths):  # the request let go of the lock
        pass
    r = c.get("/api/apps/plex/credentials/forget")  # and the queued install now refuses a forget
    assert r.status_code == 409 and "queued" in r.json()["message"]


def test_a_forget_arriving_while_an_install_stores_its_inputs_is_refused(bundled, monkeypatch):
    import threading

    from _api_helpers import Api

    bundled.secrets.set("plex.token", VALUE, kind="token")  # a stored secret of plex a forget would delete
    c, real, seen = Api(bundled).client(), bundled.secrets.set, []

    def racing_set(name, *args, **kwargs):  # inside the install's store-then-queue step
        if name == "plex.claim" and not seen:
            t = threading.Thread(target=lambda: seen.append(
                c.post("/api/apps/plex/credentials/forget", json={"names": ["plex.token", "plex.claim"]})))
            t.start()
            t.join()
        return real(name, *args, **kwargs)

    monkeypatch.setattr(bundled.secrets, "set", racing_set)
    assert c.post("/api/apps/plex/install", json={"secrets": {"claim": VALUE}}).status_code == 202
    assert seen and seen[0].status_code == 409 and "busy" in seen[0].json()["message"], seen[0].text
    assert bundled.secrets.exists("plex.token") and bundled.secrets.exists("plex.claim")
