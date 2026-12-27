"""Seerr's key readback, the ``checklist`` wait before its first sign-in and the Sonarr/Radarr servers."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

from _links_helpers import LinkCtx, rows
from asserts import assert_literal_secret
from fakes.clyde import FakeClyde
from fakes.mycelium import FakeMycelium
from goldens_util import golden

from stackhull.apps.manifest import load_manifest
from stackhull.lifecycle import hookctx
from stackhull.links.reconcile import _switch_job, sync, unlink

BUNDLED = Path(__file__).parents[2] / "src" / "stackhull" / "apps"
APPS = ("seerr", "plex", "sonarr", "radarr")


class _Mine:
    """Only seerr's own links: the arrs' links to plex are another app's concern."""

    def __init__(self, report):
        self.results = [r for r in report.results if r.consumer == "seerr"]
        self.writes_total = sum(r.writes for r in self.results)


def run(env):
    return _Mine(sync(LinkCtx(env.rt)))


def by_cap(report):
    return {r.capability: r for r in report.results}


def settings(env, key="disk-key"):
    path = env.dir("seerr") / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"main": {"apiKey": key}}), encoding="utf-8")


def test_manifest_shape():
    m = load_manifest(BUNDLED / "seerr" / "app.yml")
    assert m.own_login and m.auth.allowed == ("app",) and m.snapshot.sqlite == ("config/db/db.sqlite3",)
    assert [c.id for c in m.checklist] == ["plex-signin"]
    assert {str(c.capability) for c in m.consumes} == {"media-server", "arr:tv", "arr:movies", "request-sink"}
    # Seerr reads its server from the Plex sign-in, so Plex is the provider it is given when both exist
    media = next(c for c in m.consumes if str(c.capability) == "media-server")
    assert media.prefer == ("plex",)
    assert "Jellyfin" in m.checklist[0].title  # the operator's manual path to Jellyfin is in the wording


def test_the_checklist_does_not_lock_a_jellyfin_or_emby_operator_to_plex():
    title = load_manifest(BUNDLED / "seerr" / "app.yml").checklist[0].title
    assert "sign in with Plex" not in title
    assert all(name in title for name in ("Plex", "Jellyfin", "Emby"))


def test_the_health_probe_avoids_the_status_path_that_waits_on_a_github_lookup():
    probe = load_manifest(BUNDLED / "seerr" / "app.yml").health.http
    assert probe.path == "/api/v1/settings/public" and probe.expect == (200,)


def test_readback_stores_the_api_key_and_a_missing_file_fails(pilot):
    env = pilot("seerr")
    res = hookctx.run_phase(LinkCtx(env.rt), "seerr", "harvest", stage="readback", mode="install")
    assert not res.ok
    settings(env)
    assert hookctx.run_phase(LinkCtx(env.rt), "seerr", "harvest", stage="readback", mode="install").ok
    assert env.key("seerr", "api_key") == "disk-key"


def test_every_link_waits_on_the_plex_signin_before_initialized(pilot):
    env = pilot(*APPS)
    report = run(env)
    assert {r.status for r in report.results} == {"checklist"} and len(report.results) == 3
    assert report.writes_total == 0 and env.seerr.writes == 0
    assert all(r.error is None or "plex-signin" in r.error for r in report.results)


def test_a_ticked_plex_signin_on_an_uninitialized_seerr_still_waits(pilot):
    # seerr can verify the step (settings/public initialized), so the operator's tick never overrides it
    from stackhull.apps import checklist
    from stackhull.core import activity

    env = pilot(*APPS)
    activity.record(env.rt.db, actor="operator", action=checklist.DONE, target=checklist.target("seerr", "plex-signin"),
                    detail=None)  # fmt: skip
    assert checklist.is_done(env.rt, "seerr", "plex-signin")
    report = run(env)
    assert {r.status for r in report.results} == {"checklist"} and env.seerr.writes == 0


def test_after_initialized_the_arrs_are_created_and_media_server_writes_nothing(pilot):
    env = pilot(*APPS)
    env.seerr.initialized = True
    report = by_cap(run(env))
    assert {r.status for r in report.values()} == {"ok"}
    assert env.seerr.names("sonarr") == ["Sonarr (HULL)"] and env.seerr.names("radarr") == ["Radarr (HULL)"]
    tv = next(iter(env.seerr.servers["sonarr"].values()))
    assert (tv["hostname"], tv["port"], tv["activeProfileId"], tv["activeProfileName"]) == ("sonarr", 8989, 4, "HD-1080p")
    assert tv["activeDirectory"] == "/homeserver/data/media/tv" and tv["isDefault"] is True and tv["useSsl"] is False
    assert_literal_secret(tv["apiKey"])
    assert tv["apiKey"] == env.key("sonarr", "api_key")
    assert "Plex" not in str(env.seerr.requests) and report["media-server"].writes == 0
    golden("seerr_sonarr_post", {**tv, "apiKey": "<apiKey>", "id": "<id>"})


