"""Plex's token readback, adopt and the custom-certificate renewal against the in-process fake."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from _links_helpers import LinkCtx

from stackhull.apps.manifest import load_manifest
from stackhull.apps.plex import hooks
from stackhull.core import activity
from stackhull.lifecycle import hookctx, records
from stackhull.lifecycle.hooks import CertInfo, V1App

BUNDLED = Path(__file__).parents[2] / "src" / "stackhull" / "apps"
PREFS = "Library/Application Support/Plex Media Server/Preferences.xml"
XML = '<?xml version="1.0" encoding="utf-8"?>\n<Preferences MachineIdentifier="m" PlexOnlineToken="{t}"/>\n'
PFX = "/ssl/v3/cert.pfx"


def phase(env, name, *args, **kw):
    return hookctx.run_phase(LinkCtx(env.rt), "plex", name, *args, **kw)


def put(env, token="disk-token"):
    path = env.dir("plex") / PREFS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(XML.format(t=token) if token is not None else "<Preferences/>", encoding="utf-8")


def cert(env):
    env.rt.secrets.set("certs.pfx_passphrase", "synthetic-pfx-pass", kind="password", owner_app="certs")
    return CertInfo("default", 3, {}, {"fullchain": "/ssl/v3/fullchain.pem", "privkey": "/ssl/v3/privkey.pem",
                                       "pfx": PFX}, "01", "2030-01-01T00:00:00Z", "certs.pfx_passphrase")


def started(env):
    return env.rt.docker.inspect_container("hull-plex")["State"]["StartedAt"]


def test_manifest_claim_is_one_shot_and_plex_provides_media_server():
    m = load_manifest(BUNDLED / "plex" / "app.yml")
    secrets = {s.name: s for s in m.secrets}
    assert secrets["claim"].one_shot and secrets["claim"].harvest == "none" and secrets["claim"].env == "PLEX_CLAIM"
    assert secrets["token"].harvest == "readback" and not secrets["token"].one_shot
    assert [str(p.capability) for p in m.provides] == ["media-server"] and m.own_login
    assert any("Media" in e for e in m.snapshot.exclude) and any("transcode" in e for e in m.snapshot.exclude)


def test_readback_stores_the_token_and_an_unclaimed_server_fails_with_the_expired_message(pilot):
    env = pilot("plex")
    res = phase(env, "harvest", stage="readback", mode="install")
    assert not res.ok and "claim token expired or rejected" in res.message
    put(env, token=None)
    assert not phase(env, "harvest", stage="readback", mode="install").ok
    put(env, "disk-token")
    assert phase(env, "harvest", stage="readback", mode="install").ok
    assert env.key("plex", "token") == "disk-token"


def test_readback_waits_for_the_claim_that_lands_after_the_health_probe(pilot, fake_config_wait, monkeypatch):
    """Gate run: the image writes ``PlexOnlineToken`` only after its first-boot server passed the probe."""
    from stackhull.links import formats

    env = pilot("plex")
    put(env, token=None)  # first boot: Preferences.xml exists, the claim has not gone through yet
    ticks = []

    def late_sleep(seconds):
        ticks.append(seconds)
        fake_config_wait[0] += seconds
        if len(ticks) == 3:
            put(env, "claimed-token")

    monkeypatch.setattr(formats, "_sleep", late_sleep)
    assert phase(env, "harvest", stage="readback", mode="install").ok
    assert len(ticks) == 3 and env.key("plex", "token") == "claimed-token"


def test_readback_gives_up_with_the_expired_message_after_the_claim_wait(pilot, fake_config_wait):
    env = pilot("plex")
    put(env, token=None)
    res = phase(env, "harvest", stage="readback", mode="install")
    assert not res.ok and "claim token expired or rejected" in res.message and fake_config_wait[0] >= 90


def test_adopt_takes_the_v1_token_or_leaves_a_checklist_note(pilot):
    env = pilot("plex")
    v1 = V1App("Plex", "", {}, "sha256:synthetic")
    res = phase(env, "adopt", v1, mode="adopt")
    assert res.ok and "claim" in str(res.value)
    put(env)
    assert phase(env, "adopt", v1, mode="adopt").ok and env.key("plex", "token") == "disk-token"


def test_renew_sets_the_versioned_pfx_path_once_and_really_restarts(pilot):
    env = pilot("plex")
    s = env.rt.settings
    env.rt.settings = s.model_copy(update={"edge": s.edge.model_copy(update={"domain": "example.com"})})
    before = started(env)
    res = phase(env, "on_cert_renew", cert(env), mode="reconcile", pfx="certs.pfx_passphrase")
    assert res.ok and res.value.restarted and res.value.started_at_before == before and started(env) != before
    assert env.plex.prefs["customCertificatePath"] == PFX and "current" not in PFX
    assert env.plex.prefs["customCertificateKey"] == "synthetic-pfx-pass"
    assert env.plex.prefs["customCertificateDomain"] == "plex.example.com" and len(env.plex.puts) == 1
    again = phase(env, "on_cert_renew", cert(env), mode="reconcile", pfx="certs.pfx_passphrase")  # nothing differs: no PUT, still restarted
    assert again.ok and len(env.plex.puts) == 1 and again.value.restarted


def test_renew_leaves_an_operator_stopped_plex_stopped(pilot):
    env = pilot("plex")
    env.rt.docker.stop_container("hull-plex")
    res = phase(env, "on_cert_renew", cert(env), mode="reconcile", pfx="certs.pfx_passphrase")
    assert res.ok and not res.value.restarted and not env.plex.puts and not env.plex.requests
    assert env.rt.docker.inspect_container("hull-plex")["State"]["Running"] is False


def test_the_passphrase_and_token_never_reach_the_log(pilot):
    env = pilot("plex")
    res = phase(env, "on_cert_renew", cert(env), mode="reconcile", pfx="certs.pfx_passphrase")
    assert "synthetic-pfx-pass" not in str(res) and env.key("plex", "token") not in str(res)


def test_preferences_survive_recreate_except_the_managed_claim_and_cert_fields(pilot):
    """``Preferences.xml`` lives on the ``/config`` bind, so a recreate reuses it and no hook
    rewrites it; only a cert renewal PUTs, and only the three ``customCertificate*`` ids the manager owns."""
    env = pilot("plex")
    put(env, "disk-token")
    env.plex.token = "disk-token"  # the server agrees with what its own boot wrote to the file
    path = env.dir("plex") / PREFS
    assert PREFS.startswith("Library/") and path.parent.name == "Plex Media Server"
    before = path.read_bytes()
    assert phase(env, "harvest", stage="readback", mode="install").ok
    assert phase(env, "adopt", V1App("Plex", "", {}, "sha256:synthetic"), mode="adopt").ok
    assert phase(env, "configure", mode="reconcile").ok
    assert path.read_bytes() == before  # read-only: the operator's preference file is never rewritten
    assert env.plex.puts == []

    env.plex.prefs.update({"FriendlyName": "Living Room", "TranscoderTempDirectory": "/transcode"})
    s = env.rt.settings
    env.rt.settings = s.model_copy(update={"edge": s.edge.model_copy(update={"domain": "example.com"})})
    res = phase(env, "on_cert_renew", cert(env), mode="reconcile", pfx="certs.pfx_passphrase")
    assert res.ok and len(env.plex.puts) == 1
    assert set(env.plex.puts[0]) == {"customCertificatePath", "customCertificateKey", "customCertificateDomain"}
    assert (env.plex.prefs["FriendlyName"], env.plex.prefs["TranscoderTempDirectory"]) == ("Living Room", "/transcode")
    assert path.read_bytes() == before  # the renewal goes through the API, never through the file


def test_configure_creates_the_movie_and_tv_libraries_on_a_plex_with_none(pilot):
    env = pilot("plex")
    res = phase(env, "configure", mode="reconcile")
    assert res.ok and res.writes == 2
    by = {c["name"]: c for c in env.plex.creates}
    assert by["Movies"] == {"name": "Movies", "type": "movie", "agent": "tv.plex.agents.movie",
                            "scanner": "Plex Movie", "language": "en-US", "location": "/homeserver/data/media/movies"}
    assert (by["TV Shows"]["type"], by["TV Shows"]["agent"], by["TV Shows"]["scanner"], by["TV Shows"]["location"]) == (
        "show", "tv.plex.agents.series", "Plex TV Series", "/homeserver/data/media/tvshows")
    again = phase(env, "configure", mode="reconcile")
    assert again.ok and again.writes == 0 and len(env.plex.creates) == 2


def test_configure_retries_a_create_the_fresh_claim_still_refuses(pilot, fake_config_wait):
    """Reads are served a little before writes right after the claim: a refused create is retried, not failed."""
    env = pilot("plex")
    env.plex.refused_creates = 2  # the next two section POSTs answer 403, as the signing-in server does
    res = phase(env, "configure", mode="reconcile")
    assert res.ok and res.writes == 4  # two refused attempts, then each library created
    assert sorted(c["name"] for c in env.plex.creates) == ["Movies", "TV Shows"]
    assert 0 < fake_config_wait[0] < hooks.SIGNIN_WAIT_S


def test_configure_gives_up_on_a_create_that_stays_refused(pilot, fake_config_wait):
    env = pilot("plex")
    env.plex.refused_creates = 10_000  # the sign-in window never ends for writes
    res = phase(env, "configure", mode="reconcile")
    assert not res.ok and "POST /library/sections (" in res.message and "answered 403" in res.message
    assert fake_config_wait[0] >= hooks.SIGNIN_WAIT_S and env.plex.creates == []


def test_configure_fails_at_once_on_a_hard_create_error(pilot, fake_config_wait):
    """Only the sign-in refusals are waited out: any other answer fails the create at once, without the wait."""
    env = pilot("plex")
    env.plex.create_error = 500
    res = phase(env, "configure", mode="reconcile")
    assert not res.ok and re.fullmatch(r"LinkFailed: POST /library/sections \((TV Shows|Movies)\) answered 500", res.message)
    assert fake_config_wait[0] == 0 and env.plex.creates == []


def test_configure_leaves_an_operators_existing_sections_alone(pilot):
    env = pilot("plex")
    env.plex.sections.append({"key": "1", "title": "Mine", "type": "movie"})
    res = phase(env, "configure", mode="reconcile")
    assert res.ok and res.writes == 0 and env.plex.creates == []


def test_configure_follows_media_libraries_and_is_a_no_op_before_the_claim(pilot):
    env = pilot("plex")
    s = env.rt.settings
    env.rt.settings = s.model_copy(update={"media": s.media.model_copy(update={"libraries": ["movies", "music"]})})
    assert phase(env, "configure", mode="reconcile").ok
    assert [c["name"] for c in env.plex.creates] == ["Movies"]  # music has no scanner mapping


def test_configure_without_a_token_does_nothing(pilot):
    env = pilot("plex")
    env.rt.secrets.delete("plex.token")
    res = phase(env, "configure", mode="reconcile")
    assert res.ok and env.plex.requests == [] and env.plex.creates == []


def _behind_vpn(env):
    """Plex behind a VPN on the domain: configure advertises the edge URL through a prefs PUT."""
    records.upsert_app(env.rt.db, "plex", options={"vpn": {"enabled": True, "mode": "shared"}}, exposure="domain",
                       auth_mode="sso")
    s = env.rt.settings
    env.rt.settings = s.model_copy(update={"edge": s.edge.model_copy(update={"domain": "example.com"})})
    env.plex.sections.append({"key": "1", "title": "Mine", "type": "movie"})  # libraries exist: only the prefs matter


def test_configure_retries_a_prefs_put_the_fresh_claim_still_refuses(pilot, fake_config_wait):
    env = pilot("plex")
    _behind_vpn(env)
    env.plex.refused_puts = 2
    res = phase(env, "configure", mode="reconcile")
    assert res.ok and env.plex.prefs["customConnections"] == "https://plex.example.com:443"
    assert len(env.plex.puts) == 1 and 0 < fake_config_wait[0] < hooks.SIGNIN_WAIT_S
    assert sum(1 for m, _ in env.plex.requests if m == "PUT") == 3  # two refused, then the write


def test_configure_gives_up_on_a_prefs_put_that_stays_refused(pilot, fake_config_wait):
    env = pilot("plex")
    _behind_vpn(env)
    env.plex.refused_puts = 10_000
    res = phase(env, "configure", mode="reconcile")
    assert res.ok and env.plex.puts == [] and fake_config_wait[0] >= hooks.SIGNIN_WAIT_S
    assert env.plex.prefs.get("customConnections") is None  # the next configure retries


def test_configure_does_not_retry_a_prefs_put_with_another_error(pilot, fake_config_wait):
    env = pilot("plex")
    _behind_vpn(env)
    env.plex.put_error = 500
    res = phase(env, "configure", mode="reconcile")
    assert res.ok and env.plex.puts == [] and fake_config_wait[0] == 0
    assert sum(1 for m, p in env.plex.requests if m == "PUT") == 1


def _virtual(env, setting="/mnt/virtual", mounted=True):
    """The setting, and whether the running container was rendered with the mount."""
    s = env.rt.settings
    env.rt.settings = s.model_copy(update={"paths": s.paths.model_copy(update={"virtual_root": setting})})
    mounts = [{"Type": "bind", "Source": "/mnt/virtual", "Destination": "/mnt/virtual", "RW": False}] if mounted else []
    env.rt.docker.containers["hull-plex"].inspect_extra = {"Mounts": mounts}


@pytest.fixture
def library(pilot):
    """A claimed Plex with libraries, with both library settings at their default (on)."""
    env = pilot("plex")
    env.plex.sections.append({"key": "1", "title": "Mine", "type": "movie"})
    env.plex.prefs.update({"autoEmptyTrash": True, "allowMediaDeletion": True, "FriendlyName": "Living Room"})
    return env


def _row(env):
    rows = activity.list_recent(env.rt.db, 1, action="hook.plex.library_protection", target="plex")
    return rows[0].detail if rows else None


def _protection(env):
    return {k: env.plex.prefs[k] for k in ("autoEmptyTrash", "allowMediaDeletion")}


OFF = {"autoEmptyTrash": "0", "allowMediaDeletion": "0"}
ON = {"autoEmptyTrash": "1", "allowMediaDeletion": "1"}


def test_configure_protects_the_library_while_plex_has_the_virtual_mount(library):
    env = library
    _virtual(env)
    assert phase(env, "configure", mode="reconcile").ok
    assert _protection(env) == OFF and env.plex.puts == [OFF] and env.plex.prefs["FriendlyName"] == "Living Room"
    assert json.loads((env.dir("plex") / hooks.LIBRARY_SAVED).read_text()) == ON
    assert _row(env)["ok"] is True
    again = phase(env, "configure", mode="reconcile")  # nothing differs: no write, and the saved values stay the operator's
    assert again.ok and again.writes == 0 and env.plex.puts == [OFF]
    assert json.loads((env.dir("plex") / hooks.LIBRARY_SAVED).read_text()) == ON


def test_configure_sets_a_protection_the_operator_switched_back(library):
    env = library
    _virtual(env)
    phase(env, "configure", mode="reconcile")
    env.plex.prefs["allowMediaDeletion"] = True
    assert phase(env, "configure", mode="reconcile").ok and _protection(env) == OFF
    assert json.loads((env.dir("plex") / hooks.LIBRARY_SAVED).read_text()) == ON


def test_the_operators_values_come_back_when_the_mount_goes(library):
    env = library
    env.plex.prefs["allowMediaDeletion"] = False  # already off: it must stay off afterwards
    _virtual(env)
    phase(env, "configure", mode="reconcile")
    _virtual(env, setting=None)  # the setting is gone, the container still has the mount: still protected
    phase(env, "configure", mode="reconcile")
    assert _protection(env) == {"autoEmptyTrash": "0", "allowMediaDeletion": False}
    _virtual(env, setting=None, mounted=False)
    assert phase(env, "configure", mode="reconcile").ok
    assert _protection(env) == {"autoEmptyTrash": "1", "allowMediaDeletion": False}
    assert not (env.dir("plex") / hooks.LIBRARY_SAVED).exists()
    done = len(env.plex.puts)
    assert phase(env, "configure", mode="reconcile").writes == 0 and len(env.plex.puts) == done


@pytest.mark.parametrize("setting", [None, "/mnt/virtual"])
def test_a_plex_without_the_mount_is_left_alone(library, setting):
    env = library
    _virtual(env, setting=setting, mounted=False)  # the setting alone: it reaches Plex with its next redeploy
    res = phase(env, "configure", mode="reconcile")
    assert res.ok and res.writes == 0 and _protection(env) == {"autoEmptyTrash": True, "allowMediaDeletion": True}
    assert not any(path.startswith("/:/prefs") for _, path in env.plex.requests) and _row(env) is None


def test_a_failed_protection_is_recorded_and_never_fails_the_deploy(library):
    env = library
    _virtual(env)
    env.plex.put_error = 500
    res = phase(env, "configure", mode="reconcile")
    assert res.ok and _row(env) == {"ok": False, "error": "PUT /:/prefs answered 500"}
    assert "PUT /:/prefs answered 500" in (env.dir("plex") / hooks.LIBRARY_FAILED).read_text()
    env.plex.put_error = 0
    assert phase(env, "configure", mode="reconcile").ok
    assert _protection(env) == OFF and _row(env)["ok"] is True
    assert not (env.dir("plex") / hooks.LIBRARY_FAILED).exists()


def test_a_protection_plex_did_not_take_is_a_failure(library, monkeypatch):
    env = library
    _virtual(env)
    handle = env.plex.handle

    def ignores_one(method, path, headers, body):
        got = handle(method, path, headers, body)
        env.plex.prefs["allowMediaDeletion"] = True
        return got

    monkeypatch.setattr(env.plex, "handle", ignores_one)
    assert phase(env, "configure", mode="reconcile").ok
    assert _row(env) == {"ok": False, "error": "Plex did not take allowMediaDeletion"}


def test_a_failing_library_create_does_not_skip_the_protection(pilot, fake_config_wait):
    env = pilot("plex")
    _virtual(env)
    env.plex.create_error = 500
    assert not phase(env, "configure", mode="reconcile").ok
    assert _protection(env) == OFF


def test_an_update_that_brings_the_mount_sets_the_protection_too(library):
    """``configure`` does not run at an update, but the update renders the settings of today."""
    env = library
    assert phase(env, "post_update", {}, mode="update").ok and env.plex.requests == []
    _virtual(env)
    assert phase(env, "post_update", {}, mode="update").ok and _protection(env) == OFF
    env.rt.secrets.delete("plex.token")
    done = len(env.plex.requests)
    assert phase(env, "post_update", {}, mode="update").ok and len(env.plex.requests) == done


def test_an_update_waits_out_a_plex_that_is_still_signing_in(library, fake_config_wait):
    """``/identity`` is healthy before Plex accepts the token; one refused read must not leave deletion on."""
    env = library
    _virtual(env)
    env.plex.refused_gets = 2
    assert phase(env, "post_update", {}, mode="update").ok
    assert _protection(env) == OFF and _row(env)["ok"] is True
    assert 0 < fake_config_wait[0] < hooks.SIGNIN_WAIT_S


def test_a_failing_section_list_does_not_skip_the_protection(library):
    env = library
    _virtual(env)
    env.plex.sections_error = 503
    assert not phase(env, "configure", mode="reconcile").ok
    assert _protection(env) == OFF
