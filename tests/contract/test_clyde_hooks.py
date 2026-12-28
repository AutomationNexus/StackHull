"""Clyde's TorBox key, webhook token and Plex server in ``config.json``, always written with Clyde stopped."""

from __future__ import annotations

import json
from urllib.parse import urlsplit

import pytest
from _links_helpers import LinkCtx, rows
from fakes.clyde import FakeClyde

from stackhull.apps import checklist
from stackhull.apps.registry import Registry
from stackhull.core import naming
from stackhull.lifecycle import hookctx
from stackhull.links.reconcile import sync, unlink

TORBOX = "fake-torbox-key-1"
TVDB, TMDB = "fake-tvdb-key-1", "fake-tmdb-key-1"


@pytest.fixture
def clyde_env(pilot, monkeypatch):
    def build(*apps, key=TORBOX):
        env = pilot("clyde", *apps)
        for name in ("tvdb_input", "tvdb_key", "tmdb_input", "tmdb_key"):  # the pilot fills in every secret
            env.rt.secrets.delete(f"clyde.{name}")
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
            env.calls.clear()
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


def enter(env, **keys):
    """Run the install's readback with these inputs, then drop them as the install does."""
    for name, value in keys.items():
        env.rt.secrets.set(f"clyde.{name}_input", value, kind="api_key", owner_app="clyde")
    res = phase(env, "harvest", stage="readback", mode="install")
    for name in keys:
        env.rt.secrets.delete(f"clyde.{name}_input")
    assert res.ok, res.message


def metadata(env):
    return env.clyde.conf["TVDB"]["api_key"], env.clyde.conf["TMDB"]["api_key"]


def open_steps(env):
    return [i["id"] for i in checklist.items(env.rt, Registry.load().get("clyde"))]


def test_the_metadata_keys_entered_at_an_install_are_written_in_one_restart(clyde_env):
    env = clyde_env(key=None)
    assert "metadata" in open_steps(env)
    enter(env, torbox=TORBOX, tvdb=f" {TVDB} ", tmdb=TMDB)
    assert metadata(env) == (TVDB, TMDB) and env.clyde.conf["Debrid Provider"]["api_key"] == TORBOX
    assert (env.key("clyde", "tvdb_key"), env.key("clyde", "tmdb_key")) == (TVDB, TMDB)
    assert env.calls == ["stop", "start"] and "metadata" not in open_steps(env)
    configure(env)
    env.calls.clear()
    configure(env)
    assert metadata(env) == (TVDB, TMDB) and env.calls == []  # nothing differs: no restart


@pytest.mark.parametrize("mode", ["install", "redeploy", "update", "restore", "reconcile"])
def test_without_metadata_keys_every_run_passes_and_the_step_stays_open(clyde_env, mode):
    env = clyde_env()
    conf = env.clyde.conf
    for section in ("TVDB", "TMDB", "Trakt"):
        del conf[section]
    env.clyde.path.write_text(json.dumps(conf), encoding="utf-8")
    assert phase(env, "harvest", stage="readback", mode=mode).ok and phase(env, "configure", mode=mode).ok
    assert not {"TVDB", "TMDB"} & set(env.clyde.conf) and "metadata" in open_steps(env)


@pytest.mark.parametrize("mode", ["install", "redeploy", "restore"])
def test_metadata_keys_set_in_clyde_are_kept_and_close_the_step(clyde_env, mode):
    env = clyde_env()
    enter(env, tvdb=TVDB, tmdb=TMDB)
    env.clyde.set("TVDB", api_key="fake-tvdb-key-2")
    env.clyde.set("TMDB", api_key="fake-tmdb-key-2")
    assert phase(env, "configure", mode=mode).ok
    assert metadata(env) == ("fake-tvdb-key-2", "fake-tmdb-key-2")
    assert (env.key("clyde", "tvdb_key"), env.key("clyde", "tmdb_key")) == metadata(env)
    assert "metadata" not in open_steps(env)


@pytest.mark.parametrize(("mode", "trakt"), [("redeploy", ""), ("update", ""), ("restore", "fake-trakt-id")])
def test_a_tvdb_key_emptied_in_clyde_to_use_trakt_stays_empty(clyde_env, mode, trakt):
    env = clyde_env()
    enter(env, tvdb=TVDB)
    env.clyde.set("TVDB", api_key="")
    env.clyde.set("Trakt", client_id=trakt)
    assert phase(env, "configure", mode=mode).ok
    assert metadata(env) == ("", "")


@pytest.mark.parametrize(("trakt", "tvdb"), [("", TVDB), ("fake-trakt-id", "")])
def test_a_reinstall_gives_a_new_clyde_the_kept_keys_unless_it_uses_trakt(clyde_env, trakt, tvdb):
    env = clyde_env()
    enter(env, tvdb=TVDB, tmdb=TMDB)
    env.clyde.set("TVDB", api_key="")
    env.clyde.set("TMDB", api_key="")
    env.clyde.set("Trakt", client_id=trakt)
    configure(env)
    assert metadata(env) == (tvdb, TMDB)


def test_a_restored_backup_without_keys_gets_the_stored_ones_back(clyde_env):
    env = clyde_env()
    configure(env)
    keyless = env.clyde.path.read_text(encoding="utf-8")
    enter(env, tvdb=TVDB, tmdb=TMDB)
    env.clyde.path.write_text(keyless, encoding="utf-8")
    assert "metadata" not in open_steps(env)  # nothing would tell the operator that the key is missing
    env.calls.clear()
    assert phase(env, "configure", mode="restore").ok
    assert metadata(env) == (TVDB, TMDB) and env.calls == ["stop", "start"]


