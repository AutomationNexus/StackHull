"""An adopted v1 crossseed config keeps its dirs, the client link keeps or creates its link dir, no client stays valid."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from _links_helpers import LinkCtx, own_data_source

from stackhull.lifecycle import hookctx
from stackhull.links import crossseed as cfg
from stackhull.links import reconcile
from stackhull.links.reconcile import sync

V1 = """module.exports = {
  apiKey: "%s",
  dataDirs: ["/homeserver/data/media/tv", "/homeserver/data/media/movies"],
  linkDirs: ["/homeserver/data/torrents/cross-seed"],
  seasonFromEpisodes: 0.8,
  torrentClients: ["qbittorrent:http://admin:pw@Qbittorrent:8080"],
  action: "inject",
};
""" % ("k" * 32)
V1_NO_LINK = V1.replace('  linkDirs: ["/homeserver/data/torrents/cross-seed"],\n', "")


@pytest.fixture
def env(pilot, monkeypatch):
    e = pilot("crossseed", "qbittorrent", "sonarr", "prowlarr")
    monkeypatch.setattr(reconcile, "_restart", lambda st, consumer: None)
    e.file = e.dir("crossseed") / "config.js"
    e.text = lambda: e.file.read_text(encoding="utf-8")
    e.block = lambda: cfg.parse(e.text())
    e.data = Path(e.rt.settings.paths.data_root)
    return e


def configure(env, text):
    env.file.parent.mkdir(parents=True, exist_ok=True)
    env.file.write_text(text, encoding="utf-8")
    assert hookctx.run_phase(LinkCtx(env.rt), "crossseed", "configure", mode="install").ok


def qbit(env):
    (res,) = [r for r in sync(LinkCtx(env.rt), {"provider": "qbittorrent"}).results if r.consumer == "crossseed"]
    return res


def unlink_qbit(env):
    (link,) = [r for r in reconcile.rows(env.rt) if r["consumer"] == "crossseed" and r["capability"] == "torrent-client"]
    assert reconcile.unlink(LinkCtx(env.rt), link) is None


def test_the_split_block_takes_v1s_literal_dirs_and_shadows_season_with_null(env):
    configure(env, V1)
    b = env.block()
    assert b["dataDirs"] == ["/homeserver/data/media/tv", "/homeserver/data/media/movies"]
    assert b["linkDirs"] == ["/homeserver/data/torrents/cross-seed"]
    assert b["torrentClients"] == [] and b[cfg.SEASON] is None  # startable with no client (scope 3)
    assert "seasonFromEpisodes: 0.8" in env.text()  # the operator's value stays in ``user``


def test_the_link_keeps_v1s_link_dir_and_lets_the_operators_season_apply(env):
    configure(env, V1)
    assert qbit(env).status == "ok"
    b = env.block()
    assert b["linkDirs"] == ["/homeserver/data/torrents/cross-seed"] and cfg.SEASON not in b
    unlink_qbit(env)
    b = env.block()
    assert b["linkDirs"] == ["/homeserver/data/torrents/cross-seed"]  # an adopted list survives the unlink
    assert b["action"] == "save" and b[cfg.SEASON] is None


def test_without_a_link_dir_the_link_creates_it_as_the_app_user(env, monkeypatch):
    shutil.rmtree(env.data / cfg.LINK_SUBDIR)
    owners = []
    monkeypatch.setattr(cfg, "CHOWN", lambda fd_or_path, uid, gid, **kw: owners.append((uid, gid)))
    configure(env, V1_NO_LINK)
    res = qbit(env)
    assert res.status == "ok", res.error
    s = env.rt.settings.media
    assert (env.data / cfg.LINK_SUBDIR).is_dir() and owners == [(s.puid, s.pgid)]
    assert env.block()["linkDirs"] == [cfg.LINK_DIR]
    unlink_qbit(env)
    assert env.block()["linkDirs"] == []  # StackHull's own LINK_DIR goes back to []


def test_a_link_dir_that_cannot_be_created_fails_the_link_naming_it(env):
    shutil.rmtree(env.data / cfg.LINK_SUBDIR)
    (env.data / cfg.LINK_SUBDIR).write_text("in the way", encoding="utf-8")
    configure(env, V1_NO_LINK)
    res = qbit(env)
    assert res.status == "error"
    assert cfg.LINK_SUBDIR in res.error and cfg.LINK_DIR in res.error
    assert env.block()["torrentClients"] == []  # the block was not changed


def test_the_link_dir_is_made_in_the_apps_own_data_source(env, tmp_path):
    shutil.rmtree(env.data / cfg.LINK_SUBDIR)
    own = tmp_path / "own"
    own.mkdir()
    own_data_source(env, "crossseed", own)
    configure(env, V1_NO_LINK)
    res = qbit(env)
    assert res.status == "ok", res.error
    assert (own / cfg.LINK_SUBDIR).is_dir() and not (env.data / cfg.LINK_SUBDIR).exists()
    assert env.block()["linkDirs"] == [cfg.LINK_DIR]  # the path in the container stays


def test_an_absent_own_data_source_fails_the_link_naming_it(env, tmp_path):
    own_data_source(env, "crossseed", tmp_path / "own")
    configure(env, V1_NO_LINK)
    res = qbit(env)
    assert res.status == "error" and f"own/{cfg.LINK_SUBDIR}" in res.error
    assert not (tmp_path / "own").exists() and env.block()["torrentClients"] == []


def test_a_reinstall_on_an_own_data_source_makes_the_link_dir_the_kept_config_names(env, tmp_path):
    configure(env, V1_NO_LINK)
    assert qbit(env).status == "ok"
    before = env.text()  # a removal keeps the file as it is, ``linkDirs`` included
    own = tmp_path / "own"
    own.mkdir()
    own_data_source(env, "crossseed", own)
    assert hookctx.run_phase(LinkCtx(env.rt), "crossseed", "pre_install", mode="install").ok
    assert (own / cfg.LINK_SUBDIR).is_dir() and env.text() == before


def test_a_reinstall_back_on_the_data_root_makes_the_link_dir_the_kept_config_names(env, tmp_path):
    shutil.rmtree(env.data / cfg.LINK_SUBDIR)  # an adopted v1 data root never had it
    own = tmp_path / "own"
    own.mkdir()
    default = env.rt.settings
    own_data_source(env, "crossseed", own)
    configure(env, V1_NO_LINK)
    assert qbit(env).status == "ok"
    before = env.text()
    env.rt.settings = default
    assert hookctx.run_phase(LinkCtx(env.rt), "crossseed", "pre_install", mode="install").ok
    assert (env.data / cfg.LINK_SUBDIR).is_dir() and env.text() == before


def test_a_reinstall_leaves_a_link_the_operator_put_there_alone(env, monkeypatch):
    configure(env, V1_NO_LINK)
    assert qbit(env).status == "ok"
    where = env.data / cfg.LINK_SUBDIR
    monkeypatch.setattr("os.path.islink", lambda p: str(p) == str(where))  # Windows cannot make one unprivileged
    monkeypatch.setattr(cfg, "ensure_link_dir", lambda *a: pytest.fail("touched the link"))
    assert hookctx.run_phase(LinkCtx(env.rt), "crossseed", "pre_install", mode="install").ok


@pytest.mark.parametrize("kept", [None, V1_NO_LINK, V1], ids=["fresh", "no link dir", "v1's own link dir"])
def test_an_install_whose_config_does_not_name_the_link_dir_creates_nothing(env, kept):
    shutil.rmtree(env.data / cfg.LINK_SUBDIR)
    if kept:
        configure(env, kept)
    before = sorted(p.relative_to(env.data) for p in env.data.rglob("*"))
    assert hookctx.run_phase(LinkCtx(env.rt), "crossseed", "pre_install", mode="install").ok
    assert sorted(p.relative_to(env.data) for p in env.data.rglob("*")) == before


def test_a_fresh_install_has_no_season_key(env):
    assert hookctx.run_phase(LinkCtx(env.rt), "crossseed", "pre_install", mode="install").ok
    assert cfg.SEASON not in env.block()
