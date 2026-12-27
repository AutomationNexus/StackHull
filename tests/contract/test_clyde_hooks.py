"""Clyde's TorBox key, webhook token and Plex server in ``config.json``, always written with Clyde stopped."""

from __future__ import annotations

import json
from urllib.parse import urlsplit

import pytest
from _links_helpers import LinkCtx, rows
from fakes.clyde import FakeClyde

from stackhull.lifecycle import hookctx
from stackhull.links.reconcile import sync, unlink

TORBOX = "fake-torbox-key-1"


@pytest.fixture
def clyde_env(pilot, monkeypatch):
    def build(*apps, key=TORBOX):
        env = pilot("clyde", *apps)
        env.clyde = FakeClyde(env.dir("clyde"))
        others = hookctx._transport

        def transport(method, url, headers, body, timeout):
            u = urlsplit(url)
            if u.hostname == "clyde":
                return env.clyde.handle(method, u.path, headers, body)
            return others(method, url, headers, body, timeout)

        monkeypatch.setattr(hookctx, "_transport", transport)
        env.calls = []
        stop, start = env.rt.docker.stop_container, env.rt.docker.start_container
        monkeypatch.setattr(env.rt.docker, "stop_container", lambda n, *a, **k: (env.calls.append("stop"), stop(n, *a, **k))[1])
        monkeypatch.setattr(env.rt.docker, "start_container", lambda n, *a, **k: (env.calls.append("start"), start(n, *a, **k))[1])
        if key:
            env.rt.secrets.set("clyde.torbox_input", key, kind="api_key", owner_app="clyde")
            assert phase(env, "harvest", stage="readback", mode="install").ok
        return env

    return build


def phase(env, name, **kw):
    return hookctx.run_phase(LinkCtx(env.rt), "clyde", name, **kw)


def configure(env):
    res = phase(env, "configure", mode="install")
    assert res.ok, res.message


def link(env):
    (res,) = [r for r in sync(LinkCtx(env.rt), {"provider": "plex"}).results if r.consumer == "clyde"]
    return res


def test_configure_writes_the_key_and_closes_the_webhook_with_clyde_stopped(clyde_env):
    env = clyde_env()
    configure(env)
    assert env.key("clyde", "torbox_key") == TORBOX
    assert env.clyde.conf["Debrid Provider"] == {"provider": "Torbox", "api_key": TORBOX}
    assert env.clyde.conf["Webhooks"]["token"] == env.key("clyde", "webhook_token") != ""
    assert env.calls == ["stop", "start"]
    configure(env)
    assert env.calls == ["stop", "start"]  # nothing differs: no second stop


def test_a_key_changed_in_clyde_is_kept(clyde_env):
    env = clyde_env()
    configure(env)
    env.clyde.set("Debrid Provider", api_key="fake-torbox-key-2")
    configure(env)
    assert env.clyde.conf["Debrid Provider"]["api_key"] == "fake-torbox-key-2"
    assert env.key("clyde", "torbox_key") == "fake-torbox-key-2"


def test_a_stopped_clyde_stays_stopped_and_a_failed_write_starts_it_again(clyde_env, monkeypatch):
    env = clyde_env()

    def broken(self, *a, **k):
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(hookctx.Files, "write", broken)
        assert not phase(env, "configure", mode="install").ok
    assert env.calls == ["stop", "start"]


@pytest.mark.parametrize("raw", ["", "{broken", "[]"])
def test_an_unreadable_config_is_never_replaced(clyde_env, raw):
    env = clyde_env()
    env.clyde.path.write_text(raw, encoding="utf-8")
    res = phase(env, "configure", mode="install")
    assert not res.ok and "config.json is missing or unreadable" in res.message
    assert env.clyde.path.read_text(encoding="utf-8") == raw and env.calls == []


def test_the_plex_link_writes_the_server_and_starts_the_program(clyde_env):
    env = clyde_env("plex")
    configure(env)
    env.calls.clear()
    assert link(env).status == "ok"
    conf = env.clyde.conf
    assert conf["Plex"]["url"] == "http://plex:32400" and conf["Plex"]["token"] == env.key("plex", "token")
    assert conf["Plex"]["mounted_file_location"] == "/mnt/virtual/clyde/__all__"  # the rest stays
    assert conf["Debug"]["auto_run_program"] is True and env.calls == ["stop", "start"]
    assert conf["Overseerr"] == {"url": "", "api_key": ""}  # with a Seerr key Clyde could delete requests
    env.clyde.set("Debug", auto_run_program=False)  # the operator stops the program
    assert link(env).status == "ok"
    assert env.clyde.conf["Debug"]["auto_run_program"] is False and env.calls == ["stop", "start"]


def test_unlink_takes_only_the_linked_server_out(clyde_env):
    env = clyde_env("plex")
    assert link(env).status == "ok"
    (row,) = [r for r in rows(env.rt) if r["consumer"] == "clyde"]
    assert unlink(LinkCtx(env.rt), row) is None
    assert (env.clyde.conf["Plex"]["url"], env.clyde.conf["Plex"]["token"]) == ("", "")
    assert env.clyde.conf["Debug"]["auto_run_program"] is False


def test_no_secret_reaches_the_activity_log(clyde_env):
    env = clyde_env("plex")
    configure(env)
    assert link(env).status == "ok"
    log = json.dumps([tuple(r) for r in env.rt.db.connection().execute("SELECT * FROM activity")], default=str)
    for secret in (TORBOX, env.key("clyde", "webhook_token"), env.key("plex", "token")):
        assert secret not in log
