"""Manifest ``settings`` / ``settings_extra_env``, the options groups, the API round trip and the CLI."""

from __future__ import annotations

import json

import pytest
import yaml
from _panel_helpers import install
from test_cli_client import Fake, data, jdoc, run_with
from test_manifest_part_b_fields import bad, make

from stackhull.api.routers import network
from stackhull.apps.manifest import parse_manifest
from stackhull.cli.commands import app_settings
from stackhull.lifecycle import options, records

SETTING = {"key": "level", "env": "LOG_LEVEL", "type": "enum", "choices": ["info", "debug"], "default": "info",
           "label": "Level"}


def with_settings(*items, **extra):
    d = make()
    d["settings"] = list(items)
    d.update(extra)
    return d


# -- manifest -----------------------------------------------------------------------------


def test_a_valid_settings_block_parses_and_defaults_apply():
    m = parse_manifest(yaml.safe_dump(with_settings(SETTING)), "demo/app.yml")
    assert m.settings[0].container == "main" and m.settings[0].max_length == 256 and m.settings_extra_env.enabled
    assert m.settings[0].render(True) == "true" and m.settings[0].render(7) == "7"


def test_every_bundled_app_takes_extra_env_unless_it_opts_out():
    from stackhull.apps.registry import Registry
    from stackhull.lifecycle.app_env import check_extra

    reg = Registry.load()
    for app_id in ("qbittorrent", "immich", "sonarr", "grafana"):
        m = reg.get(app_id)
        assert m.settings_extra_env.enabled, app_id
        reported: list[str] = []
        check_extra(None, m, [], lambda path, msg, out=reported: out.append(path))
        assert reported == [], app_id


def test_a_variable_the_manifest_sets_stays_out_of_reach():
    from stackhull.apps.registry import Registry
    from stackhull.lifecycle.app_env import name_problem

    m = Registry.load().get("qbittorrent")
    assert name_problem(m, "TORRENTING_PORT") == "TORRENTING_PORT is already set by the manifest"  # a knob needs a manifest setting
    assert name_problem(m, "LOG_LEVEL") is None  # undeclared: the operator is free to set it


@pytest.mark.parametrize(("over", "msg"), [
    ({"choices": None}, "enum needs unique choices"),
    ({"type": "int", "default": None, "choices": None, "min": 5, "max": 1}, "min is above max"),
    ({"type": "int", "default": None, "choices": ["a"]}, "choices are for an enum only"),
    ({"min": 1}, "min and max are for an int only"),
    ({"default": "nope"}, "default must be one of"),
    ({"type": "bool", "choices": None, "default": "yes"}, "must be true or false"),
    ({"type": "int", "choices": None, "default": 99, "max": 10}, "at most 10"),
    ({"type": "string", "choices": None, "default": "a\nb"}, "printable"),
    ({"env": "lower"}, "invalid environment variable name"),
    ({"env": "COMPOSE_X"}, "not allowed"),
    ({"key": "Bad-Key"}, "key"),
    ({"container": "ghost"}, "unknown container"),
    ({"env": "PUID"}, "generated for an lsio container"),
])
def test_setting_rules(over, msg):
    bad(with_settings({**SETTING, **over}), msg)


def test_collisions_and_duplicates_are_refused():
    d = with_settings({**SETTING, "env": "FIXED"})
    d["containers"]["main"]["env"] = {"FIXED": "1"}
    bad(d, "already set by the container's env or a secret")
    d = with_settings({**SETTING, "env": "S_ENV"})
    d["secrets"] = [{"name": "k", "kind": "api_key", "env": "S_ENV"}]
    bad(d, "already set by the container's env or a secret")
    bad(with_settings(SETTING, {**SETTING, "env": "OTHER"}), "duplicate key")
    bad(with_settings(SETTING, {**SETTING, "key": "other"}), "is set by another setting")
    bad(with_settings(SETTING, settings_extra_env={"enabled": True, "container": "ghost"}), "unknown container")


def declared(*secrets, **extra):
    return with_settings(SETTING, settings_extra_env={"enabled": True, "secrets": list(secrets), **extra})


KEY = {"env": "TRAKT_CLIENT_SECRET", "label": "Trakt client secret", "help": "From your Trakt API app."}


def test_a_pack_declares_which_extra_variables_are_secret():
    m = parse_manifest(yaml.safe_dump(declared(KEY, {"env": "TMDB_KEY", "label": "TMDB key"})), "demo/app.yml")
    spec = m.settings_extra_env
    assert [(x.env, x.label, x.help) for x in spec.secrets] == [
        ("TRAKT_CLIENT_SECRET", "Trakt client secret", "From your Trakt API app."), ("TMDB_KEY", "TMDB key", None)]
    assert spec.declares("TMDB_KEY") and not spec.declares("LOG_LEVEL")
    assert parse_manifest(yaml.safe_dump(with_settings(SETTING)), "demo/app.yml").settings_extra_env.secrets == ()


