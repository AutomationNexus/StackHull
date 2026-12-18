"""``GET /api/observe/agents/{id}/config`` and ``hull observe agent config|bundle``: hub only, no secret, safe writes."""

from __future__ import annotations

import os
import stat

import pytest
from test_cli_client import Fake, jdoc, run_with

from stackhull.core import observe_checks
from stackhull.observe import tokens

AGENTS = "/api/observe/agents"
AGENT = {"id": "pve-a", "name": "Proxmox A", "kind": "node", "site": "home",
         "ingest_url": "https://hub.example.com",
         "scrape": [{"id": "ha", "kind": "ha", "address": "10.0.0.7", "auth": "bearer"}]}  # fmt: skip
POSIX = pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")


@pytest.fixture
def hub(papi, monkeypatch):
    monkeypatch.setattr(observe_checks, "RECEIVER_READY", True)
    papi.rt.store.update("federation", {"role": "hub"}, actor="operator")
    return papi


def test_config_route_renders_the_bundle_and_never_a_minted_token(hub):
    c = hub.client()
    assert c.post(AGENTS, json=AGENT).status_code == 201
    minted = tokens.mint(hub.rt.db, "pve-a")
    r = c.get(f"{AGENTS}/pve-a/config")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ingest_url"] == "https://hub.example.com" and body["kind"] == "node"
    assert 'credentials = sys.env("HULL_INGEST_TOKEN")' in body["config"]
    modes = {f["name"]: f["mode"] for f in body["files"]}
    assert modes["hull.env"] == "0600" and modes["config.alloy"] == "0644"
    assert minted.token not in r.text


def test_config_route_is_hub_only_and_404s_an_unknown_agent(hub, papi):
    c = hub.client()
    assert c.get(f"{AGENTS}/nope/config").status_code == 404
    c.post(AGENTS, json=AGENT)
    papi.rt.store.update("federation", {"role": "off"}, actor="operator")
    assert c.get(f"{AGENTS}/pve-a/config").status_code == 409


def test_config_route_without_any_ingest_url_is_a_conflict(hub):
    c = hub.client()
    hub.rt.store.update("edge", {"domain": None}, actor="operator")
    c.post(AGENTS, json={k: v for k, v in AGENT.items() if k != "ingest_url"})
    r = c.get(f"{AGENTS}/pve-a/config")
    assert r.status_code == 409 and "ingest_url" in r.text


CONFIG = {"agent_id": "pve-a", "kind": "node", "ingest_url": "https://hub.example.com",
          "config": "// config\n", "files": [
              {"name": "config.alloy", "mode": "0644", "content": "// config\n"},
              {"name": "hull.env", "mode": "0600", "content": "HULL_INGEST_TOKEN=\n"},
              {"name": "alloy.service.d/hull.conf", "mode": "0644", "content": "[Service]\n"},
              {"name": "hull-backup-metrics", "mode": "0755", "content": "#!/usr/bin/python3\n"}]}  # fmt: skip


def _fake(doc=CONFIG):
    return Fake({("GET", f"{AGENTS}/pve-a/config"): [jdoc(doc)] * 3})


def test_config_prints_the_config_alone(cli, capsys):
    assert run_with(cli, _fake(), "observe", "agent", "config", "pve-a") == 0
    assert capsys.readouterr().out == "// config\n"


def test_bundle_writes_every_file(cli, tmp_path, capsys):
    out = tmp_path / "bundle"
    assert run_with(cli, _fake(), "observe", "agent", "bundle", "pve-a", "--out", str(out)) == 0
    assert (out / "hull.env").read_text(encoding="utf-8") == "HULL_INGEST_TOKEN=\n"
    assert (out / "alloy.service.d" / "hull.conf").read_bytes() == b"[Service]\n"  # LF, also on Windows
    assert "wrote 4 files" in capsys.readouterr().out


@POSIX
def test_bundle_sets_each_mode_whatever_the_umask(cli, tmp_path):
    old = os.umask(0o077)
    try:
        assert run_with(cli, _fake(), "observe", "agent", "bundle", "pve-a", "--out", str(tmp_path / "b")) == 0
    finally:
        os.umask(old)
    modes = {p.name: stat.S_IMODE(p.stat().st_mode) for p in (tmp_path / "b").rglob("*") if p.is_file()}
    assert modes == {"config.alloy": 0o644, "hull.env": 0o600, "hull.conf": 0o644, "hull-backup-metrics": 0o755}


def test_bundle_refuses_a_non_empty_directory_unless_forced(cli, tmp_path, capsys):
    (tmp_path / "keep.txt").write_text("x", encoding="utf-8")
    (tmp_path / "hull.env").write_text("HULL_INGEST_TOKEN=old\n", encoding="utf-8")
    fake = _fake()
    assert run_with(cli, fake, "observe", "agent", "bundle", "pve-a", "--out", str(tmp_path)) == 2
    assert fake.calls == [] and "not empty" in capsys.readouterr().err
    assert run_with(cli, _fake(), "observe", "agent", "bundle", "pve-a", "--out", str(tmp_path), "--force") == 0
    assert (tmp_path / "hull.env").read_text(encoding="utf-8") == "HULL_INGEST_TOKEN=\n"
    assert (tmp_path / "keep.txt").exists()


@POSIX
def test_bundle_force_replaces_a_symlink_instead_of_following_it(cli, tmp_path):
    victim = tmp_path / "victim"
    victim.write_text("untouched", encoding="utf-8")
    out = tmp_path / "b"
    out.mkdir()
    (out / "hull.env").symlink_to(victim)
    assert run_with(cli, _fake(), "observe", "agent", "bundle", "pve-a", "--out", str(out), "--force") == 0
    assert victim.read_text(encoding="utf-8") == "untouched" and not (out / "hull.env").is_symlink()


@pytest.mark.parametrize("name", ["../escape", "/etc/passwd", "a/../../b", "a/b/c", ".hidden"])
def test_bundle_refuses_a_file_name_outside_the_directory(cli, tmp_path, name):
    doc = {**CONFIG, "files": [{"name": name, "mode": "0644", "content": "x"}]}
    assert run_with(cli, _fake(doc), "observe", "agent", "bundle", "pve-a", "--out", str(tmp_path / "b")) == 2
    assert not (tmp_path / "escape").exists()
