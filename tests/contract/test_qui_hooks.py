"""qui's setup claim, API key, qBittorrent instance and login check."""

from __future__ import annotations

import contextlib
import http.client
import json
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from _lifecycle_helpers import hold
from _links_helpers import LinkCtx, rows
from asserts import assert_literal_secret
from fakes.qui import FakeQui

from stackhull.core import naming
from stackhull.core.mountinfo import MountIdentity, MountRequirement
from stackhull.docker.controller import ComposeResult
from stackhull.lifecycle import hookctx, records, redeploy, startup
from stackhull.lifecycle.redeploy import LifecycleError, redeploy_app
from stackhull.links.markers import CURRENT, with_suffix
from stackhull.links.reconcile import sync, unlink

HOST = "http://qbittorrent:8080"
MARK = naming.QUI_LOCAL_ACCESS


@pytest.fixture
def qui_env(pilot, monkeypatch):
    """``qui_env(*apps)`` -> the pilot with a qui fake behind ``qui`` (``env.qui``), next to the other fakes."""

    def build(*apps):
        env = pilot("qui", *apps)
        env.qui = FakeQui()
        others = hookctx._transport

        def transport(method, url, headers, body, timeout):
            u = urlsplit(url)
            if u.hostname == "qui":
                return env.qui.handle(method, u.path, headers, body)
            return others(method, url, headers, body, timeout)

        monkeypatch.setattr(hookctx, "_transport", transport)
        return env

    return build


def phase(env, name, *args, **kw):
    return hookctx.run_phase(LinkCtx(env.rt), "qui", name, *args, **kw)


def run(env, **kw):
    (res,) = [r for r in sync(LinkCtx(env.rt), {"provider": "qbittorrent"}, **kw).results if r.consumer == "qui"]
    return res


def harvest(env):
    res = phase(env, "harvest", stage="readback", mode="install")
    assert res.ok, res.message
    return res


def drop(env):
    (link,) = [r for r in rows(env.rt) if r["consumer"] == "qui"]
    return unlink(LinkCtx(env.rt), link)


def linked(env):
    harvest(env)
    assert run(env).status == "ok"
    (iid,) = env.qui.instances
    return iid


# -- the account and the API key ---------------------------------------------------------------------------------


def test_harvest_makes_the_account_and_a_key_that_can_manage_instances_only(qui_env):
    env = qui_env()
    harvest(env)
    assert env.qui.user == ("admin", env.key("qui", "admin_password"))
    (key,) = env.qui.keys.values()
    assert key["key"] == env.key("qui", "api_key") and key["name"] == CURRENT
    assert key["permissions"] == [{"area": "instances", "level": "write"}] and key["instanceIds"] == []
    assert not any(p.endswith("/login") for _m, p, _h, _b in env.qui.requests)  # the claim's own session is enough


def test_a_second_harvest_writes_nothing(qui_env):
    env = qui_env()
    harvest(env)
    env.qui.requests.clear()
    harvest(env)
    assert [(m, p) for m, p, _h, _b in env.qui.requests] == [("GET", "/api/instances")]


def test_harvest_only_runs_at_readback(qui_env):
    env = qui_env()
    for stage in ("preseed", "rotate"):
        assert phase(env, "harvest", stage=stage, mode="install").ok
    assert not env.qui.requests and env.qui.user is None


def test_a_key_that_was_deleted_in_qui_is_replaced_and_no_second_one_is_left(qui_env):
    env = qui_env()
    harvest(env)
    (kid,) = env.qui.keys
    env.qui.keys[kid]["key"] = "rotated-elsewhere"
    env.qui.keys[90] = {"id": 90, "key": "k", "name": "mine", "permissions": [], "instanceIds": []}
    harvest(env)
    assert kid not in env.qui.keys and 90 in env.qui.keys and len(env.qui.keys) == 2  # the operator's own key stays
    assert env.key("qui", "api_key") in {k["key"] for k in env.qui.keys.values()}


def test_a_qui_that_lost_its_database_is_claimed_again(qui_env):
    env = qui_env()
    harvest(env)
    password = env.key("qui", "admin_password")
    env.qui.user, env.qui.keys = None, {}
    harvest(env)
    assert env.qui.user == ("admin", password) and len(env.qui.keys) == 1