@pytest.mark.parametrize(("entries", "msg"), [
    ([KEY, KEY], "TRAKT_CLIENT_SECRET is listed twice"),
    ([{**KEY, "env": "LOG_LEVEL"}], "LOG_LEVEL is already set by"),  # a setting has it
    ([{**KEY, "env": "TZ"}], "TZ is managed by StackHull"),
    ([{**KEY, "env": "HTTPS_PROXY"}], "HTTPS_PROXY is managed by StackHull"),
    ([{**KEY, "env": "COMPOSE_X"}], "not allowed"),
    ([{**KEY, "env": "not-a-name"}], "invalid environment variable name"),
    ([{**KEY, "env": "Lower_Case"}], "invalid environment variable name"),
    ([{**KEY, "env": "N" * 125}], "is too long"),
    ([{"env": "TMDB_KEY"}], "label"),
    ([{**KEY, "label": ""}], "label"),
    ([{**KEY, "label": "   "}], "label"),
    ([{**KEY, "help": "two\nlines"}], "printable"),
    ([{**KEY, "value": "x"}], "value"),  # a pack never ships the value
    ([{"env": f"K{i}", "label": "k"} for i in range(51)], "at most 50"),
])
def test_declared_secret_rules(entries, msg):
    bad(declared(*entries), msg)


def test_a_declared_secret_may_not_take_a_name_the_pack_sets_itself():
    d = declared({**KEY, "env": "API_KEY"})
    bad({**d, "secrets": [{"name": "key", "kind": "api_key", "harvest": "none", "env": "API_KEY"}]}, "API_KEY is already set by")
    bad({**d, "secrets": [{"name": "extra_env_api_key", "kind": "api_key", "harvest": "none"}]}, "one of the app's secrets")
    main = d["containers"]["main"]
    fixed = {**main, "env": {**main.get("env", {}), "API_KEY": "x"}}
    bad({**d, "containers": {**d["containers"], "main": fixed}}, "API_KEY is already set by")
    bad(declared(KEY, enabled=False), "needs settings_extra_env.enabled: true")


# -- options, API ---------------------------------------------------------------------------


def errors(r):
    assert r.status_code == 422, r.text
    return {".".join(e["loc"]): e["msg"] for e in r.json()["detail"]["errors"]}


def stored(rt, app_id="tuned"):
    row = rt.db.connection().execute("SELECT options_json FROM apps WHERE id = ?", (app_id,)).fetchone()
    return json.loads(row[0])


@pytest.fixture
def tuned(papi):
    install(papi.rt, "tuned")
    return papi


def test_get_shows_the_schema_and_a_round_trip_stores_values(tuned):
    c = tuned.client()
    got = c.get("/api/apps/tuned/options").json()
    assert [s["key"] for s in got["settings_schema"]] == ["strategy", "retries", "debug", "note"]
    assert got["extra_env_enabled"]
    r = c.put("/api/apps/tuned/options", json={"settings": {"strategy": "round_robin", "retries": 4}})
    assert r.status_code == 200 and r.json()["options"]["settings"] == {"strategy": "round_robin", "retries": 4}
    r = c.put("/api/apps/tuned/options", json={"settings": {"retries": None, "debug": True}})  # null resets
    assert stored(tuned.rt)["settings"] == {"strategy": "round_robin", "debug": True}
    assert r.json()["changed"] == ["settings"]


def test_settings_validation(tuned):
    c = tuned.client()

    def put(body):
        return errors(c.put("/api/apps/tuned/options", json=body))

    assert "unknown setting" in put({"settings": {"nope": 1}})["settings.nope"]
    assert "at most 10" in put({"settings": {"retries": 11}})["settings.retries"]
    assert "at least 0" in put({"settings": {"retries": -1}})["settings.retries"]
    assert "whole number" in put({"settings": {"retries": True}})["settings.retries"]
    assert "whole number" in put({"settings": {"retries": "3"}})["settings.retries"]
    assert "one of" in put({"settings": {"strategy": "x"}})["settings.strategy"]
    assert "true or false" in put({"settings": {"debug": "yes"}})["settings.debug"]
    assert "at most 8" in put({"settings": {"note": "123456789"}})["settings.note"]
    assert "printable" in put({"settings": {"note": "a\nb"}})["settings.note"]
    assert "must be an object" in put({"settings": []})["settings"]
    install(tuned.rt, "plain")
    assert "declares no settings" in errors(c.put("/api/apps/plain/options", json={"settings": {"a": 1}}))["settings"]
    assert "does not take extra" in errors(c.put("/api/apps/plain/options", json={"extra_env": []}))["extra_env"]
    assert "settings" not in stored(tuned.rt)


