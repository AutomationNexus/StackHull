"""Mycelium's first account, its two keys and the language choice, all through its own API."""

from __future__ import annotations

from urllib.parse import urlsplit

import pytest
from _links_helpers import LinkCtx
from fakes.mycelium import WEBHOOK_SECRET, FakeMycelium

from stackhull.lifecycle import hookctx

TORBOX, TMDB = "fake-torbox-key-1", "fake-tmdb-key-1"


@pytest.fixture
def box(pilot, monkeypatch):
    env = pilot("mycelium")
    env.app = FakeMycelium(env.dir("mycelium"))

    def transport(method, url, headers, body, timeout):
        u = urlsplit(url)
        assert u.hostname == "mycelium"
        return env.app.handle(method, u.path + (f"?{u.query}" if u.query else ""), headers, body)

    monkeypatch.setattr(hookctx, "_transport", transport)
    for name in ("torbox_key", "tmdb_key"):
        env.rt.secrets.delete(f"mycelium.{name}")  # a first install has none
    enter(env, torbox_input=TORBOX, tmdb_input=TMDB)
    return env


def enter(env, **keys):
    for name, value in keys.items():
        env.rt.secrets.set(f"mycelium.{name}", value, kind="api_key", owner_app="mycelium")


def phase(env, name, mode="redeploy", **kw):
    ctx = LinkCtx(env.rt)
    res = hookctx.run_phase(ctx, "mycelium", name, mode=mode, **kw)
    env.ctx = ctx
    return res


def install(env):
    res = phase(env, "harvest", mode="install", stage="readback")
    assert res.ok, res.message
    for name in ("torbox_input", "tmdb_input"):
        env.rt.secrets.delete(f"mycelium.{name}")  # what the install does next
    res = phase(env, "configure", mode="install")
    assert res.ok, res.message
    env.app.calls.clear()


def configure(env, mode="redeploy"):
    env.app.calls.clear()
    res = phase(env, "configure", mode)
    assert res.ok, res.message


def test_an_install_closes_the_setup_page_and_hands_over_both_keys(box):
    assert phase(box, "login_check").value == "off"  # anybody could make the first account
    install(box)
    assert box.app.users == {"admin": box.key("mycelium", "admin_password")}
    assert (box.app.settings["TORBOX_API_KEY"], box.app.settings["TMDB_API_KEY"]) == (TORBOX, TMDB)
    assert (box.key("mycelium", "torbox_key"), box.key("mycelium", "tmdb_key")) == (TORBOX, TMDB)
    assert phase(box, "login_check").value == "on"


def test_a_second_run_writes_nothing_and_does_not_sign_in(box):
    install(box)
    assert phase(box, "harvest", stage="readback").ok
    configure(box)
    assert box.app.posts() == []


def test_a_foreign_account_fails_the_install_and_nothing_is_written(box):
    box.app.set_user("admin", "somebody-elses-password")
    res = phase(box, "harvest", mode="install", stage="readback")
    assert not res.ok and "refuses StackHull's password" in res.message
    assert box.app.posts() == ["/setup/create-admin", "/login"] and "TORBOX_API_KEY" not in box.app.settings
    assert box.app.users == {"admin": "somebody-elses-password"}


def test_an_install_over_kept_data_replaces_the_keys_with_the_ones_entered(box):
    box.app.set_user("admin", box.key("mycelium", "admin_password"))
    box.app.set(TORBOX_API_KEY="fake-old-key", MIN_SEEDERS="7")
    install(box)
    assert box.app.settings["TORBOX_API_KEY"] == box.key("mycelium", "torbox_key") == TORBOX
    assert box.app.settings["MIN_SEEDERS"] == "7"


def test_an_emptied_data_folder_is_claimed_again_and_gets_the_kept_keys(box):
    install(box)
    with box.app._open() as con:
        con.execute("DELETE FROM users")
        con.execute("DELETE FROM settings")
    assert phase(box, "harvest", stage="readback").ok
    configure(box)
    assert list(box.app.users) == ["admin"] and box.app.settings["TORBOX_API_KEY"] == TORBOX


def test_a_key_changed_in_mycelium_wins_except_after_a_restore(box):
    install(box)
    box.app.set(TORBOX_API_KEY="fake-new-key")
    configure(box)
    assert box.key("mycelium", "torbox_key") == box.app.settings["TORBOX_API_KEY"] == "fake-new-key"
    box.app.set(TORBOX_API_KEY="fake-older-key")
    configure(box, "restore")
    assert box.key("mycelium", "torbox_key") == box.app.settings["TORBOX_API_KEY"] == "fake-new-key"


