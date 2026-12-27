"""Tautulli's key readback, seeded PBKDF2 login and the Plex slot in ``config.ini``."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from pathlib import Path

import pytest
from _links_helpers import LinkCtx, rows
from goldens_util import golden

from stackhull.apps.manifest import load_manifest
from stackhull.core import naming
from stackhull.docker.controller import DockerError
from stackhull.lifecycle import alloc, hookctx, login_guard, records
from stackhull.links.formats import ini_get
from stackhull.links.harvest import tautulli_pbkdf2, tautulli_verify, tautulli_verify_legacy
from stackhull.links.reconcile import sync, unlink

BUNDLED = Path(__file__).parents[2] / "src" / "stackhull" / "apps"
BASE = """\
[General]
api_key = tautulli-disk-key
api_enabled = 0
http_username =
http_password =

[PMS]
pms_ip =
pms_port = 32400
pms_token =
"""


def run(env, **kw):
    return sync(LinkCtx(env.rt), **kw)


def phase(env, name, *args, **kw):
    return hookctx.run_phase(LinkCtx(env.rt), "tautulli", name, *args, **kw)


def cfg(env):
    return env.dir("tautulli") / "config.ini"


def put(env, text=BASE):
    cfg(env).parent.mkdir(parents=True, exist_ok=True)
    cfg(env).write_text(text, encoding="utf-8")


def text(env):
    return cfg(env).read_text(encoding="utf-8")


def stops(env):
    return len([c for c in env.rt.docker.calls if c.method == "stop_container"])


def verify(stored, password):
    """Tautulli's own ``lib/hashing_passwords.py::check_hash`` (v2.19.1), verbatim apart from the return shape.

    Note it hashes with the salt's base64 TEXT (``salt.encode()``), never the decoded bytes.
    """
    algorithm, hash_function, cost_factor, salt, hash_a = stored.split("$")
    assert algorithm == "PBKDF2"
    hash_a = base64.b64decode(hash_a.encode("utf-8"))
    hash_b = hashlib.pbkdf2_hmac(hash_function, password.encode(), salt.encode("utf-8"), int(cost_factor), len(hash_a))
    return (hash_function, int(cost_factor), len(hash_a)) == ("sha256", 600000, 24) and hmac.compare_digest(hash_a, hash_b)


def test_manifest_login_check_snapshot_and_consumes():
    m = load_manifest(BUNDLED / "tautulli" / "app.yml")
    assert {s.name: s.harvest for s in m.secrets} == {"api_key": "readback", "admin_password": "preseed"}
    assert m.own_login and m.login_check.path == "/home" and m.snapshot.sqlite == ("config/tautulli.db",)
    assert [(str(c.capability), c.cardinality) for c in m.consumes] == [("media-server", "one")]


@pytest.mark.parametrize(
    ("status", "location", "want"),
    [
        (303, "/auth/logout?redirect_uri=/home", "on"),  # what Tautulli answers anonymously
        (303, "/auth/login", "on"),
        (200, "", "off"),
        (303, "/welcome", "unknown"),
    ],
)
def test_login_check_follows_the_auth_redirect(monkeypatch, status, location, want):
    m = load_manifest(BUNDLED / "tautulli" / "app.yml")
    monkeypatch.setattr(login_guard, "http_get", lambda rt, name, port, path, host=None: (status, {"location": location}))
    assert login_guard._declared(None, m) == want


def test_readback_stores_the_apikey_and_a_missing_file_or_key_fails(pilot):
    env = pilot("tautulli")
    assert not phase(env, "harvest", stage="readback", mode="install").ok
    put(env, "[General]\napi_key =\n")
    assert not phase(env, "harvest", stage="readback", mode="install").ok
    put(env)
    assert phase(env, "harvest", stage="readback", mode="install").ok
    assert env.key("tautulli", "api_key") == "tautulli-disk-key"


def test_configure_seeds_the_pbkdf2_login_once_with_one_restart(pilot):
    env = pilot("tautulli")
    put(env)
    res = phase(env, "configure", mode="reconcile")
    assert res.ok and res.cycled and stops(env) == 1
    t = text(env)
    assert ini_get(t, "General", "api_enabled") == "1" and ini_get(t, "General", "http_username") == "admin"
    assert ini_get(t, "General", "http_hashed_password") == "1"
    assert verify(ini_get(t, "General", "http_password"), env.key("tautulli", "admin_password"))
    again = phase(env, "configure", mode="reconcile")
    assert again.ok and stops(env) == 1 and not again.files_changed


def expose(env, exposure, **network):
    records.upsert_app(env.rt.db, "tautulli", options={"network": network} if network else {}, exposure=exposure,
                       auth_mode="app")  # fmt: skip


def proxied(env):
    return (ini_get(text(env), "General", "http_proxy") or "").strip('" ')


WEB = {"container": "main", "container_port": 8181, "proto": "tcp", "host_port": 8181}


def test_behind_traefik_the_login_lock_sees_the_real_client(pilot):
    env = pilot("tautulli")
    expose(env, "domain")
    put(env, BASE.replace("api_enabled = 0", "api_enabled = 1\nhttp_proxy = 0"))
    assert phase(env, "configure", mode="reconcile").ok
    assert proxied(env) == "1" and stops(env) == 1
    again = phase(env, "configure", mode="reconcile")
    assert again.ok and stops(env) == 1 and not again.files_changed


@pytest.mark.parametrize(("exposure", "network"), [
    ("lan", {}), ("internal", {}), ("domain", {"binds": [WEB]}), ("domain", {"attach": [{"network": "other"}]})])  # fmt: skip
def test_the_address_header_is_not_believed_while_there_is_a_way_past_traefik(pilot, exposure, network):
    env = pilot("tautulli")
    expose(env, exposure, **network)
    put(env)
    assert phase(env, "configure", mode="reconcile").ok
    assert proxied(env) == ""  # Tautulli's default: off


def test_a_moved_lan_port_is_not_published_on_a_domain_and_does_not_count(pilot):
    env = pilot("tautulli")
    expose(env, "domain", binds=[{**WEB, "auto": True}])
    assert alloc.desired_binds(env.rt.registry.get("tautulli"), {"network": {"binds": [{**WEB, "auto": True}]}},
                               "domain", env.rt.settings) == []  # fmt: skip
    put(env)
    assert phase(env, "configure", mode="reconcile").ok and proxied(env) == "1"


@pytest.mark.parametrize(("exposure", "network"), [("lan", {}), ("domain", {"binds": [WEB]})])
def test_opening_a_way_past_traefik_turns_stackhulls_value_off_again(pilot, exposure, network):
    env = pilot("tautulli")
    expose(env, "domain")
    put(env)
    assert phase(env, "configure", mode="reconcile").ok and proxied(env) == "1"
    put(env, text(env).replace("http_proxy = 1", 'http_proxy = "1"'))
    expose(env, exposure, **network)
    assert phase(env, "configure", mode="reconcile").ok and proxied(env) == "0"
    before = stops(env)
    put(env, text(env).replace("http_proxy = 0", "http_proxy = 1"))  # now the operator's, for a proxy of his own
    assert phase(env, "configure", mode="reconcile").ok
    assert proxied(env) == "1" and stops(env) == before


WAYS_IN = [("lan", {}), ("internal", {}), ("domain", {"binds": [WEB]}), ("domain", {"attach": [{"network": "other"}]})]


def behind_traefik(pilot):
    """A Tautulli that only Traefik reaches, with the value and the note StackHull sets there."""
    env = pilot("tautulli")
    expose(env, "domain")
    put(env)
    assert phase(env, "configure", mode="reconcile").ok
    assert proxied(env) == "1" and note(env).exists()
    return env


def note(env):
    return cfg(env).parent / naming.TAUTULLI_PROXY_ON


@pytest.mark.parametrize(("exposure", "network"), WAYS_IN)
@pytest.mark.parametrize("mode", ["redeploy", "install"])
def test_the_value_is_off_before_containers_start_with_another_way_in(pilot, exposure, network, mode):
    env = behind_traefik(pilot)
    before = stops(env)
    expose(env, exposure, **network)
    res = phase(env, "before_start", mode=mode)
    assert res.ok and res.status == "ok"
    assert proxied(env) == "0" and not note(env).exists() and stops(env) == before + 1
    assert phase(env, "before_start", mode=mode).ok and stops(env) == before + 1  # nothing left to do


def test_the_value_stays_on_before_a_start_while_traefik_is_the_only_way_in(pilot):
    env = behind_traefik(pilot)
    held, before = text(env), stops(env)
    assert phase(env, "before_start", mode="redeploy").ok
    assert text(env) == held and note(env).exists() and stops(env) == before


def test_before_a_start_an_operators_own_proxy_setting_is_left_alone(pilot):
    env = pilot("tautulli")
    expose(env, "lan")
    put(env, BASE.replace("api_enabled = 0", "api_enabled = 1\nhttp_proxy = 1"))
    held = text(env)
    assert phase(env, "before_start", mode="redeploy").ok
    assert text(env) == held and stops(env) == 0


def test_a_domain_backup_put_back_on_a_stopped_lan_app_is_off_before_it_starts(pilot):
    env = behind_traefik(pilot)
    backup = saved(env)
    expose(env, "lan")
    assert phase(env, "before_start", mode="redeploy").ok and proxied(env) == "0"
    env.rt.docker.stop_container("hull-tautulli")
    restore(env, backup)
    assert proxied(env) == "1"
    starts = len([c for c in env.rt.docker.calls if c.method == "start_container"])
    assert phase(env, "before_start", mode="redeploy").ok and proxied(env) == "0"
    assert len([c for c in env.rt.docker.calls if c.method == "start_container"]) == starts  # still stopped


def test_before_a_first_start_without_a_config_file_nothing_is_waited_for_or_written(pilot):
    env = behind_traefik(pilot)
    cfg(env).unlink()
    before = stops(env)
    expose(env, "lan")
    assert phase(env, "before_start", mode="redeploy").ok
    assert not cfg(env).exists() and not note(env).exists() and stops(env) == before


@pytest.mark.parametrize("mode", ["redeploy", "install"])
def test_the_value_is_off_before_a_start_while_there_is_no_container(pilot, mode):
    """An install onto a kept config folder, or a container somebody removed."""
    env = behind_traefik(pilot)
    expose(env, "lan")
    env.rt.docker.remove_container("hull-tautulli", force=True)
    before = len(env.rt.docker.calls)
    res = phase(env, "before_start", mode=mode)
    assert res.ok and res.status == "ok"
    assert proxied(env) == "0" and not note(env).exists()
    assert not {"stop_container", "start_container"} & {c.method for c in env.rt.docker.calls[before:]}


def test_a_start_docker_refuses_fails_configure_but_not_the_step_before_the_start(pilot):
    """On a shared VPN the tunnel is replaced first: only the `up` after the hook moves the app onto the new one."""
    env = behind_traefik(pilot)
    gone = DockerError(500, "joining network namespace of container: No such container: 0a1b2c")
    expose(env, "lan")
    env.rt.docker.fail_next("start_container", gone)
    assert phase(env, "before_start", mode="redeploy").ok
    assert proxied(env) == "0" and not note(env).exists()
    env.rt.docker.start_container("hull-tautulli")
    expose(env, "domain")
    env.rt.docker.fail_next("start_container", gone)
    assert not phase(env, "configure", mode="reconcile").ok  # nothing comes after it: the app would stay down


def test_an_operators_own_proxy_setting_survives_a_move_to_a_domain_and_back(pilot):
    env = pilot("tautulli")
    expose(env, "domain")
    put(env, BASE.replace("api_enabled = 0", "api_enabled = 1\nhttp_proxy = 1"))
    assert phase(env, "configure", mode="reconcile").ok
    expose(env, "lan")
    assert phase(env, "configure", mode="reconcile").ok and proxied(env) == "1"


def saved(env):
    """Return what a backup holds of the config folder: every file with its bytes."""
    root = cfg(env).parent
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def restore(env, files):
    """Put it back the way ``backups/restore.py`` does: the whole folder is swapped, nothing of the old one stays."""
    root = cfg(env).parent
    for old in [p for p in root.rglob("*") if p.is_file()]:
        old.unlink()
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)


def test_a_backup_from_a_domain_restored_on_lan_is_turned_off_again(pilot):
    env = pilot("tautulli")
    expose(env, "domain")
    put(env)
    assert phase(env, "configure", mode="reconcile").ok and proxied(env) == "1"
    backup = saved(env)
    expose(env, "lan")
    assert phase(env, "configure", mode="reconcile").ok and proxied(env) == "0"
    restore(env, backup)
    assert proxied(env) == "1"
    assert phase(env, "configure", mode="reconcile").ok and proxied(env) == "0"


def test_a_backup_with_the_operators_own_proxy_setting_stays_his(pilot):
    env = pilot("tautulli")
    expose(env, "domain")
    put(env, BASE.replace("api_enabled = 0", "api_enabled = 1\nhttp_proxy = 1"))
    backup = saved(env)
    put(env)  # he takes it out again and StackHull sets its own
    assert phase(env, "configure", mode="reconcile").ok and proxied(env) == "1"
    restore(env, backup)
    expose(env, "lan")
    assert phase(env, "configure", mode="reconcile").ok and proxied(env) == "1"


def test_an_update_brings_the_proxy_setting_to_an_older_install_once(pilot):
    """An install from before StackHull set it: neither an update nor an unchanged redeploy runs ``configure``."""
    env = pilot("tautulli")
    expose(env, "domain")
    put(env)
    assert phase(env, "post_update", {"main": "v2.19.0-ls250"}, mode="update").ok
    assert proxied(env) == "1" and stops(env) == 1
    keys = ("api_enabled", "http_username", "http_password")  # nothing but the proxy setting
    assert [ini_get(text(env), "General", k) for k in keys] == [ini_get(BASE, "General", k) for k in keys]
    again = phase(env, "post_update", {}, mode="update")
    assert again.ok and stops(env) == 1 and not again.files_changed
    expose(env, "lan")  # it is known as StackHull's value: a way past Traefik turns it off again
    assert phase(env, "configure", mode="reconcile").ok and proxied(env) == "0"


def test_an_update_leaves_the_operators_own_proxy_setting(pilot):
    env = pilot("tautulli")
    expose(env, "domain")
    put(env, BASE.replace("api_enabled = 0", "api_enabled = 1\nhttp_proxy = 1"))
    before = text(env)
    assert phase(env, "post_update", {"main": "v2.19.0-ls250"}, mode="update").status == "ok"
    assert text(env) == before and stops(env) == 0
    expose(env, "lan")  # still his: not taken back
    assert phase(env, "post_update", {}, mode="update").status == "ok" and proxied(env) == "1"


@pytest.mark.parametrize(("exposure", "network"), [
    ("lan", {}), ("internal", {}), ("domain", {"binds": [WEB]}), ("domain", {"attach": [{"network": "other"}]})])  # fmt: skip
def test_an_update_does_not_set_it_while_there_is_a_way_past_traefik(pilot, exposure, network):
    env = pilot("tautulli")
    expose(env, exposure, **network)
    put(env)
    assert phase(env, "post_update", {"main": "v2.19.0-ls250"}, mode="update").status == "ok"  # it ran
    assert text(env) == BASE and stops(env) == 0


def test_a_fresh_installs_quoted_empty_login_is_seeded_too(pilot):
    # Tautulli writes http_password = "" (two quote characters), which must not read as an operator's password
    env = pilot("tautulli")
    put(env, BASE.replace("http_username =", 'http_username = ""').replace("http_password =", 'http_password = ""'))
    res = phase(env, "configure", mode="reconcile")
    assert res.ok and res.cycled
    t = text(env)
    assert ini_get(t, "General", "http_username") == "admin"
    assert verify(ini_get(t, "General", "http_password"), env.key("tautulli", "admin_password"))


def test_an_operators_own_password_is_kept(pilot):
    env = pilot("tautulli")
    put(env, BASE.replace("http_password =", "http_password = theirs").replace("api_enabled = 0", "api_enabled = 1"))
    assert phase(env, "configure", mode="reconcile").ok
    assert ini_get(text(env), "General", "http_password") == "theirs" and stops(env) == 0


GENERATED = "PBKDF2$sha256$600000$c2FsdHNhbHRzYWx0$Z2VuZXJhdGVkZ2VuZXJhdGVkZ2VuZXI="  # random, nobody's password


def generated(pw=GENERATED):
    """What Tautulli v2.19 writes on a fresh start: user ``tautulli`` and a random hash it also keeps."""
    login = f"http_username = tautulli\nhttp_password = {pw}\nhttp_hashed_password = 1\nhttp_generated_password = {pw}\n"
    return BASE.replace("api_enabled = 0", "api_enabled = 1").replace("http_username =\nhttp_password =\n", login)


def in_use(env):
    return env.rt.secrets.meta("tautulli.admin_password").in_use


def blank(t, key):
    return not (ini_get(t, "General", key) or "").strip("\"' ")


def test_a_generated_first_run_password_is_replaced_by_ours_and_marked_applied(pilot):
    """v2.19 sets http_username=tautulli and a random hash copied into http_generated_password."""
    env = pilot("tautulli")
    put(env, generated())
    t = text(env)
    assert ini_get(t, "General", "http_password") == ini_get(t, "General", "http_generated_password") == GENERATED
    env.rt.secrets.generate("tautulli.admin_password", kind="password", owner_app="tautulli")  # unconfirmed
    res = phase(env, "configure", mode="reconcile")
    assert res.ok and res.cycled and stops(env) == 1
    t = text(env)
    assert ini_get(t, "General", "http_username") == "admin" and ini_get(t, "General", "http_hashed_password") == "1"
    assert verify(ini_get(t, "General", "http_password"), env.key("tautulli", "admin_password"))
    assert blank(t, "http_generated_password") and GENERATED not in t
    assert in_use(env) is True
    again = phase(env, "configure", mode="reconcile")  # ours now: nothing to cycle
    assert again.ok and stops(env) == 1 and not again.files_changed


def test_a_quoted_generated_password_is_unclaimed_too(pilot):
    env = pilot("tautulli")
    put(env, generated(f'"{GENERATED}"'))
    assert phase(env, "configure", mode="reconcile").ok
    t = text(env)
    assert verify(ini_get(t, "General", "http_password"), env.key("tautulli", "admin_password"))
    assert blank(t, "http_generated_password")


def test_an_operators_password_beside_a_generated_one_is_kept(pilot):
    """The operator changed the password in Tautulli's settings, so it no longer equals http_generated_password."""
    env = pilot("tautulli")
    put(env, generated().replace(f"http_password = {GENERATED}", "http_password = theirs"))
    env.rt.secrets.generate("tautulli.admin_password", kind="password", owner_app="tautulli")  # unconfirmed
    assert phase(env, "configure", mode="reconcile").ok
    t = text(env)
    assert ini_get(t, "General", "http_password") == "theirs" and ini_get(t, "General", "http_username") == "tautulli"
    assert ini_get(t, "General", "http_generated_password") == GENERATED and stops(env) == 0
    assert in_use(env) is False