def test_extra_env_rules(tuned):
    c = tuned.client()

    def put(*entries):
        return errors(c.put("/api/apps/tuned/options", json={"extra_env": list(entries)}))

    for name in ("PATH", "HOME", "PUID", "PGID", "UMASK", "TZ", "LD_PRELOAD", "DOCKER_HOST", "HULL_X", "COMPOSE_FILE",
                 "NODE_OPTIONS", "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "BASH_ENV", "ENV", "PERL5OPT", "RUBYOPT", "GCONV_PATH",
                 "HOSTALIASES", "NVIDIA_VISIBLE_DEVICES", "NVIDIA_DRIVER_CAPABILITIES", "PYTHONPATH", "PYTHONSTARTUP",
                 "SSL_CERT_FILE", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "FTP_PROXY"):
        assert "managed by StackHull" in put({"name": name, "value": "x"})["extra_env.0.name"], name
    for name in ("LB_STRATEGY", "TUNED_KEY"):  # a declared setting env, a secret env
        assert "already set by the manifest" in put({"name": name, "value": "x"})["extra_env.0.name"]
    assert "environment variable name" in put({"name": "lower", "value": "x"})["extra_env.0.name"]
    for name in ("FOO\n", "PATH\n"):  # a trailing newline is not a name
        assert "environment variable name" in put({"name": name, "value": "x"})["extra_env.0.name"], repr(name)
    long = "N" * 120  # tuned.extra_env_ + 120 > 128
    assert "at most" in put({"name": long, "secret": True, "value": "x"})["extra_env.0.name"]
    assert "extra_env" not in stored(tuned.rt)
    assert "listed twice" in put({"name": "A", "value": "1"}, {"name": "A", "value": "2"})["extra_env.1.name"]
    assert "printable" in put({"name": "A", "value": "a\nb"})["extra_env.0.value"]
    assert "printable" in put({"name": "A", "value": "a\0b"})["extra_env.0.value"]
    assert "at most 4096" in put({"name": "A", "value": "x" * 4097})["extra_env.0.value"]
    assert "value is required" in put({"name": "A"})["extra_env.0.value"]
    assert "value is required" in put({"name": "A", "secret": True})["extra_env.0.value"]  # nothing stored to keep
    assert "single quote" in put({"name": "A", "secret": True, "value": "it's"})["extra_env.0.value"]
    assert "unknown field" in put({"name": "A", "value": "1", "x": 1})["extra_env.0.x"]
    assert "at most 50" in put(*({"name": f"V{i}", "value": "1"} for i in range(51)))["extra_env"]
    assert "extra_env" not in stored(tuned.rt)


def test_a_secret_extra_never_reaches_views_db_or_activity(tuned):
    body = {"extra_env": [{"name": "API_TOKEN", "secret": True, "value": "synthetic-secret-value"},
                          {"name": "PLAIN_ONE", "value": "visible"}]}
    m = tuned.rt.registry.get("tuned")
    assert options.needs_reauth(tuned.rt, m, body) is True  # a new secret value needs a recent login
    assert options.needs_reauth(tuned.rt, m, {"extra_env": [{"name": "API_TOKEN", "secret": True}]}) is True  # any change
    assert options.needs_reauth(tuned.rt, m, {"extra_env": []}) is False  # nothing stored, nothing changed
    assert not tuned.rt.secrets.exists("tuned.extra_env_api_token")
    r = tuned.client().put("/api/apps/tuned/options", json=body)  # the local token passes the re-auth gate
    assert r.status_code == 200, r.text
    assert "synthetic-secret-value" not in r.text
    assert r.json()["options"]["extra_env"] == [
        {"name": "API_TOKEN", "secret": True, "value": {"set": True}},
        {"name": "PLAIN_ONE", "secret": False, "value": "visible"}]
    assert tuned.rt.secrets.get("tuned.extra_env_api_token").reveal() == "synthetic-secret-value"
    conn = tuned.rt.db.connection()
    assert "synthetic-secret-value" not in json.dumps(stored(tuned.rt))
    assert stored(tuned.rt)["extra_env"][0] == {"name": "API_TOKEN", "secret": True}
    dump = json.dumps([list(row) for row in conn.execute("SELECT * FROM activity").fetchall()])
    assert "synthetic-secret-value" not in dump and "API_TOKEN" in dump
    assert "synthetic-secret-value" not in json.dumps(tuned.client().get("/api/apps/tuned/options").json())
    # a later save that leaves the value out keeps it; dropping the entry deletes the secret
    keep = [{"name": "API_TOKEN", "secret": True}, {"name": "PLAIN_ONE", "value": "visible"}]
    assert options.needs_reauth(tuned.rt, m, {"extra_env": keep}) is False  # unchanged
    assert options.needs_reauth(tuned.rt, m, {"extra_env": [keep[0], {"name": "PLAIN_ONE", "value": "other"}]}) is True
    assert tuned.client().put("/api/apps/tuned/options", json={"extra_env": keep}).status_code == 200
    assert tuned.rt.secrets.exists("tuned.extra_env_api_token")
    assert tuned.client().put("/api/apps/tuned/options", json={"extra_env": []}).status_code == 200
    assert not tuned.rt.secrets.exists("tuned.extra_env_api_token")


def test_a_secret_turned_plain_deletes_the_secret(tuned):
    c = tuned.client()
    c.put("/api/apps/tuned/options", json={"extra_env": [{"name": "T", "secret": True, "value": "s3"}]})
    c.put("/api/apps/tuned/options", json={"extra_env": [{"name": "T", "secret": False, "value": "now-plain"}]})
    assert not tuned.rt.secrets.exists("tuned.extra_env_t")
    assert stored(tuned.rt)["extra_env"] == [{"name": "T", "secret": False, "value": "now-plain"}]