def test_second_sync_writes_nothing(pilot):
    env = pilot(*APPS)
    env.seerr.initialized = True
    run(env)
    before = env.seerr.writes
    assert run(env).writes_total == 0 and env.seerr.writes == before


def test_an_existing_default_is_never_stolen_and_operator_servers_are_untouched(pilot):
    env = pilot("seerr", "sonarr")
    env.seerr.initialized = True
    theirs = env.seerr.add("sonarr", "My Sonarr", isDefault=True)
    snapshot = json.dumps(theirs, sort_keys=True)
    assert run(env).results[0].status == "ok"
    ours = next(e for e in env.seerr.servers["sonarr"].values() if e["name"] == "Sonarr (HULL)")
    assert ours["isDefault"] is False
    assert json.dumps(env.seerr.servers["sonarr"][theirs["id"]], sort_keys=True) == snapshot


def test_a_rotated_provider_key_updates_only_our_entry(pilot):
    env = pilot("seerr", "sonarr")
    env.seerr.initialized = True
    theirs = env.seerr.add("sonarr", "My Sonarr")
    run(env)
    env.rt.secrets.set("sonarr.api_key", "rotated-key", kind="api_key", owner_app="sonarr")
    env.sonarr.key = "rotated-key"
    assert run(env).results[0].status == "ok"
    ours = next(e for e in env.seerr.servers["sonarr"].values() if e["name"] == "Sonarr (HULL)")
    assert ours["apiKey"] == "rotated-key" and env.seerr.servers["sonarr"][theirs["id"]]["apiKey"] == "theirs"


def test_an_adopted_entry_keeps_its_id_default_and_profile_when_its_connection_drifts(pilot):
    """The PUT never sends ``id`` (Seerr refuses it) and keeps the operator's own fields."""
    env = pilot("seerr", "sonarr")
    env.seerr.initialized = True
    run(env)
    ours = next(e for e in env.seerr.servers["sonarr"].values() if e["name"] == "Sonarr (HULL)")
    ours.update(hostname="stale", isDefault=True, activeProfileId=64, syncEnabled=True)
    assert run(env).results[0].status == "ok"
    after = env.seerr.servers["sonarr"][ours["id"]]
    assert after["hostname"] == "sonarr" and after["id"] == ours["id"] and len(env.seerr.servers["sonarr"]) == 1
    assert (after["isDefault"], after["activeProfileId"], after["syncEnabled"]) == (True, 64, True)


def test_unlink_deletes_only_the_managed_server(pilot):
    env = pilot("seerr", "sonarr")
    env.seerr.initialized = True
    env.seerr.add("sonarr", "My Sonarr")
    run(env)
    refs = [r for r in __import__("stackhull.links.reconcile", fromlist=["x"])._rows(env.rt)]
    assert len(refs) == 1
    from stackhull.lifecycle.hooks import LinkInfo, ManagedRef

    managed = ManagedRef("sonarr", str(next(i for i, e in env.seerr.servers["sonarr"].items() if e["name"].endswith("(HULL)"))), "Sonarr (HULL)")
    res = hookctx.run_phase(LinkCtx(env.rt), "seerr", "unlink_arr_tv", mode="reconcile", provider="sonarr",
                            link=LinkInfo("arr:tv", "auto", (managed,)))  # fmt: skip
    assert res.ok and env.seerr.names("sonarr") == ["My Sonarr"]


def test_readback_waits_for_a_settings_file_the_app_writes_a_little_late(pilot, monkeypatch, fake_config_wait):
    """The file appears after the health probe passes; the wait is on the fake clock."""
    from stackhull.links import formats

    env = pilot("seerr")
    ticks = []

    def late_sleep(seconds):
        ticks.append(seconds)
        fake_config_wait[0] += seconds
        if len(ticks) == 3:
            settings(env, "late-key")

    monkeypatch.setattr(formats, "_sleep", late_sleep)
    assert hookctx.run_phase(LinkCtx(env.rt), "seerr", "harvest", stage="readback", mode="install").ok
    assert len(ticks) == 3 and env.key("seerr", "api_key") == "late-key"


def test_readback_still_fails_with_the_old_message_after_the_bounded_wait(pilot, fake_config_wait):
    env = pilot("seerr")
    res = hookctx.run_phase(LinkCtx(env.rt), "seerr", "harvest", stage="readback", mode="install")
    assert not res.ok and "settings.json is not there yet" in str(res.error) and fake_config_wait[0] >= 60


# -- the request-sink (Clyde) webhook --------------------------------------------------------------
SINK_URL = "http://clyde:5000/webhook"