def test_an_older_image_without_the_generated_key_gets_none_added(pilot):
    env = pilot("tautulli")
    put(env)
    assert phase(env, "configure", mode="reconcile").ok
    assert ini_get(text(env), "General", "http_generated_password") is None


def test_rotate_clears_the_generated_password_notice(pilot):
    env = pilot("tautulli")
    put(env, generated())
    env.rt.secrets.set("tautulli.admin_password", "rotated-pw", kind="password", owner_app="tautulli")
    assert phase(env, "harvest", stage="rotate", mode="install").ok
    t = text(env)
    assert verify(ini_get(t, "General", "http_password"), "rotated-pw") and blank(t, "http_generated_password")


def legacy_hash(password, salt=b"0123456789abcdef"):
    """The hash StackHull wrote before the fix: base64 salt in the string, but PBKDF2 over the decoded salt bytes."""
    key = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000, 24)
    return f"PBKDF2$sha256$600000${base64.b64encode(salt).decode()}${base64.b64encode(key).decode()}"


def test_the_seeded_hash_is_one_tautulli_itself_accepts():
    """The old hash used the decoded salt, so Tautulli's check_hash refused every StackHull-written password."""
    h = tautulli_pbkdf2("a-password")
    assert verify(h, "a-password") and not verify(h, "another") and tautulli_verify("a-password", h)
    assert not tautulli_verify("another", h) and not tautulli_verify_legacy("a-password", h)