VALUE = "synthetic-declared-value"


@pytest.fixture
def pack(papi):
    install(papi.rt, "declared")
    return papi


def old_plain(rt, value=VALUE, *more):
    """What a release before the declaration stored: the value as plain text in the options row."""
    entries = [{"name": "TRAKT_SECRET", "secret": False, "value": value}, *more]
    with rt.db.transaction() as conn:
        conn.execute("UPDATE apps SET options_json = ? WHERE id = 'declared'", (json.dumps({"extra_env": entries}),))


def put_pack(papi, *entries):
    return papi.client().put("/api/apps/declared/options", json={"extra_env": list(entries)})


def dump(rt):
    """Every row of every table but the encrypted store, as text."""
    conn = rt.db.connection()
    names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'") if r[0] != "secrets"]
    return "\n".join(str(list(row)) for n in names for row in conn.execute(f'SELECT * FROM "{n}"'))


def test_a_declared_secret_is_refused_as_plain_text_and_never_echoed(pack, caplog):
    caplog.set_level("DEBUG")
    for entry in ({"name": "TRAKT_SECRET", "value": VALUE}, {"name": "TRAKT_SECRET", "secret": False, "value": VALUE}):
        r = put_pack(pack, entry)
        assert "TRAKT_SECRET is a secret of this app" in errors(r)["extra_env.0.value"]
        assert VALUE not in r.text
    r = put_pack(pack, {"name": "TRAKT_SECRET", "secret": True, "value": f"{VALUE}'"})
    assert "single quote" in errors(r)["extra_env.0.value"] and VALUE not in r.text
    assert "value is required" in errors(put_pack(pack, {"name": "TRAKT_SECRET"}))["extra_env.0.value"]
    assert not pack.rt.secrets.exists("declared.extra_env_trakt_secret")
    assert VALUE not in dump(pack.rt) and VALUE not in caplog.text


def test_a_declared_secret_reads_as_set_or_not_set(pack, caplog):
    caplog.set_level("DEBUG")
    c = pack.client()
    assert c.get("/api/apps/declared/options").json()["extra_env_declared"] == [
        {"env": "TRAKT_SECRET", "label": "Trakt client secret", "help": "From your Trakt API app.", "set": False,
         "plain_text": False},
        {"env": "TMDB_KEY", "label": "TMDB key", "help": None, "set": False, "plain_text": False}]
    r = put_pack(pack, {"name": "TRAKT_SECRET", "secret": True, "value": VALUE})
    assert r.status_code == 200 and r.json()["extra_env_declared"][0]["set"] is True
    assert r.json()["changed"] == ["extra_env", "extra_env.TRAKT_SECRET"]
    got = c.get("/api/apps/declared/options")
    assert got.json()["options"]["extra_env"] == [{"name": "TRAKT_SECRET", "secret": True, "value": {"set": True}}]
    assert VALUE not in r.text + got.text + dump(pack.rt) + caplog.text
    assert pack.rt.secrets.get("declared.extra_env_trakt_secret").reveal() == VALUE
    assert put_pack(pack, {"name": "TRAKT_SECRET"}).status_code == 200  # kept: the secret form is implied
    assert pack.rt.secrets.get("declared.extra_env_trakt_secret").reveal() == VALUE
    assert put_pack(pack).json()["extra_env_declared"][0]["set"] is False  # left out: removed
    assert not pack.rt.secrets.exists("declared.extra_env_trakt_secret")


def test_a_secret_stored_before_the_declaration_stays_in_use(pack):
    pack.rt.secrets.set("declared.extra_env_trakt_secret", VALUE, kind="token", owner_app="declared")
    with pack.rt.db.transaction() as conn:
        conn.execute("UPDATE apps SET options_json = ? WHERE id = 'declared'",
                     (json.dumps({"extra_env": [{"name": "TRAKT_SECRET", "secret": True}]}),))
    row = pack.client().get("/api/apps/declared/options").json()["extra_env_declared"][0]
    assert row["set"] is True and row["plain_text"] is False
    assert put_pack(pack, {"name": "TRAKT_SECRET", "secret": True}).json()["changed"] == []
    assert pack.rt.secrets.get("declared.extra_env_trakt_secret").reveal() == VALUE


def test_an_old_plain_value_is_never_shown_and_moves_when_it_is_kept(pack, caplog):
    from stackhull.core.redaction import redact

    old_plain(pack.rt, VALUE, {"name": "LEVEL", "secret": False, "value": "visible"})
    got = pack.client().get("/api/apps/declared/options")
    assert VALUE not in got.text and VALUE not in redact(f"the app said {VALUE}")
    assert got.json()["extra_env_declared"][0] == {"env": "TRAKT_SECRET", "label": "Trakt client secret",
                                                  "help": "From your Trakt API app.", "set": True, "plain_text": True}
    assert got.json()["options"]["extra_env"][0] == {"name": "TRAKT_SECRET", "secret": True, "value": {"set": True}}
    m = pack.rt.registry.get("declared")
    keep = [{"name": "TRAKT_SECRET", "secret": True}, {"name": "LEVEL", "secret": False, "value": "visible"}]
    assert options.needs_reauth(pack.rt, m, {"extra_env": keep}) is False  # the same value, only stored better
    assert options.needs_reauth(pack.rt, m, {"extra_env": [{**keep[0], "value": "new"}, keep[1]]}) is True
    r = put_pack(pack, *keep)
    assert r.status_code == 200 and "extra_env.TRAKT_SECRET" in r.json()["changed"]
    assert stored(pack.rt, "declared")["extra_env"] == keep
    assert pack.rt.secrets.get("declared.extra_env_trakt_secret").reveal() == VALUE
    assert VALUE not in r.text + dump(pack.rt) + caplog.text