def test_an_account_somebody_else_made_is_left_alone_and_the_link_waits_on_the_checklist(qui_env):
    env = qui_env("qbittorrent")
    env.qui.user = ("someone", "their-own-password")
    harvest(env)
    assert env.qui.user == ("someone", "their-own-password") and not env.qui.keys and env.qui.writes == 0
    assert len([p for _m, p, _h, _b in env.qui.requests if p.endswith("/login")]) == 1  # five wrong ones lock everybody out
    assert run(env).status == "checklist" and not env.qui.instances


def test_a_locked_sign_in_does_not_fail_the_harvest_but_an_open_setup_that_cannot_be_closed_does(qui_env, monkeypatch):
    env = qui_env("qbittorrent")
    env.qui.user, env.qui.login_locked = ("admin", "x" * 12), True
    harvest(env)
    assert not env.qui.keys and run(env).status == "error"  # retried by the next sync, not a step for the operator
    env.qui.user = None
    real = env.qui.handle
    monkeypatch.setattr(env.qui, "handle", lambda m, p, h, b: (429, [], b"") if p.endswith("/setup") else real(m, p, h, b))
    assert not phase(env, "harvest", stage="readback", mode="install").ok


# -- the qBittorrent instance -------------------------------------------------------------------------------------


def test_the_link_makes_one_instance_with_the_webui_login_and_a_second_run_writes_nothing(qui_env):
    env = qui_env("qbittorrent")
    item = env.qui.instances[linked(env)]
    assert item["name"].endswith(with_suffix("")) and item["host"] == HOST
    assert (item["username"], item["password"]) == (env.key("qbittorrent", "webui_username"), env.key("qbittorrent", "webui_password"))
    assert_literal_secret(item["password"])
    env.qui.requests.clear()
    assert run(env).status == "ok"
    assert {m for m, *_ in env.qui.requests} == {"GET"} and len(env.qui.instances) == 1


@pytest.mark.parametrize("drift", [{"host": "http://elsewhere.example.com"}, {"username": "x"}, {"apiKey": "k"},
                                   {"hasDecryptionError": True}])  # fmt: skip
def test_a_drifted_instance_is_put_right_and_keeps_what_the_operator_set(qui_env, drift):
    env = qui_env("qbittorrent")
    iid = linked(env)
    env.qui.instances[iid].update(drift, password="gone", isActive=False, useSubcategories=True)
    before = env.qui.writes
    assert run(env).status == "ok" and env.qui.writes == before + 1
    item = env.qui.instances[iid]
    assert (item["host"], item["username"], item["apiKey"]) == (HOST, env.key("qbittorrent", "webui_username"), "")
    assert item["password"] == env.key("qbittorrent", "webui_password")
    assert item["isActive"] is False and item["useSubcategories"] is True


def test_a_rotated_password_is_pushed_when_secrets_are_forced(qui_env):
    env = qui_env("qbittorrent")
    iid = linked(env)
    env.qui.instances[iid]["password"] = "old"
    assert run(env).status == "ok" and env.qui.instances[iid]["password"] == "old"  # qui never shows it
    assert run(env, force_secrets=True).status == "ok"
    assert env.qui.instances[iid]["password"] == env.key("qbittorrent", "webui_password")


@pytest.mark.parametrize("takeover", [False, True])
def test_an_operators_instance_for_the_same_address_is_never_changed(qui_env, takeover):
    env = qui_env("qbittorrent")
    harvest(env)
    iid = env.qui.add_instance("My qBit", HOST + "/")
    before = dict(env.qui.instances[iid])
    assert run(env, takeover=takeover).status == "exists-unmanaged"
    assert env.qui.instances == {iid: before}
    assert drop(env) is None and env.qui.instances == {iid: before}


def test_an_old_ref_never_names_an_operators_instance_of_a_recreated_database(qui_env):
    """A new database counts from 1 again: the id of the old managed instance can be the operator's now."""
    env = qui_env("qbittorrent")
    iid = linked(env)
    theirs = {**env.qui.instances[iid], "name": "Seedbox", "host": "http://seedbox.example.com"}
    env.qui.instances = {iid: dict(theirs)}
    assert run(env).status == "ok"
    assert env.qui.instances[iid] == theirs and len(env.qui.instances) == 2


def test_unlink_deletes_only_the_managed_instance(qui_env):
    env = qui_env("qbittorrent")
    harvest(env)
    keep = env.qui.add_instance("Seedbox", "http://seedbox.example.com")
    assert run(env).status == "ok" and len(env.qui.instances) == 2
    assert drop(env) is None
    assert list(env.qui.instances) == [keep]