def test_the_legacy_form_is_told_apart_from_tautulli_s():
    old = legacy_hash("a-password")
    assert not verify(old, "a-password") and not tautulli_verify("a-password", old)
    assert tautulli_verify_legacy("a-password", old) and not tautulli_verify_legacy("another", old)
    for junk in ("", "x", "PBKDF2$sha256$x$a$b", "PBKDF2$sha256$1$a$"):
        assert not tautulli_verify("a-password", junk) and not tautulli_verify_legacy("a-password", junk)


def test_a_hash_cs_wrote_the_old_way_is_ours_and_is_rewritten(pilot):
    env = pilot("tautulli")
    put(env, BASE.replace("api_enabled = 0", "api_enabled = 1"))
    assert phase(env, "configure", mode="reconcile").ok
    pw = env.key("tautulli", "admin_password")
    put(env, text(env).replace(ini_get(text(env), "General", "http_password"), legacy_hash(pw)))
    before = stops(env)
    res = phase(env, "configure", mode="reconcile")
    assert res.ok and stops(env) == before + 1
    t = text(env)
    assert verify(ini_get(t, "General", "http_password"), pw) and ini_get(t, "General", "http_username") == "admin"
    assert env.rt.secrets.meta("tautulli.admin_password").in_use is True
    again = phase(env, "configure", mode="reconcile")
    assert again.ok and stops(env) == before + 1 and not again.files_changed