def test_health_and_both_waits_ask_for_the_login_page_that_exists(clyde_env):
    env = clyde_env()  # runs harvest, which restarts Clyde and waits
    configure(env)
    health = Registry.load().get("clyde").health.http
    assert env.clyde.asked == [("GET", health.path)] * 2
    assert env.clyde.handle("GET", health.path, {}, None)[0] in health.expect


def test_the_login_check_asks_a_page_that_exists_and_needs_a_session(clyde_env):
    check = Registry.load().get("clyde").login_check
    assert clyde_env().clyde.handle("GET", check.path, {}, None)[0] == 401 and list(check.expect) == [401]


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
    env.rt.docker.stop_container("hull-clyde")
    env.calls.clear()
    configure(env)
    assert env.calls == [] and env.clyde.conf["Debrid Provider"]["api_key"] == TORBOX  # written, never started


def test_clyde_starts_again_when_the_hook_runs_out_of_time(clyde_env, monkeypatch):
    env = clyde_env(key=None)
    monkeypatch.setattr(hookctx.HookContext, "live", _expires_after_stop(env, hookctx.HookContext.live))
    assert not phase(env, "configure", mode="install").ok
    assert env.calls == ["stop", "start"]


def _expires_after_stop(env, live):
    def check(self):
        if "stop" in env.calls:
            raise TimeoutError("the hook ran out of time")
        return live(self)

    return check


def test_a_key_entered_at_an_install_replaces_the_one_in_a_kept_config(clyde_env):
    env = clyde_env(key=None)
    env.clyde.set("Debrid Provider", api_key="fake-old-key")
    env.rt.secrets.set("clyde.torbox_input", TORBOX, kind="api_key", owner_app="clyde")
    assert phase(env, "harvest", stage="readback", mode="install").ok
    env.rt.secrets.delete("clyde.torbox_input")  # what the install does next
    configure(env)
    assert env.clyde.conf["Debrid Provider"]["api_key"] == env.key("clyde", "torbox_key") == TORBOX


def test_a_restored_older_config_gets_the_stored_key_back(clyde_env):
    env = clyde_env()
    configure(env)
    env.clyde.set("Debrid Provider", api_key="fake-old-key")
    assert phase(env, "configure", mode="restore").ok
    assert env.clyde.conf["Debrid Provider"]["api_key"] == env.key("clyde", "torbox_key") == TORBOX


def test_plex_is_chosen_over_jellyfin(clyde_env):
    env = clyde_env("jellyfin", "plex")
    (res,) = [r for r in sync(LinkCtx(env.rt), {"consumer": "clyde"}).results]
    assert (res.provider, res.status) == ("plex", "ok")


def test_jellyfin_alone_gets_a_note(clyde_env):
    alone = clyde_env("jellyfin")
    assert hookctx.run_phase(LinkCtx(alone.rt), "jellyfin", "harvest", stage="readback", mode="install").ok
    (res,) = [r for r in sync(LinkCtx(alone.rt), {"consumer": "clyde"}).results]
    assert (res.provider, res.status) == ("jellyfin", "checklist") and alone.clyde.conf["Plex"]["url"] == ""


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
    enter(env, tvdb=TVDB, tmdb=TMDB)
    configure(env)
    assert link(env).status == "ok"
    log = json.dumps([tuple(r) for r in env.rt.db.connection().execute("SELECT * FROM activity")], default=str)
    for secret in (TORBOX, TVDB, TMDB, env.key("clyde", "webhook_token"), env.key("plex", "token")):
        assert secret not in log


def switch_library(env, on):
    paths = env.rt.settings.paths
    update = {"virtual_root": "/mnt/virtual", "virtual_library": on}
    object.__setattr__(env.rt.settings, "paths", paths.model_copy(update=update))


@pytest.mark.parametrize("run", [configure, link])
def test_the_virtual_library_stops_clyde_from_looking_in_plex_and_gives_the_old_value_back(clyde_env, run):
    env = clyde_env("plex")
    configure(env)
    link(env)
    env.clyde.set("Plex", disable_plex_library_checks=False)
    env.calls.clear()
    switch_library(env, True)
    run(env)
    assert env.clyde.conf["Plex"]["disable_plex_library_checks"] is True and env.calls == ["stop", "start"]
    marker = env.clyde.path.with_name(naming.CLYDE_CHECKS_SAVED)
    assert json.loads(marker.read_text(encoding="utf-8")) == {"disable_plex_library_checks": False}
    run(env)
    assert env.calls == ["stop", "start"]  # nothing differs: no second restart
    switch_library(env, False)
    run(env)
    assert env.clyde.conf["Plex"]["disable_plex_library_checks"] is False and not marker.exists()
    assert env.calls == ["stop", "start"] * 2
    run(env)
    assert env.calls == ["stop", "start"] * 2


def test_a_value_the_operator_set_himself_is_never_taken_for_ours(clyde_env):
    env = clyde_env("plex")
    configure(env)
    env.clyde.set("Plex", disable_plex_library_checks=True)
    env.calls.clear()
    for on in (True, False):
        switch_library(env, on)
        configure(env)
        assert env.clyde.conf["Plex"]["disable_plex_library_checks"] is True and env.calls == []
    assert not env.clyde.path.with_name(naming.CLYDE_CHECKS_SAVED).exists()


def test_without_the_virtual_library_the_setting_is_not_touched(clyde_env):
    env = clyde_env("plex")
    configure(env)
    assert link(env).status == "ok"
    assert "disable_plex_library_checks" not in env.clyde.conf["Plex"]