def test_unlink_leaves_an_instance_the_operator_renamed_and_accepts_one_deleted_by_hand(qui_env):
    env = qui_env("qbittorrent")
    iid = linked(env)
    env.qui.instances[iid]["name"] = "Mine now"
    assert drop(env) is None and list(env.qui.instances) == [iid]
    env.qui.instances.clear()
    assert drop(env) is None


def test_unlink_does_not_claim_a_qui_without_an_account_and_reports_one_it_cannot_reach(qui_env):
    env = qui_env("qbittorrent")
    linked(env)
    env.qui.keys = {}
    env.qui.user = ("someone", "their-own-password")
    assert drop(env) is not None and len(env.qui.instances) == 1  # nothing was deleted, so nothing says it was
    env.qui.user = None
    assert drop(env) is None and env.qui.user is None


def test_nothing_but_the_account_the_key_and_the_instances_is_ever_written(qui_env):
    env = qui_env("qbittorrent")
    linked(env)
    run(env, force_secrets=True)
    drop(env)
    assert {p.split("/")[2] for _m, p in env.qui.mutations()} == {"auth", "api-keys", "instances"}
    assert all(len(p.strip("/").split("/")) <= 3 for _m, p in env.qui.mutations())  # no route under an instance
    sent = [json.loads(b) for m, p, _h, b in env.qui.requests if m in ("POST", "PUT") and p.startswith("/api/instances")]
    assert all(set(b) <= {"name", "host", "username", "password", "apiKey"} for b in sent)


# -- the read-only view of the data folder ------------------------------------------------------------------------

LOCAL = "hasLocalFilesystemAccess"


def binds(env, *, mounted, rw=False, source=None):
    """Give the running qui the data mount, or take it away."""
    source = source or env.rt.settings.paths.data_root
    mounts = [{"Destination": "/homeserver/data", "Source": source, "RW": rw}] if mounted else []
    env.rt.docker.containers["hull-qui"].inspect_extra = {"Mounts": mounts}


def option(env, on):
    rec = records.get_app(env.rt.db, "qui")
    records.upsert_app(env.rt.db, "qui", options={"data_access": on}, exposure=rec.exposure, auth_mode=rec.auth_mode)
    stack = env.rt.paths.stacks / "qui" / "compose.yml"
    if not (stack.is_file() and stack.read_text(encoding="utf-8").startswith("name:")):  # a real render stays
        rendered(env, view=on)  # what a redeploy writes before its hook


def rendered(env, *, view):
    """Write the ``compose.yml`` a render would leave: with or without the read-only data mount."""
    source = env.rt.settings.paths.data_root
    mounts = [{"type": "bind", "source": source, "target": "/homeserver/data", "read_only": True}] if view else []
    stack = env.rt.paths.stacks / "qui"
    stack.mkdir(parents=True, exist_ok=True)
    doc = {"services": {"qui": {"container_name": "hull-qui", "volumes": mounts}}}
    (stack / "compose.yml").write_text(json.dumps(doc), encoding="utf-8")


def view(env, *, option: bool, mounted, rw=False):
    """Store the option ``data_access``, run the redeploy's ``before_start`` when it is on, and set the mount."""
    globals()["option"](env, option)
    if option:
        assert phase(env, "before_start", mode="redeploy").ok
    binds(env, mounted=mounted, rw=rw)


def marked(env):
    return (env.dir("qui") / MARK).exists()


def test_local_access_follows_the_option_on_the_managed_instance_only(qui_env):
    env = qui_env("qbittorrent")
    harvest(env)
    theirs = env.qui.add_instance("Seedbox", "http://seedbox.example.com")
    view(env, option=True, mounted=True)
    assert run(env).status == "ok"
    (iid,) = set(env.qui.instances) - {theirs}
    assert env.qui.instances[iid][LOCAL] is True and env.qui.instances[theirs][LOCAL] is False
    env.qui.requests.clear()
    assert run(env).status == "ok" and {m for m, *_ in env.qui.requests} == {"GET"}
    view(env, option=False, mounted=False)
    assert run(env).status == "ok"
    assert env.qui.instances[iid][LOCAL] is False and env.qui.instances[theirs][LOCAL] is False
    env.qui.requests.clear()
    assert run(env).status == "ok" and {m for m, *_ in env.qui.requests} == {"GET"}
    assert all(p.startswith("/api/instances") for _m, p in env.qui.mutations())