def test_rotate_rewrites_the_hash(pilot):
    env = pilot("tautulli")
    put(env)
    phase(env, "configure", mode="reconcile")
    env.rt.secrets.set("tautulli.admin_password", "rotated-pw", kind="password", owner_app="tautulli")
    assert phase(env, "harvest", stage="rotate", mode="install").ok
    assert verify(ini_get(text(env), "General", "http_password"), "rotated-pw")


def test_first_sync_fills_the_pms_slot_and_matches_the_golden(pilot):
    env = pilot("tautulli", "plex")
    put(env)
    assert [r.status for r in run(env).results] == ["ok"]
    t = text(env)
    pms = {k: ini_get(t, "PMS", k) for k in ("pms_ip", "pms_port", "pms_ssl", "pms_is_remote", "pms_url",
                                              "pms_token", "pms_identifier")}
    assert (pms["pms_ip"], pms["pms_port"], pms["pms_url"]) == ("plex", "32400", "http://plex:32400")
    assert pms["pms_token"] == env.key("plex", "token") and pms["pms_identifier"] == env.plex.machine
    assert ini_get(t, "General", "first_run_complete") == "1"
    golden("tautulli_pms_slot", {**pms, "pms_token": "<token>", "pms_identifier": "<machineIdentifier>"})


