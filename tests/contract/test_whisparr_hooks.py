"""WP-27a: whisparr's hooks against the in-process fakes (same Servarr shape as radarr, own category and key)."""

from __future__ import annotations

from pathlib import Path

from _links_helpers import LinkCtx
from asserts import assert_literal_secret

from stackhull.apps.manifest import load_manifest
from stackhull.lifecycle import hookctx
from stackhull.lifecycle.hooks import V1App
from stackhull.links.reconcile import sync


BUNDLED = Path(__file__).parents[2] / "src" / "stackhull" / "apps"


def run(env, **kw):
    return sync(LinkCtx(env.rt), **kw)


def phase(env, name, **kw):
    return hookctx.run_phase(LinkCtx(env.rt), "whisparr", name, **kw)


def test_manifest_preseed_env_ports_and_snapshot():
    m = load_manifest(BUNDLED / "whisparr" / "app.yml")
    secrets = {s.name: s for s in m.secrets}
    assert secrets["api_key"].env == "WHISPARR__AUTH__APIKEY" and secrets["api_key"].harvest == "preseed"
    assert m.own_login and "config/logs.db*" in m.snapshot.exclude and m.snapshot.sqlite == ("config/whisparr.db",)
    assert [str(p.capability) for p in m.provides] == ["arr:adult"]


def test_qbit_client_uses_the_whisparr_category_and_a_second_sync_writes_nothing(pilot):
    env = pilot("whisparr", "qbittorrent")
    assert [r.status for r in run(env).results] == ["ok"]
    (entry,) = env.whisparr.items.values()
    fields = {f["name"]: f["value"] for f in entry["fields"]}
    assert (fields["host"], fields["movieCategory"]) == ("qbittorrent", "whisparr")
    assert_literal_secret(fields["password"])
    assert env.qb.categories["whisparr"] == "/homeserver/data/torrents/whisparr"
    before = (env.whisparr.writes, env.qb.writes)
    assert run(env).writes_total == 0 and (env.whisparr.writes, env.qb.writes) == before


def test_configure_sets_forms_login_and_password_only_when_needed(pilot):
    env = pilot("whisparr")
    assert phase(env, "configure", mode="reconcile").ok
    assert env.whisparr.host["authenticationMethod"] == "forms"
    assert env.whisparr.host["authenticationRequired"] == "enabled"
    env.whisparr.host["username"] = "admin"
    assert phase(env, "configure", mode="reconcile").writes == 0 and len(env.whisparr.host_puts) == 1


def test_readback_and_adopt_use_config_xml(pilot):
    env = pilot("whisparr")
    xml = env.dir("whisparr") / "config.xml"
    xml.write_text("<Config><ApiKey>disk-key-w</ApiKey></Config>", encoding="utf-8")
    env.whisparr.key = "disk-key-w"
    assert phase(env, "harvest", stage="readback", mode="install").ok
    assert env.key("whisparr", "api_key") == "disk-key-w"
    res = hookctx.run_phase(LinkCtx(env.rt), "whisparr", "adopt", V1App("whisparr", "/old", {}, "sha256:0"), mode="adopt")
    assert res.ok and res.value.secrets_adopted == ["api_key"]