def test_an_instance_that_exists_already_gets_local_access_with_the_view(qui_env):
    env = qui_env("qbittorrent")
    iid = linked(env)
    assert env.qui.instances[iid][LOCAL] is False
    view(env, option=True, mounted=True)
    assert run(env).status == "ok" and env.qui.instances[iid][LOCAL] is True


@pytest.mark.parametrize(("option", "mounted", "rw"), [(True, False, False), (False, True, False), (True, True, True)])
def test_local_access_needs_the_option_and_a_read_only_view_in_the_running_container(qui_env, option, mounted, rw):
    env = qui_env("qbittorrent")
    iid = linked(env)
    env.qui.instances[iid][LOCAL] = True
    view(env, option=option, mounted=mounted, rw=rw)
    assert run(env).status == "ok" and env.qui.instances[iid][LOCAL] is False


@pytest.mark.parametrize(("ssh", "hardlinks"), [({}, False), ({"sshHost": "h.example.com", "sshHostKeyPinned": True}, True)])
def test_the_link_modes_that_need_local_access_go_with_it(qui_env, ssh, hardlinks):
    env = qui_env("qbittorrent")
    view(env, option=True, mounted=True)
    iid = linked(env)
    env.qui.instances[iid].update(ssh, useHardlinks=True, useReflinks=True)
    view(env, option=False, mounted=False)
    assert run(env).status == "ok"
    item = env.qui.instances[iid]
    assert (item[LOCAL], item["useHardlinks"], item["useReflinks"]) == (False, hardlinks, False)


# -- local access never outlives the view -------------------------------------------------------------------------


def with_access(env):
    """A linked qui with the view and local access on for the managed instance."""
    harvest(env)
    view(env, option=True, mounted=True)
    iid = linked(env)
    assert env.qui.instances[iid][LOCAL] is True and marked(env)
    env.qui.requests.clear()
    return iid


@pytest.mark.parametrize("mode", ["auto", "manual", "off"])
def test_the_redeploy_without_the_view_turns_access_off_first_whatever_the_link_mode(qui_env, mode):
    env = qui_env("qbittorrent")
    iid = with_access(env)
    env.rt.db.connection().execute("UPDATE links SET mode=? WHERE consumer='qui'", (mode,))
    option(env, False)
    res = phase(env, "before_start", mode="redeploy")
    assert res.ok, res.message
    assert env.qui.instances[iid][LOCAL] is False and ("PUT", f"/api/instances/{iid}") in env.qui.mutations()


def test_a_stopped_qui_is_not_replaced_without_the_view_and_a_start_of_its_container_is_allowed(qui_env):
    env = qui_env("qbittorrent")
    iid = with_access(env)
    env.rt.docker.containers["hull-qui"].status = "exited"
    option(env, False)
    res = phase(env, "before_start", mode="redeploy")
    assert not res.ok and "start qui, then redeploy" in res.message
    assert phase(env, "before_start", mode="redeploy", keeps_containers=True).ok  # the old container has the view
    assert env.qui.instances[iid][LOCAL] is True and env.qui.requests == []


def test_a_restored_database_with_no_view_is_cleared_or_the_redeploy_is_refused(qui_env):
    env = qui_env("qbittorrent")
    iid = with_access(env)
    option(env, False)
    binds(env, mounted=False)  # a backup's qui.db and its note, in a container without the mount
    env.rt.docker.containers["hull-qui"].status = "exited"
    res = phase(env, "before_start", mode="redeploy")
    assert not res.ok and "turn the option data_access on and redeploy" in res.message
    assert not phase(env, "before_start", mode="redeploy", keeps_containers=True).ok
    env.rt.docker.containers["hull-qui"].status = "running"
    assert phase(env, "before_start", mode="redeploy").ok and env.qui.instances[iid][LOCAL] is False


def test_an_operators_instance_with_access_stops_the_redeploy_and_is_not_changed(qui_env):
    env = qui_env("qbittorrent")
    iid = with_access(env)
    theirs = env.qui.add_instance("Seedbox", "http://seedbox.example.com", **{LOCAL: True})
    option(env, False)
    res = phase(env, "before_start", mode="redeploy")
    assert not res.ok and "'Seedbox'" in res.message
    assert env.qui.instances[theirs][LOCAL] is True and env.qui.instances[iid][LOCAL] is False