def test_a_language_stored_in_mycelium_gives_way_and_every_other_setting_stays(box):
    install(box)
    box.app.set(AUDIO_LANGUAGE_PREFERENCE="ru", EXCLUDE_LANGUAGES="en", MIN_SEEDERS="7")
    before = box.app.settings
    configure(box)
    gone = ("AUDIO_LANGUAGE_PREFERENCE", "EXCLUDE_LANGUAGES")
    assert box.app.settings == {k: v for k, v in before.items() if k not in gone}


def test_a_password_changed_in_mycelium_is_said_and_does_not_fail_the_redeploy(box):
    install(box)
    box.app.set_user("admin", "changed-in-mycelium")
    configure(box)  # nothing differs, so nothing is tried
    assert box.app.posts() == []
    box.app.set(AUDIO_LANGUAGE_PREFERENCE="ru")
    configure(box)
    assert box.app.settings["AUDIO_LANGUAGE_PREFERENCE"] == "ru" and box.app.posts() == ["/login"]
    assert "the audio language stayed" in str(box.ctx.lines)


def wizard_open(env):
    return env.app.settings.get("SETUP_COMPLETE") != "true"  # what its page "/" looks at


def test_the_setup_wizard_ends_once_the_login_and_the_torbox_key_are_there(box):
    install(box)
    assert not wizard_open(box)
    box.app.set(SETUP_COMPLETE=None, MIN_SEEDERS="7")  # both keys are stored, so there is nothing else to save
    before = box.app.settings
    assert wizard_open(box)
    configure(box)
    assert box.app.posts() == ["/login", "/setup/skip"] and not wizard_open(box)
    assert box.app.settings == {**before, "SETUP_COMPLETE": "true"}
    configure(box)
    assert box.app.posts() == []


def test_the_wizard_stays_open_without_a_torbox_key(box):
    install(box)
    box.app.set(SETUP_COMPLETE=None, TORBOX_API_KEY=None)
    box.rt.secrets.delete("mycelium.torbox_key")
    configure(box)
    assert box.app.posts() == [] and wizard_open(box)


def test_a_wizard_that_cannot_be_ended_is_said(box, monkeypatch):
    install(box)
    box.app.set(SETUP_COMPLETE=None)
    box.app.set_user("admin", "changed-in-mycelium")
    configure(box)
    assert "the setup page stayed" in str(box.ctx.lines) and wizard_open(box)
    box.app.set_user("admin", box.key("mycelium", "admin_password"))
    real = box.app.handle
    monkeypatch.setattr(box.app, "handle", lambda m, p, h, b: (429, [], b"") if p == "/setup/skip" else real(m, p, h, b))
    res = phase(box, "configure")  # only a welcome page: it does not fail the step
    assert res.ok, res.message
    assert "429 on /setup/skip" in str(box.ctx.lines) and wizard_open(box)
    monkeypatch.setattr(box.app, "handle", real)
    configure(box)  # the next run tries again
    assert not wizard_open(box)


def test_the_webhook_secret_is_taken_over_and_followed_without_a_sign_in(box):
    install(box)
    assert box.key("mycelium", "webhook_secret") == WEBHOOK_SECRET
    for name, new in (("harvest", "fake-webhook-secret-2"), ("configure", "fake-webhook-secret-3")):
        box.app.set(WEBHOOK_SECRET_AUTO=new)
        box.app.calls.clear()
        assert phase(box, name, **({"stage": "readback"} if name == "harvest" else {})).ok
        assert box.key("mycelium", "webhook_secret") == new and box.app.posts() == []


def test_an_unclear_answer_never_counts_as_a_closed_login(box, monkeypatch):
    install(box)
    monkeypatch.setattr(box.app, "handle", lambda *a: (503, [], b""))
    assert phase(box, "login_check").value == "unknown"
    monkeypatch.setattr(box.app, "handle", lambda *a: (200, [], b""))
    assert phase(box, "login_check").value == "off"


def test_no_key_password_or_token_reaches_the_log_or_the_activity(box):
    install(box)
    box.app.set(TORBOX_API_KEY="fake-new-key", AUDIO_LANGUAGE_PREFERENCE="ru")
    configure(box)
    box.app.set_user("admin", "changed-in-mycelium")
    box.app.set(AUDIO_LANGUAGE_PREFERENCE="ru")
    configure(box)
    text = str(box.ctx.lines) + str([dict(r) for r in box.rt.db.connection().execute("SELECT * FROM activity")])
    secret = (TORBOX, TMDB, "fake-new-key", box.key("mycelium", "admin_password"), "fake-token", "fake-cookie",
              WEBHOOK_SECRET)  # fmt: skip
    assert not [s for s in secret if s in text]
