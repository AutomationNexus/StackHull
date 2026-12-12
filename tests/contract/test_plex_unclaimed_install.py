"""An install whose Plex claim never goes through stops the unclaimed server; nothing else ever does.

A Plex that started without a valid claim token is an unclaimed server, and a failed install leaves its containers
running: whoever reaches the web port first could claim it with their own Plex account. The readback hook therefore
stops the container when it gives up on an install. A redeploy keeps the working server it has, and a stop that
fails still ends in the claim failure.
"""

from __future__ import annotations

from _links_helpers import LinkCtx

from stackhull.lifecycle import hookctx, records

PREFS = "Library/Application Support/Plex Media Server/Preferences.xml"
XML = '<?xml version="1.0" encoding="utf-8"?>\n<Preferences MachineIdentifier="m" PlexOnlineToken="{t}"/>\n'
EXPIRED = "claim token expired or rejected"


def phase(env, name, *args, **kw):
    return hookctx.run_phase(LinkCtx(env.rt), "plex", name, *args, **kw)


def put(env, token):
    path = env.dir("plex") / PREFS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(XML.format(t=token) if token is not None else "<Preferences/>", encoding="utf-8")


def running(env) -> bool:
    return bool(env.rt.docker.inspect_container("hull-plex")["State"]["Running"])


def first_install(env) -> None:
    """The app row the pilot installed becomes a first install: nothing is installed until the job finishes."""
    records.mark_removed(env.rt.db, "plex")


def test_an_install_whose_claim_never_lands_stops_the_unclaimed_server(pilot, fake_config_wait):
    env = pilot("plex")
    first_install(env)
    put(env, None)  # first boot wrote Preferences.xml, but no claim ever signed the server in
    assert running(env)
    res = phase(env, "harvest", stage="readback", mode="install")
    assert not res.ok and EXPIRED in res.message and "retry with a fresh token" in res.message
    assert "unclaimed server was stopped" in res.message
    assert fake_config_wait[0] >= 90  # it still waits out the whole claim window first
    assert not running(env)


def test_an_install_with_no_preferences_file_at_all_stops_it_too(pilot, fake_config_wait):
    env = pilot("plex")
    first_install(env)
    res = phase(env, "harvest", stage="readback", mode="install")
    assert not res.ok and EXPIRED in res.message
    assert not running(env)


def test_a_claimed_install_keeps_its_server_running(pilot, fake_config_wait):
    env = pilot("plex")
    first_install(env)
    put(env, "claimed-token")
    assert phase(env, "harvest", stage="readback", mode="install").ok
    assert env.key("plex", "token") == "claimed-token" and running(env)


def test_a_redeploy_that_finds_no_token_leaves_the_server_running(pilot, fake_config_wait):
    env = pilot("plex")
    put(env, None)
    res = phase(env, "harvest", stage="readback", mode="redeploy")
    assert not res.ok and EXPIRED in res.message and "stopped" not in res.message
    assert running(env)


def test_the_preseed_stage_never_stops_anything(pilot):
    env = pilot("plex")
    assert phase(env, "harvest", stage="preseed", mode="install").ok
    assert running(env)


def test_a_reinstall_of_an_installed_app_leaves_the_server_running(pilot, fake_config_wait):
    """A reinstall runs in install mode, but the row stays installed and the startup sweep would restart a
    stopped-but-wanted app, so the stop would not hold."""
    env = pilot("plex")  # installed, as a reinstall of an installed host is
    put(env, None)
    res = phase(env, "harvest", stage="readback", mode="install")
    assert not res.ok and EXPIRED in res.message and "stopped" not in res.message
    assert running(env)


def test_a_stop_that_fails_still_ends_in_the_claim_failure(pilot, fake_config_wait, monkeypatch):
    env = pilot("plex")
    first_install(env)

    def refuse(name, *args, **kw):
        raise RuntimeError("the daemon did not answer")

    monkeypatch.setattr(env.rt.docker, "stop_container", refuse)
    res = phase(env, "harvest", stage="readback", mode="install")
    assert not res.ok and EXPIRED in res.message and "stopped" not in res.message
    assert running(env)