def test_a_change_qui_does_not_keep_stops_the_redeploy(qui_env, monkeypatch):
    env = qui_env("qbittorrent")
    with_access(env)
    option(env, False)
    real = env.qui._instances
    monkeypatch.setattr(env.qui, "_instances", lambda m, r, d: real("GET", r, d) if m == "PUT" else real(m, r, d))
    res = phase(env, "before_start", mode="redeploy")
    assert not res.ok and "kept local filesystem access on" in res.message


def test_a_half_answered_request_stops_the_redeploy_with_the_way_out(qui_env, monkeypatch):
    env = qui_env("qbittorrent")
    with_access(env)
    option(env, False)
    real = hookctx._transport

    def half(method, url, headers, body, timeout):
        if "/api/" in url:
            raise http.client.BadStatusLine("x")
        return real(method, url, headers, body, timeout)

    monkeypatch.setattr(hookctx, "_transport", half)
    res = phase(env, "before_start", mode="redeploy")
    assert not res.ok and "qui does not answer" in res.message and "then redeploy" in res.message


@pytest.mark.parametrize("restart", [True, False])
def test_a_restart_of_a_stopped_qui_with_access_and_no_view_is_refused(qui_env, monkeypatch, restart):
    env = qui_env("qbittorrent")
    with_access(env)
    option(env, False)
    binds(env, mounted=False)  # an older backup: qui.db says access is on, this container has no view
    env.rt.docker.containers["hull-qui"].status = "exited"
    monkeypatch.setattr(env.rt.docker, "compose_restart", lambda *a, **kw: pytest.fail("qui was started"))
    with pytest.raises(LifecycleError, match="qui is not running"), hold(env.rt, "network", "app:qui"):
        redeploy.restart_app(LinkCtx(env.rt), "qui")


@pytest.mark.parametrize("may", [False, True])
def test_a_released_hold_runs_before_start_first(qui_env, may):
    env = qui_env("qbittorrent")
    with_access(env)
    if not may:
        option(env, False)
        binds(env, mounted=False)
    env.rt.docker.containers["hull-qui"].status = "exited"
    redeploy._save_holds(env.rt, {"hull-qui": {"app": "qui", "mount": "data_root", "held_at": "t"}})
    records.set_desired_state(env.rt.db, "qui", "running")
    assert redeploy.release_holds(LinkCtx(env.rt), "qui") == (["hull-qui"] if may else [])
    assert env.rt.docker.containers["hull-qui"].status == ("running" if may else "exited")
    assert redeploy.load_holds(env.rt) == {}


@pytest.mark.parametrize("saved,view", [(True, False), (False, True)])
def test_containers_made_anew_are_judged_by_the_compose_file_not_the_saved_option(qui_env, saved, view):
    env = qui_env("qbittorrent")
    iid = with_access(env)
    option(env, saved)
    rendered(env, view=view)  # a cut-off redeploy, or an option that changed after the render
    assert phase(env, "before_start", mode="redeploy").ok
    assert env.qui.instances[iid][LOCAL] is view


def test_a_redeploy_that_fails_before_up_puts_the_old_compose_file_back(qui_env, monkeypatch, tmp_path):
    env = qui_env("qbittorrent")
    real_folders(env, tmp_path)
    monkeypatch.setattr(redeploy, "health_gate", lambda *a, **kw: None)
    with_access(env)
    with hold(env.rt, "network", "app:qui"):
        redeploy_app(LinkCtx(env.rt), "qui")
    binds(env, mounted=True)
    stack = env.rt.paths.stacks / "qui" / "compose.yml"
    before = stack.read_bytes()
    option(env, False)
    monkeypatch.setattr(env.rt.docker, "compose_pull", lambda *a, **kw: ComposeResult(False, 1, ("no",), 0.0))
    with pytest.raises(LifecycleError, match="pull"), hold(env.rt, "network", "app:qui"):
        redeploy_app(LinkCtx(env.rt), "qui")
    assert stack.read_bytes() == before


@pytest.mark.parametrize("folder,left", [("elsewhere", False), (None, True)])
def test_ssh_does_not_keep_access_over_another_host_folder(qui_env, folder, left):
    env = qui_env("qbittorrent")
    iid = with_access(env)
    env.qui.instances[iid]["sshHost"] = "files.example.com"
    binds(env, mounted=True, source=folder)
    assert run(env).status == "ok"
    assert env.qui.instances[iid][LOCAL] is left