def test_second_sync_writes_and_restarts_nothing(pilot):
    env = pilot("tautulli", "plex")
    put(env)
    run(env)
    before, body = stops(env), text(env)
    assert run(env).writes_total == 0 and stops(env) == before and text(env) == body


def test_a_foreign_plex_slot_is_a_conflict_and_left_alone(pilot):
    env = pilot("tautulli", "plex")
    own = BASE.replace("pms_ip =", "pms_ip = 192.0.2.7")
    put(env, own)
    res = run(env).results[0]
    assert res.status != "ok" and text(env) == own and stops(env) == 0


def test_take_over_overwrites_a_foreign_plex_slot(pilot):
    env = pilot("tautulli", "plex")
    put(env, BASE.replace("pms_ip =", "pms_ip = 192.0.2.7"))
    assert run(env, takeover=True).results[0].status == "ok"
    t = text(env)
    assert ini_get(t, "PMS", "pms_ip") == "plex" and ini_get(t, "PMS", "pms_token")


def test_unlink_clears_the_slot_only_while_it_names_the_provider(pilot):
    env = pilot("tautulli", "plex")
    put(env)
    run(env)
    assert ini_get(text(env), "PMS", "pms_ip") == "plex"
    assert unlink(LinkCtx(env.rt), rows(env.rt)[0]) is None
    t = text(env)
    assert ini_get(t, "PMS", "pms_ip") == "" and ini_get(t, "PMS", "pms_token") == ""