def sink(env):
    return by_cap(run(env))["request-sink"]


def sink_env(pilot, monkeypatch):
    env = pilot("seerr", "clyde")
    clyde, others = FakeClyde(env.dir("clyde")), hookctx._transport

    def transport(method, url, headers, body, timeout):
        u = urlsplit(url)
        return clyde.handle(method, u.path, headers, body) if u.hostname == "clyde" else others(method, url, headers, body, timeout)

    monkeypatch.setattr(hookctx, "_transport", transport)
    env.rt.secrets.set("clyde.webhook_token", "fake-webhook-token", kind="token", owner_app="clyde")
    env.seerr.initialized = True
    return env


def test_only_approved_requests_go_to_clyde_with_its_key_and_no_personal_data(pilot, monkeypatch):
    env = sink_env(pilot, monkeypatch)
    assert sink(env).status == "ok"
    hook, options = env.seerr.webhook, env.seerr.webhook["options"]
    assert (hook["enabled"], hook["types"], hook["embedPoster"]) == (True, 4 + 128, True)
    assert options["webhookUrl"] == SINK_URL
    assert options["customHeaders"] == [{"key": "X-Api-Key", "value": "fake-webhook-token"}]
    payload = json.loads(options["jsonPayload"])
    assert payload["{{media}}"]["tmdbId"] == "{{media_tmdbid}}" and payload["{{extra}}"] == []  # extra: the seasons
    assert not any(word in options["jsonPayload"].lower() for word in ("email", "username", "avatar"))
    writes = env.seerr.writes
    assert sink(env).status == "ok" and env.seerr.writes == writes  # nothing differs: no second write


def test_a_changed_webhook_token_is_written_again(pilot, monkeypatch):
    env = sink_env(pilot, monkeypatch)
    sink(env)
    env.rt.secrets.set("clyde.webhook_token", "fake-webhook-token-2", kind="token", owner_app="clyde")
    assert sink(env).status == "ok"
    assert env.seerr.webhook["options"]["customHeaders"][0]["value"] == "fake-webhook-token-2"


def test_the_webhook_waits_for_seerrs_setup(pilot, monkeypatch):
    env = sink_env(pilot, monkeypatch)
    env.seerr.initialized = False
    assert sink(env).status == "checklist" and env.seerr.writes == 0


def test_an_operators_webhook_is_a_conflict_that_does_not_show_its_address(pilot, monkeypatch):
    env = sink_env(pilot, monkeypatch)
    env.seerr.webhook["options"]["webhookUrl"] = "https://hooks.example.com/fake-secret-path"
    res = sink(env)
    assert res.status == "conflict" and env.seerr.writes == 0
    assert "fake-secret-path" not in str(res)


def test_unlink_empties_only_a_webhook_that_still_names_clyde(pilot, monkeypatch):
    env = sink_env(pilot, monkeypatch)
    sink(env)
    (row,) = [r for r in rows(env.rt) if r["capability"] == "request-sink"]
    assert unlink(LinkCtx(env.rt), row) is None
    options = env.seerr.webhook["options"]
    assert (env.seerr.webhook["enabled"], options["webhookUrl"], options["customHeaders"]) == (False, "", [])


def test_unlink_leaves_a_webhook_the_operator_moved(pilot, monkeypatch):
    env = sink_env(pilot, monkeypatch)
    sink(env)
    env.seerr.webhook["options"]["webhookUrl"] = "https://hooks.example.com/x"
    writes = env.seerr.writes
    (row,) = [r for r in rows(env.rt) if r["capability"] == "request-sink"]
    assert unlink(LinkCtx(env.rt), row) is None and env.seerr.writes == writes


# -- the request-sink webhook to Mycelium ----------------------------------------------------------
MYCELIUM_URL = "http://mycelium:8088/webhook"


def mycelium_env(pilot, monkeypatch, *more):
    env = pilot("seerr", "mycelium", *more)
    env.app, others = FakeMycelium(env.dir("mycelium")), hookctx._transport
    fakes = {"mycelium": env.app, **{app: FakeClyde(env.dir(app)) for app in more}}

    def transport(method, url, headers, body, timeout):
        u = urlsplit(url)
        fake = fakes.get(u.hostname)
        return fake.handle(method, u.path, headers, body) if fake else others(method, url, headers, body, timeout)

    monkeypatch.setattr(hookctx, "_transport", transport)
    env.seerr.initialized = True
    return env