def test_own_refs_are_read_only_by_a_hook_that_asks(qui_env, monkeypatch):
    env = qui_env("qbittorrent")
    harvest(env)
    monkeypatch.setattr(hookctx, "_own_refs", lambda *a: pytest.fail("read without being asked"))
    assert phase(env, "login_check", mode="check").value == "on"


def test_a_qui_that_never_had_the_view_is_not_asked_anything(qui_env):
    env = qui_env("qbittorrent")
    linked(env)
    env.rt.docker.containers["hull-qui"].status = "exited"
    env.qui.requests.clear()
    assert phase(env, "before_start", mode="redeploy").ok and env.qui.requests == [] and not marked(env)


def test_the_note_goes_only_when_the_view_is_gone_and_no_instance_has_access(qui_env):
    env = qui_env("qbittorrent")
    with_access(env)
    assert phase(env, "configure", mode="redeploy").ok and marked(env)
    option(env, False)
    binds(env, mounted=False)
    assert phase(env, "configure", mode="redeploy").ok and marked(env)  # access is still on
    assert run(env).status == "ok"
    assert phase(env, "configure", mode="redeploy").ok and not marked(env)


def test_access_stays_off_over_another_host_folder_and_the_reason_is_reported(qui_env):
    env = qui_env("qbittorrent")
    harvest(env)
    option(env, True)
    assert phase(env, "before_start", mode="redeploy").ok
    binds(env, mounted=True, source="/srv/elsewhere")
    ctx = LinkCtx(env.rt)
    sync(ctx, {"provider": "qbittorrent"})
    (item,) = env.qui.instances.values()
    assert item[LOCAL] is False and any("qui sees /srv/elsewhere" in line for line in ctx.lines)


def test_access_waits_for_the_redeploys_note(qui_env):
    env = qui_env("qbittorrent")
    harvest(env)
    option(env, True)
    binds(env, mounted=True)
    assert run(env).status == "ok"
    (item,) = env.qui.instances.values()
    assert item[LOCAL] is False


@pytest.mark.parametrize("local", [False, True])
def test_access_is_left_alone_on_an_instance_with_ssh_set_up(qui_env, local):
    env = qui_env("qbittorrent")
    harvest(env)
    view(env, option=True, mounted=True)
    iid = linked(env)
    env.qui.instances[iid].update({LOCAL: local, "sshHost": "h.example.com"})
    env.qui.requests.clear()
    ctx = LinkCtx(env.rt)
    sync(ctx, {"provider": "qbittorrent"})
    assert env.qui.instances[iid][LOCAL] is local and env.qui.mutations() == []
    assert any("SSH is set up" in line for line in ctx.lines)


def real_folders(env, tmp_path):
    """Point the config and data roots at folders that exist: a whole redeploy makes them."""
    paths = env.rt.settings.paths.model_copy(update={"config_root": str(tmp_path / "cfg"), "data_root": str(tmp_path / "data")})
    (tmp_path / "data").mkdir(exist_ok=True)
    env.rt.settings = env.rt.settings.model_copy(update={"paths": paths})


def test_the_redeploy_turns_access_off_before_it_replaces_the_container(qui_env, monkeypatch, tmp_path):
    env = qui_env("qbittorrent")
    real_folders(env, tmp_path)
    monkeypatch.setattr(redeploy, "health_gate", lambda *a, **kw: None)  # no daemon to probe
    iid = with_access(env)
    option(env, False)
    seen = []
    up = env.rt.docker.compose_up

    def compose_up(*args, **kw):
        seen.append(env.qui.instances[iid][LOCAL])
        return up(*args, **kw)

    monkeypatch.setattr(env.rt.docker, "compose_up", compose_up)
    with hold(env.rt, "network", "app:qui"):
        redeploy_app(LinkCtx(env.rt), "qui")
    assert seen == [False]