def test_an_old_plain_value_with_a_quote_blocks_no_other_change(pack):
    odd = "synthetic'declared"  # it works as plain text and cannot be a secret: it stays until a new one is entered
    old_plain(pack.rt, odd)
    r = put_pack(pack, {"name": "TRAKT_SECRET", "secret": True}, {"name": "LEVEL", "value": "info"})
    assert r.status_code == 200 and odd not in r.text
    assert r.json()["extra_env_declared"][0]["plain_text"] is True
    assert stored(pack.rt, "declared")["extra_env"][0] == {"name": "TRAKT_SECRET", "secret": False, "value": odd}
    r = put_pack(pack, {"name": "TRAKT_SECRET", "secret": True, "value": VALUE})
    assert r.json()["extra_env_declared"][0]["plain_text"] is False and odd not in dump(pack.rt)


def test_any_save_moves_an_old_plain_value_that_worked_until_then(pack, caplog):
    from stackhull.render.compose import extra_plain_env

    caplog.set_level("DEBUG")
    old_plain(pack.rt)
    m = pack.rt.registry.get("declared")
    assert extra_plain_env(m, "main", stored(pack.rt, "declared")) == {"TRAKT_SECRET": VALUE}  # rendered as before
    r = pack.client().put("/api/apps/declared/options", json={"settings": {"retries": 3}})
    assert r.status_code == 200 and r.json()["changed"] == ["extra_env", "extra_env.TRAKT_SECRET", "settings"]
    assert stored(pack.rt, "declared") == {"settings": {"retries": 3}, "extra_env": [{"name": "TRAKT_SECRET", "secret": True}]}
    assert pack.rt.secrets.get("declared.extra_env_trakt_secret").reveal() == VALUE
    assert VALUE not in r.text + dump(pack.rt) + caplog.text


def test_a_value_that_ends_with_a_backslash_is_no_secret(pack):
    from types import SimpleNamespace

    from stackhull.lifecycle.plain_secrets_check import check_plain_secrets

    odd = "synthetic-declared\\"  # in the env file it would escape the closing quote and swallow the next line
    for name in ("TRAKT_SECRET", "FREE_FORM"):
        r = put_pack(pack, {"name": name, "secret": True, "value": odd})
        assert "end with a backslash" in errors(r)["extra_env.0.value"] and odd not in r.json()["message"]
    assert put_pack(pack, {"name": "FREE_FORM", "secret": True, "value": "a\\b"}).status_code == 200  # only at the end
    old_plain(pack.rt, odd)
    assert pack.client().put("/api/apps/declared/options", json={"settings": {"retries": 3}}).status_code == 200
    assert stored(pack.rt, "declared")["extra_env"] == [{"name": "TRAKT_SECRET", "secret": False, "value": odd}]
    assert not pack.rt.secrets.exists("declared.extra_env_trakt_secret")
    ctx = SimpleNamespace(db=pack.rt.db, registry=pack.rt.registry)
    assert "declared: TRAKT_SECRET" in check_plain_secrets(ctx).summary


@pytest.mark.parametrize("flip", [False, True])
def test_a_declared_name_sent_twice_is_refused(pack, flip):
    old_plain(pack.rt)
    twice = [{"name": "TRAKT_SECRET", "secret": True, "value": "a-new-value"}, {"name": "TRAKT_SECRET", "secret": True}]
    r = put_pack(pack, *(reversed(twice) if flip else twice))
    assert "listed twice" in errors(r)["extra_env.1.name"]
    assert not pack.rt.secrets.exists("declared.extra_env_trakt_secret")


def test_an_unrelated_save_never_puts_the_old_plain_value_over_a_new_one(pack, monkeypatch):
    import threading

    rt, m, other = pack.rt, pack.rt.registry.get("declared"), []
    old_plain(rt)
    real = options.pending_redeploy

    def dry_render(*a):
        if not other:  # the first save has stored the new value, not yet the row: the second one starts now
            other.append(threading.Thread(target=options.store, args=(rt, m, {"settings": {"retries": 3}})))
            other[0].start()
            other[0].join(0.5)  # it ends in time only when nothing makes it wait
        return real(*a)

    monkeypatch.setattr(options, "pending_redeploy", dry_render)
    options.store(rt, m, {"extra_env": [{"name": "TRAKT_SECRET", "secret": True, "value": "a-new-value"}]})
    other[0].join(10)
    assert not other[0].is_alive()
    assert rt.secrets.get("declared.extra_env_trakt_secret").reveal() == "a-new-value"
    assert stored(rt, "declared") == {"settings": {"retries": 3}, "extra_env": [{"name": "TRAKT_SECRET", "secret": True}]}


