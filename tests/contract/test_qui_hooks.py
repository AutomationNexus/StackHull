"""qui's setup claim, API key, qBittorrent instance and login check."""

from __future__ import annotations

import json
from urllib.parse import urlsplit

import pytest
from _links_helpers import LinkCtx, rows
from asserts import assert_literal_secret
from fakes.qui import FakeQui

from stackhull.lifecycle import hookctx
from stackhull.links.markers import CURRENT, with_suffix
from stackhull.links.reconcile import sync, unlink

HOST = "http://qbittorrent:8080"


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
    env.qui.instances[iid].update(drift, password="gone", isActive=False, hasLocalFilesystemAccess=True)
    before = env.qui.writes
    assert run(env).status == "ok" and env.qui.writes == before + 1
    item = env.qui.instances[iid]
    assert (item["host"], item["username"], item["apiKey"]) == (HOST, env.key("qbittorrent", "webui_username"), "")
    assert item["password"] == env.key("qbittorrent", "webui_password")
    assert item["isActive"] is False and item["hasLocalFilesystemAccess"] is True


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