def test_a_redeploy_that_cannot_confirm_it_never_replaces_the_container(qui_env, monkeypatch, tmp_path):
    env = qui_env("qbittorrent")
    real_folders(env, tmp_path)
    monkeypatch.setattr(redeploy, "health_gate", lambda *a, **kw: None)  # no daemon to probe
    with_access(env)
    with hold(env.rt, "network", "app:qui"):
        redeploy_app(LinkCtx(env.rt), "qui")  # the stack on disk has the view
    binds(env, mounted=True)
    stack = env.rt.paths.stacks / "qui" / "compose.yml"
    before = stack.read_bytes()
    assert b"/homeserver/data" in before
    option(env, False)
    env.rt.docker.containers["hull-qui"].status = "exited"
    monkeypatch.setattr(env.rt.docker, "compose_up", lambda *a, **kw: pytest.fail("the container was replaced"))
    with pytest.raises(LifecycleError, match="start qui, then redeploy"), hold(env.rt, "network", "app:qui"):
        redeploy_app(LinkCtx(env.rt), "qui")
    assert stack.read_bytes() == before


def test_an_update_gates_like_a_redeploy(qui_env):
    env = qui_env("qbittorrent")
    iid = with_access(env)
    option(env, False)
    env.rt.docker.containers["hull-qui"].status = "exited"
    assert not phase(env, "before_update", mode="update").ok
    env.rt.docker.containers["hull-qui"].status = "running"
    assert phase(env, "before_update", mode="update").ok and env.qui.instances[iid][LOCAL] is False


@pytest.mark.parametrize("bound", [True, False])
def test_an_option_turned_off_still_counts_the_mount_the_old_container_binds(qui_env, monkeypatch, bound):
    env = qui_env("qbittorrent")
    option(env, False)
    binds(env, mounted=bound)
    env.rt.docker.containers["hull-qui"].status = "exited"
    records.set_desired_state(env.rt.db, "qui", "running")
    need = MountRequirement(policy="required_external", identity=MountIdentity(fstype="nfs4"))
    paths = env.rt.settings.paths.model_copy(update={"mounts": {"data_root": need}})
    env.rt.settings = env.rt.settings.model_copy(update={"paths": paths})
    env.rt.host = SimpleNamespace(run=lambda argv: None, read_text=lambda path: "22 1 0:20 / / ext4 rw - ext4 rootfs rw\n")
    if bound:  # a start of the old container would create the absent source: the gate refuses
        with pytest.raises(LifecycleError, match="qui: "):
            redeploy.require_app_mounts(LinkCtx(env.rt), "qui")
    else:
        redeploy.require_app_mounts(LinkCtx(env.rt), "qui")
    opts = redeploy.bound_options(env.rt, env.rt.registry.get("qui"), {"data_access": False})
    assert startup.owns_startup(env.rt.registry.get("qui"), frozenset({"data_root"}), opts) is bound


@pytest.mark.parametrize("view_there", [True, False])
def test_a_start_tells_the_hook_whether_the_containers_are_kept(qui_env, monkeypatch, view_there):
    env = qui_env("qbittorrent")
    seen = []
    monkeypatch.setattr(redeploy, "_hook", lambda c, a, p, **kw: seen.append((p, kw.get("keeps_containers"))))
    monkeypatch.setattr(redeploy, "health_gate", lambda *a, **kw: None)
    monkeypatch.setattr(env.rt.docker, "compose_start" if view_there else "compose_up",
                        lambda *a, **kw: seen.append("compose") or ComposeResult(True, 0, (), 0.0))
    if not view_there:
        monkeypatch.setattr(redeploy, "_absent", lambda rt, app_id: (["hull-qui"], []))
    with hold(env.rt, "network", "app:qui"), contextlib.suppress(LifecycleError):
        redeploy.start_app(LinkCtx(env.rt), "qui")
    assert seen[0] == ("before_start", view_there)


# -- the login check ----------------------------------------------------------------------------------------------


def test_the_login_check_tells_a_closed_login_from_an_open_setup_and_from_auth_turned_off(qui_env):
    env = qui_env()
    assert env.rt.registry.get("qui").login_check == "hook"
    check = lambda: phase(env, "login_check", mode="check").value  # noqa: E731
    assert check() == "off"  # a first visitor could claim it
    harvest(env)
    assert check() == "on"
    env.qui.auth_disabled = True
    assert check() == "off"
    env.qui.ip_refused = True  # also a 403, but not for want of a login
    assert check() == "off"


def test_the_login_check_is_unknown_when_qui_does_not_answer(qui_env, monkeypatch):
    env = qui_env()

    def broken(method, url, headers, body, timeout):
        raise OSError("no route to qui")

    monkeypatch.setattr(hookctx, "_transport", broken)
    assert phase(env, "login_check", mode="check").value == "unknown"