def newer(rt, value="a-new-value"):
    """Another save enters a new value for the declared secret."""
    options.store(rt, rt.registry.get("declared"), {"extra_env": [{"name": "TRAKT_SECRET", "secret": True, "value": value}]})


def kept_newer(rt):
    """The next unrelated save keeps the new value, drops the old plain one and asks for a redeploy."""
    saved = options.store(rt, rt.registry.get("declared"), {"settings": {"retries": 3}})
    assert rt.secrets.get("declared.extra_env_trakt_secret").reveal() == "a-new-value"
    assert stored(rt, "declared")["extra_env"] == [{"name": "TRAKT_SECRET", "secret": True}] and VALUE not in dump(rt)
    return saved


def test_a_network_change_never_undoes_a_secret_saved_meanwhile(pack, monkeypatch):
    import threading

    from stackhull.lifecycle import alloc

    rt, other, real = pack.rt, [], records.get_app
    old_plain(rt)
    checked = alloc.validate_network_options

    def armed(*a):  # the route's checks are over: the next read of the row is the one it writes back
        out = checked(*a)
        monkeypatch.setattr(network, "require_no_update", lambda *a: monkeypatch.setattr(network.records, "get_app", read))
        return out

    def read(db, app_id):
        row = real(db, app_id)
        if not other:
            other.append(threading.Thread(target=newer, args=(rt,)))
            other[0].start()
            other[0].join(0.5)  # it ends in time only when nothing makes it wait
        return row

    monkeypatch.setattr(alloc, "validate_network_options", armed)
    assert pack.client().put("/api/apps/declared/options/network", json={"static_v4": "auto"}).status_code == 202
    other[0].join(10)
    assert not other[0].is_alive()
    assert stored(rt, "declared") == {"network": {"static_v4": "auto"}, "extra_env": [{"name": "TRAKT_SECRET", "secret": True}]}
    kept_newer(rt)


def test_a_network_change_answers_409_while_a_save_runs(pack, monkeypatch):
    from stackhull.core import locks

    monkeypatch.setattr(options, "LOCK_WAIT_S", 0)
    before = stored(pack.rt, "declared")
    with locks.acquire("secrets:declared", timeout=1, paths=pack.rt.paths):
        r = pack.client().put("/api/apps/declared/options/network", json={"static_v4": "auto"})
    assert r.status_code == 409 and "retry shortly" in r.json()["message"] and stored(pack.rt, "declared") == before


def test_a_save_gives_up_before_the_command_line_does():
    from stackhull.cli import client

    assert options.LOCK_WAIT_S <= client.CALL_TIMEOUT / 2


def test_a_failed_login_change_never_brings_an_old_plain_value_back_over_a_new_one(pack, monkeypatch):
    from _lifecycle_helpers import StubCtx

    from stackhull.lifecycle import edge

    rt, calls = pack.rt, []
    old_plain(rt)

    def apply_edge(ctx, *a, **k):
        calls.append(1)
        if len(calls) == 1:
            newer(rt)  # entered in the panel while the change runs
            raise RuntimeError("the edge refused it")

    monkeypatch.setattr(edge, "apply_edge", apply_edge)
    with pytest.raises(Exception, match="the edge refused it"):
        edge.set_app_edge(StubCtx(rt), "declared", auth="sso")
    assert len(calls) == 2 and stored(rt, "declared")["extra_env"][0]["value"] == VALUE  # the older row is back
    assert "extra_env.TRAKT_SECRET" in kept_newer(rt)["changed"]


@pytest.mark.parametrize("then", ["changed", "removed"])
def test_a_plain_value_changed_or_removed_while_the_pack_did_not_declare_it_wins(pack, then):
    rt, m = pack.rt, pack.rt.registry.get("declared")
    before = m.model_copy(update={"settings_extra_env": m.settings_extra_env.model_copy(update={"secrets": ()})})
    newer(rt)
    old_plain(rt)  # the older row is back, and the older manifest with it
    entries = [{"name": "TRAKT_SECRET", "secret": False, "value": "the-newest-value"}] if then == "changed" else []
    options.store(rt, before, {"extra_env": entries})
    assert not rt.secrets.exists("declared.extra_env_trakt_secret")
    options.store(rt, m, {"settings": {"retries": 3}})  # the newer manifest again
    if then == "changed":
        assert rt.secrets.get("declared.extra_env_trakt_secret").reveal() == "the-newest-value"
    else:  # nothing comes back when the name is sent without a value
        assert "value is required" in errors(put_pack(pack, {"name": "TRAKT_SECRET", "secret": True}))["extra_env.0.value"]


def test_a_stored_value_an_older_database_does_not_list_is_listed_again(pack):
    rt = pack.rt
    newer(rt)
    old_plain(rt)
    with rt.db.transaction() as conn:  # a restored database: the file is there, its index row is not
        conn.execute("DELETE FROM secrets_index WHERE name = 'declared.extra_env_trakt_secret'")
    kept_newer(rt)
    assert rt.secrets.verify().ok