def send(env, kind, media, extra=()):
    """Send what Seerr's webhook agent makes of the stored template; return Mycelium's status."""
    options = env.seerr.webhook["options"]
    values = {"notification_type": kind, "subject": "A title", "request_id": "7",
              **{f"media_{k}": str(v or "") for k, v in media.items()}}  # fmt: skip

    def fill(node):
        if isinstance(node, dict):
            return {k.strip("{}"): list(extra) if k == "{{extra}}" else fill(v) for k, v in node.items()}
        return values[node.strip("{}")]

    headers = {h["key"]: h["value"] for h in options["customHeaders"]}
    body = json.dumps(fill(json.loads(options["jsonPayload"]))).encode()
    return env.app.handle("POST", urlsplit(options["webhookUrl"]).path, headers, body)[0]


def test_approved_requests_go_to_mycelium_with_its_secret(pilot, monkeypatch):
    env = mycelium_env(pilot, monkeypatch)
    assert sink(env).status == "ok"
    hook, options = env.seerr.webhook, env.seerr.webhook["options"]
    assert (hook["enabled"], hook["types"], options["webhookUrl"]) == (True, 4 + 128, MYCELIUM_URL)  # 2, pending, is not in it
    assert options["customHeaders"] == [{"key": "X-Webhook-Secret", "value": env.key("mycelium", "webhook_secret")}]
    assert not any(word in options["jsonPayload"].lower() for word in ("email", "username", "avatar"))
    assert env.seerr.key not in json.dumps(options) and "SEERR_API_KEY" not in env.app.settings
    writes = env.seerr.writes
    assert sink(env).status == "ok" and env.seerr.writes == writes


def test_mycelium_reads_the_title_and_the_seasons_from_seerrs_message(pilot, monkeypatch):
    env = mycelium_env(pilot, monkeypatch)
    sink(env)
    known = {"tmdbid": 1, "tvdbid": 2, "imdbid": "tt0000001"}
    seasons = [{"name": "Requested Seasons", "value": "2, 3"}]
    assert send(env, "MEDIA_APPROVED", {**known, "type": "tv"}, seasons) == 202
    assert send(env, "MEDIA_AUTO_APPROVED", {**known, "type": "movie"}) == 202
    assert env.app.requests == [("series", "tt0000001", [2, 3]), ("movie", "tt0000001", [])]
    # Seerr has no IMDb id of a title that is new to it, and Mycelium then needs Seerr's address and key (docs/apps.md)
    assert send(env, "MEDIA_APPROVED", {**known, "imdbid": None, "type": "movie"}) == 400


def test_a_changed_secret_of_mycelium_is_written_again(pilot, monkeypatch):
    env = mycelium_env(pilot, monkeypatch)
    sink(env)
    env.app.set(WEBHOOK_SECRET_AUTO="fake-webhook-secret-2")  # an emptied data folder gets a new one
    assert sink(env).status == "ok"
    assert env.seerr.webhook["options"]["customHeaders"][0]["value"] == "fake-webhook-secret-2"


def test_a_webhook_that_sends_elsewhere_or_to_clyde_is_a_conflict_for_mycelium(pilot, monkeypatch):
    env = mycelium_env(pilot, monkeypatch)
    for other in ("https://hooks.example.com/fake-secret-path", SINK_URL):
        env.seerr.webhook["options"]["webhookUrl"] = other
        res = sink(env)
        assert res.status == "conflict" and env.seerr.writes == 0 and other not in str(res)


def test_with_both_installed_clyde_keeps_the_webhook_until_the_operator_switches(pilot, monkeypatch):
    env = mycelium_env(pilot, monkeypatch, "clyde")
    assert sink(env).status == "ok" and env.seerr.webhook["options"]["webhookUrl"] == SINK_URL
    monkeypatch.setattr("stackhull.links.reconcile._reapply", lambda *a: None)  # the networks: not part of this
    _switch_job(LinkCtx(env.rt), {"consumer": "seerr", "capability": "request-sink", "provider": "mycelium"})
    options = env.seerr.webhook["options"]
    assert options["webhookUrl"] == MYCELIUM_URL and [h["key"] for h in options["customHeaders"]] == ["X-Webhook-Secret"]
    assert [r["provider"] for r in rows(env.rt) if r["capability"] == "request-sink"] == ["mycelium"]


def test_unlink_empties_only_a_webhook_that_still_names_mycelium(pilot, monkeypatch):
    env = mycelium_env(pilot, monkeypatch)
    sink(env)
    (row,) = [r for r in rows(env.rt) if r["capability"] == "request-sink"]
    env.seerr.webhook["options"]["webhookUrl"], writes = SINK_URL, env.seerr.writes
    assert unlink(LinkCtx(env.rt), row) is None and env.seerr.writes == writes
    env.seerr.webhook["options"]["webhookUrl"] = MYCELIUM_URL
    assert unlink(LinkCtx(env.rt), row) is None
    options = env.seerr.webhook["options"]
    assert (env.seerr.webhook["enabled"], options["webhookUrl"], options["customHeaders"]) == (False, "", [])