def tautulli_saves(t):
    """What a running Tautulli does to the file when it saves its config: an empty value is written as ``""``."""
    return re.sub(r"(?m)^(\w+) =[ \t]*$", r'\1 = ""', t)


def test_a_quoted_empty_slot_is_free_and_gets_the_provider(pilot):
    """Tautulli wrote ``pms_ip = ""`` after our unlink; that is not the operator's slot."""
    env = pilot("tautulli", "plex")
    put(env, tautulli_saves(BASE))
    assert ini_get(text(env), "PMS", "pms_ip") == '""'
    assert [r.status for r in run(env).results] == ["ok"]
    t = text(env)
    assert ini_get(t, "PMS", "pms_ip") == "plex" and ini_get(t, "PMS", "pms_token") == env.key("plex", "token")
    assert ini_get(t, "General", "first_run_complete") == "1"


def test_a_quoted_alias_is_ours_for_link_and_unlink(pilot):
    env = pilot("tautulli", "plex")
    put(env, BASE.replace("pms_ip =", 'pms_ip = "plex"'))
    assert [r.status for r in run(env).results] == ["ok"]
    assert ini_get(text(env), "PMS", "pms_ip") == "plex"
    put(env, text(env).replace("pms_ip = plex", 'pms_ip = "plex"'))
    assert unlink(LinkCtx(env.rt), rows(env.rt)[0]) is None
    t = text(env)
    assert ini_get(t, "PMS", "pms_ip") == "" and ini_get(t, "PMS", "pms_token") == ""