def test_a_save_works_under_the_job_lock_and_answers_409_while_another_one_runs(pack, monkeypatch):
    from stackhull.core import locks

    rt, m = pack.rt, pack.rt.registry.get("declared")
    with locks.acquire("app:declared", timeout=1, paths=rt.paths):
        assert options.store(rt, m, {"settings": {"retries": 2}})["changed"] == ["settings"]
        assert pack.client().put("/api/apps/declared/options", json={"settings": {"retries": 3}}).status_code == 200
    monkeypatch.setattr(options, "LOCK_WAIT_S", 0)
    with locks.acquire("secrets:declared", timeout=1, paths=rt.paths):
        r = pack.client().put("/api/apps/declared/options", json={"settings": {"retries": 4}})
    assert r.status_code == 409 and "retry shortly" in r.json()["message"]
    assert stored(rt, "declared") == {"settings": {"retries": 3}}


def test_a_secret_removed_after_a_save_was_checked_stays_removed(pack):
    m = pack.rt.registry.get("declared")
    options.store(pack.rt, m, {"extra_env": [{"name": "TRAKT_SECRET", "secret": True}]})  # nothing stored: no render could use it
    assert stored(pack.rt, "declared")["extra_env"] == []


def test_the_copy_a_switch_keeps_loses_the_plain_value_too(pack):
    from stackhull.lifecycle import switch_state

    rt = pack.rt
    old_plain(rt)
    level = {"name": "LEVEL", "secret": False, "value": "info"}
    copy = {"options": {"extra_env": [*stored(rt, "declared")["extra_env"], level]}, "keep_days": 7}
    done, live = (switch_state.create(rt.db, group="g", from_app="declared", to_app="tuned", report=copy) for _ in "ab")
    switch_state.set_state(rt.db, done, "parked")
    pack.client().put("/api/apps/declared/options", json={"settings": {"retries": 3}})
    assert switch_state.get(rt.db, done).report == {
        "options": {"extra_env": [{"name": "TRAKT_SECRET", "secret": True}, level]}, "keep_days": 7}
    assert switch_state.get(rt.db, live).report == copy  # its job still owns the row
    put_pack(pack)  # removed: a rollback must not ask for a value that is gone
    assert switch_state.get(rt.db, done).report["options"] == {"extra_env": [level]}


def test_the_doctor_names_the_setting_that_is_still_plain_text(pack):
    from types import SimpleNamespace

    from stackhull.lifecycle.plain_secrets_check import CHECK, check_plain_secrets

    ctx = SimpleNamespace(db=pack.rt.db, registry=pack.rt.registry)
    assert check_plain_secrets(ctx).status == "ok"
    old_plain(pack.rt)
    res = check_plain_secrets(ctx)
    assert (res.id, res.status) == (CHECK, "warn") and "declared: TRAKT_SECRET" in res.summary
    assert "`hull app settings declared --env NAME=-`" in res.hint and VALUE not in repr(res)
    assert "Options, VPN or Advanced" in res.hint and "backslash" in res.hint  # not every save moves it
    pack.client().put("/api/apps/declared/options", json={})
    assert check_plain_secrets(ctx).status == "ok"
    assert check_plain_secrets(SimpleNamespace(db=None, registry=None)) is None


def test_the_doctor_says_nothing_when_no_app_declares_a_secret(tuned):
    from types import SimpleNamespace

    from stackhull.lifecycle.plain_secrets_check import check_plain_secrets

    assert check_plain_secrets(SimpleNamespace(db=tuned.rt.db, registry=tuned.rt.registry)) is None


def test_a_saved_setting_marks_the_app_pending(tuned):
    from test_api_app_options import activate

    activate(tuned.rt, "tuned")
    r = tuned.client().put("/api/apps/tuned/options", json={"settings": {"strategy": "round_robin"}})
    assert r.status_code == 200 and r.json()["pending_redeploy"] is True


# -- CLI ------------------------------------------------------------------------------------

SCHEMA = [{"key": "retries", "env": "RETRIES", "type": "int", "default": None},
          {"key": "debug", "env": "DEBUG_ON", "type": "bool", "default": False},
          {"key": "level", "env": "LOG_LEVEL", "type": "enum", "default": "info"}]
OPTS = "/api/apps/tuned/options"


def opts(**options):
    return {"app": "tuned", "options": options, "settings_schema": SCHEMA, "extra_env_enabled": True}


def fake(**options):
    return Fake({("GET", OPTS): [jdoc(opts(**options))],
                 ("PUT", OPTS): [jdoc({"changed": ["settings"], "pending_redeploy": True, "warnings": []})],
                 ("POST", "/api/apps/tuned/redeploy"): [jdoc({"job_id": 7}, 202)],
                 ("GET", "/api/jobs/7/events"): [(200, data({"type": "status", "status": "succeeded"}))],
                 ("GET", "/api/jobs/7"): [jdoc({"id": 7, "status": "succeeded", "error": None})]})