def test_a_quoted_foreign_slot_is_still_a_conflict_with_the_raw_value(pilot):
    env = pilot("tautulli", "plex")
    own = BASE.replace("pms_ip =", 'pms_ip = "192.0.2.10"')
    put(env, own)
    res = run(env).results[0]
    assert res.status != "ok" and text(env) == own and stops(env) == 0
    assert '"192.0.2.10"' in str(res.error)


def test_link_unlink_tautulli_save_link_round_trip_is_ok(pilot):
    """The real-host sequence: Plex removed, Tautulli saves its config, Plex installed again."""
    env = pilot("tautulli", "plex")
    put(env)
    assert [r.status for r in run(env).results] == ["ok"]
    assert unlink(LinkCtx(env.rt), rows(env.rt)[0]) is None
    put(env, tautulli_saves(text(env)))
    assert ini_get(text(env), "PMS", "pms_ip") == '""'
    assert [r.status for r in run(env).results] == ["ok"]
    assert ini_get(text(env), "PMS", "pms_ip") == "plex"


def test_readback_of_a_quoted_empty_api_key_fails(pilot):
    env = pilot("tautulli")
    put(env, '[General]\napi_key = ""\n')
    assert not phase(env, "harvest", stage="readback", mode="install").ok


def test_readback_waits_for_a_config_file_the_app_writes_a_little_late(pilot, monkeypatch, fake_config_wait):
    """The file appears after the health probe passes; the wait is on the fake clock."""
    from stackhull.links import formats

    env = pilot("tautulli")
    ticks = []

    def late_sleep(seconds):
        ticks.append(seconds)
        fake_config_wait[0] += seconds
        if len(ticks) == 2:
            put(env)

    monkeypatch.setattr(formats, "_sleep", late_sleep)
    assert phase(env, "harvest", stage="readback", mode="install").ok
    assert len(ticks) == 2 and env.key("tautulli", "api_key") == "tautulli-disk-key"


def test_readback_still_fails_with_the_old_message_after_the_bounded_wait(pilot, fake_config_wait):
    env = pilot("tautulli")
    res = phase(env, "harvest", stage="readback", mode="install")
    assert not res.ok and "config.ini is not there yet" in str(res.error) and fake_config_wait[0] >= 60


# -- Jellyfin is a media server, but Tautulli's slot is Plex's ------------------------------------


def test_with_a_jellyfin_provider_the_slot_is_a_clear_note_and_the_config_is_untouched(pilot):
    env = pilot("tautulli", "jellyfin")
    assert hookctx.run_phase(LinkCtx(env.rt), "jellyfin", "harvest", stage="readback").ok
    report = run(env)
    (res,) = [r for r in report.results if r.consumer == "tautulli"]
    assert (res.capability, res.status, res.writes) == ("media-server", "checklist", 0)
    assert "Tautulli works with Plex only" in (res.error or "")
    assert not cfg(env).exists()  # the guard runs before the token read and before the config edit


def test_plex_is_preferred_when_both_media_servers_are_installed(pilot):
    env = pilot("tautulli", "plex", "jellyfin")
    run(env)
    got = {r["provider"] for r in rows(env.rt)
           if r["consumer"] == "tautulli" and r["capability"] == "media-server"}  # fmt: skip
    assert got == {"plex"}