def put_body(t):
    return json.loads(next(c[3] for c in t.calls if c[0] == "PUT"))


def test_cli_lists_values_and_marks_defaults(cli, capsys):
    t = fake(settings={"retries": 3}, extra_env=[{"name": "A", "secret": False, "value": "1"},
                                                  {"name": "B", "secret": True, "value": {"set": True}}])
    assert run_with(cli, t, "app", "settings", "tuned") == 0
    out = capsys.readouterr().out
    assert "retries" in out and "3" in out and "false (default)" in out and "info (default)" in out
    assert "extra A" in out and "(secret, set)" in out and t.paths("PUT") == []


def test_cli_set_reset_and_env_build_one_put_and_follow_the_redeploy(cli, capsys):
    t = fake(extra_env=[{"name": "KEEP", "secret": True, "value": {"set": True}}])
    argv = ("app", "settings", "tuned", "--set", "retries=5", "--set", "debug=yes", "--reset", "level",
            "--env", "NEW=v", "--unset-env", "GONE")
    assert run_with(cli, t, *argv) == 0
    body = put_body(t)
    assert body["settings"] == {"retries": 5, "debug": True, "level": None}
    assert body["extra_env"] == [{"name": "KEEP", "secret": True}, {"name": "NEW", "secret": False, "value": "v"}]
    assert t.paths("POST") == ["/api/apps/tuned/redeploy"] and "job 7 succeeded" in capsys.readouterr().out


def test_cli_secret_env_and_usage_errors(cli, capsys):
    t = fake()
    assert run_with(cli, t, "app", "settings", "tuned", "--env", "TOK=s", "--secret") == 0
    assert put_body(t)["extra_env"] == [{"name": "TOK", "secret": True, "value": "s"}]
    for argv in (["--set", "retries=x"], ["--set", "debug=maybe"], ["--set", "nope=1"], ["--set", "novalue"],
                 ["--reset", "nope"]):
        t = fake()
        assert run_with(cli, t, "app", "settings", "tuned", *argv) == 2 and t.paths("PUT") == []
    capsys.readouterr()


def test_coerce_and_parse():
    assert app_settings.coerce({"key": "k", "type": "int"}, "12") == 12
    assert app_settings.coerce({"key": "k", "type": "string"}, "a=b") == "a=b"
    assert app_settings._pair("A=b=c", "--env") == ("A", "b=c")


def test_cli_settings_json_parses_with_secret_and_plain_extras(cli, capsys):
    extras = [{"name": "A", "secret": False, "value": "1"}, {"name": "B", "secret": True, "value": {"set": True}}]
    assert run_with(cli, fake(extra_env=extras), "app", "settings", "tuned", "--json") == 0
    printed = json.loads(capsys.readouterr().out)
    assert extras in printed.values()


DECLARED = [{"env": "TRAKT_SECRET", "label": "Trakt client secret", "help": None, "set": True, "plain_text": False},
            {"env": "TMDB_KEY", "label": "TMDB key", "help": None, "set": False, "plain_text": False}]
KEPT = {"name": "TRAKT_SECRET", "secret": True, "value": {"set": True}}


def fake_declared(secrets=DECLARED, **options):
    t = fake(**options)
    t.routes[("GET", OPTS)] = [jdoc({**opts(**options), "extra_env_declared": secrets})]
    return t


def test_cli_stores_a_declared_name_as_a_secret_with_or_without_the_flag(cli, capsys, monkeypatch):
    monkeypatch.setattr(app_settings, "stdin_line", lambda: "typed")
    for flag in ((), ("--secret",)):
        t = fake_declared(extra_env=[KEPT])
        assert run_with(cli, t, "app", "settings", "tuned", "--env", "TMDB_KEY=-", *flag) == 0
        assert put_body(t)["extra_env"] == [{"name": "TRAKT_SECRET", "secret": True},
                                            {"name": "TMDB_KEY", "secret": True, "value": "typed"}]
    t = fake_declared()
    assert run_with(cli, t, "app", "settings", "tuned", "--env", "LEVEL=x") == 0
    assert put_body(t)["extra_env"] == [{"name": "LEVEL", "secret": False, "value": "x"}]  # not declared: as before
    assert "typed" not in capsys.readouterr().out


def test_cli_lists_declared_secrets_by_state_only(cli, capsys):
    assert run_with(cli, fake_declared(extra_env=[KEPT]), "app", "settings", "tuned") == 0
    out = capsys.readouterr().out
    assert out.count("TRAKT_SECRET") == 1 and "(secret, set) Trakt client secret" in out
    assert "(secret, not set) TMDB key" in out
    old = [{**DECLARED[0], "plain_text": True}]
    assert run_with(cli, fake_declared(old, extra_env=[KEPT]), "app", "settings", "tuned") == 0
    assert "(secret, set, still stored as plain text)" in capsys.readouterr().out
    assert run_with(cli, fake_declared(extra_env=[KEPT]), "app", "settings", "tuned", "--json") == 0
    assert json.loads(capsys.readouterr().out)["extra_env_declared"] == DECLARED
