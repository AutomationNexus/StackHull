"""The ``cs pack`` verb: parser wiring, add/list/trust/remove over a temp state dir."""

from __future__ import annotations

import argparse
import json
import os
from types import SimpleNamespace

import pytest
from _lifecycle_helpers import write_app

from stackhull.apps import packs
from stackhull.cli.commands import pack
from stackhull.cli.parser import build_parser
from stackhull.lifecycle import records

PACK = "mypack"
APP = "papp"


@pytest.fixture(autouse=True)
def clean_modes(monkeypatch):
    """Windows reports every file group/other-writable, which the POSIX-only ownership walk refuses."""
    if os.name != "posix":
        monkeypatch.setattr(packs, "_chain", lambda *a, **k: None)
        monkeypatch.setattr(packs, "_tree", lambda *a, **k: None)


def make_pack(tmp_path, *, version="0.1.0", description="Test pack."):
    """Write a minimal pack directory (``pack.yml`` plus one app manifest) under ``tmp_path``."""
    root = tmp_path / "src" / PACK
    write_app(root / "apps", APP)
    (root / "pack.yml").write_text(
        f"id: {PACK}\nname: My apps\nversion: {version}\ndescription: {description}\napps: [{APP}]\n",
        encoding="utf-8",
    )
    return root


class FakeRegistry:
    """The small slice of ``Registry`` the verb reads: every bundled id is reserved."""

    def __init__(self, ids=("traefik",)):
        self._apps = {i: SimpleNamespace(id=i) for i in ids}

    def all(self):
        return tuple(self._apps[i] for i in sorted(self._apps))

    def source_of(self, app_id):
        return "bundled"


def make_rt(state_dir, db):
    root = state_dir.root / "packs"
    root.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(paths=SimpleNamespace(packs=root), registry=FakeRegistry(), db=db)


def invoke(rt, action, **kw):
    return pack.pack_cmd(rt, SimpleNamespace(action=action, **kw))


def test_the_parser_exposes_add_list_trust_and_remove():
    parser = build_parser()
    top = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    verbs = next(a for a in top.choices["pack"]._actions if isinstance(a, argparse._SubParsersAction))
    assert list(verbs.choices) == ["add", "list", "trust", "remove"]
    ns = parser.parse_args(["pack", "add", "/tmp/mypack", "--replace", "--yes"])
    assert (ns.command, ns.action, ns.path, ns.replace, ns.yes) == ("pack", "add", "/tmp/mypack", True, True)
    assert parser.parse_args(["pack", "list", "--json"]).json is True
    assert parser.parse_args(["pack", "trust", "mypack", "--yes"]).pack == "mypack"
    assert parser.parse_args(["pack", "remove", "mypack"]).pack == "mypack"


def test_add_with_yes_installs_and_records_the_trust(state_dir, fresh_db, tmp_path):
    db = fresh_db(state_dir.db)
    rt = make_rt(state_dir, db)
    src = make_pack(tmp_path)
    assert invoke(rt, "add", path=str(src), replace=False, yes=True) == 0
    installed = rt.paths.packs / PACK
    assert (installed / "pack.yml").is_file() and (installed / "apps" / APP / "app.yml").is_file()
    digest = packs.pack_digest(installed)
    assert packs.read_trust(rt.paths.packs) == {PACK: digest}
    state = packs.load_packs(rt.paths.packs, bundled_ids={"traefik"})
    assert [p.id for p in state.packs] == [PACK] and state.problems == ()
    assert state.manifests[APP].id == APP
    db.close()


def test_a_bad_path_is_a_usage_error(tmp_path, state_dir, fresh_db):
    db = fresh_db(state_dir.db)
    rt = make_rt(state_dir, db)
    assert invoke(rt, "add", path=str(tmp_path / "missing"), replace=False, yes=True) == 2
    bad = tmp_path / "notes.txt"
    bad.write_text("x", encoding="utf-8")
    assert invoke(rt, "add", path=str(bad), replace=False, yes=True) == 2
    db.close()


def test_list_prints_each_pack_with_the_short_hash_and_apps(state_dir, fresh_db, tmp_path, capsys):
    db = fresh_db(state_dir.db)
    rt = make_rt(state_dir, db)
    src = make_pack(tmp_path)
    assert invoke(rt, "add", path=str(src), replace=False, yes=True) == 0
    capsys.readouterr()
    assert invoke(rt, "list", json=False) == 0
    out, err = capsys.readouterr()
    digest = packs.pack_digest(rt.paths.packs / PACK)
    assert out.splitlines() == [f"{PACK} 0.1.0 ({digest[:12]}) apps: {APP}"]
    assert err == ""
    assert invoke(rt, "list", json=True) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["problems"] == [] and [p["id"] for p in doc["packs"]] == [PACK]
    assert doc["packs"][0]["apps"] == [APP] and doc["packs"][0]["sha256"] == digest
    db.close()


def test_trust_records_a_changed_pack(state_dir, fresh_db, tmp_path):
    db = fresh_db(state_dir.db)
    rt = make_rt(state_dir, db)
    src = make_pack(tmp_path)
    assert invoke(rt, "add", path=str(src), replace=False, yes=True) == 0
    installed = rt.paths.packs / PACK
    before = packs.read_trust(rt.paths.packs)[PACK]
    (installed / "pack.yml").write_text(
        f"id: {PACK}\nname: My apps\nversion: 0.1.1\ndescription: Changed.\napps: [{APP}]\n",
        encoding="utf-8",
    )
    changed = packs.pack_digest(installed)
    assert changed != before and packs.read_trust(rt.paths.packs)[PACK] == before
    assert invoke(rt, "trust", pack=PACK, yes=True) == 0
    assert packs.read_trust(rt.paths.packs)[PACK] == changed
    state = packs.load_packs(rt.paths.packs, bundled_ids={"traefik"})
    assert [p.version for p in state.packs] == ["0.1.1"] and state.problems == ()
    db.close()


def test_trust_refuses_an_unknown_or_unsafe_id(state_dir, fresh_db):
    db = fresh_db(state_dir.db)
    rt = make_rt(state_dir, db)
    for bad in ("nope", "../etc", "Bad_Case"):
        assert invoke(rt, "trust", pack=bad, yes=True) == 1
    db.close()


def test_remove_is_refused_while_an_app_from_the_pack_is_installed(state_dir, fresh_db, tmp_path, capsys):
    db = fresh_db(state_dir.db)
    rt = make_rt(state_dir, db)
    src = make_pack(tmp_path)
    assert invoke(rt, "add", path=str(src), replace=False, yes=True) == 0
    records.upsert_app(db, APP, options={}, exposure="lan", auth_mode="sso")
    records.mark_installed(db, APP, 1)
    capsys.readouterr()
    assert invoke(rt, "remove", pack=PACK, yes=True) == 1
    err = capsys.readouterr().err
    assert APP in err and "remove them first" in err
    assert (rt.paths.packs / PACK).is_dir()
    records.mark_removed(db, APP)
    assert invoke(rt, "remove", pack=PACK, yes=True) == 0
    assert not (rt.paths.packs / PACK).exists()
    assert PACK not in packs.read_trust(rt.paths.packs)
    db.close()


def test_a_duplicate_add_is_refused_and_replace_succeeds(state_dir, fresh_db, tmp_path, capsys):
    db = fresh_db(state_dir.db)
    rt = make_rt(state_dir, db)
    src = make_pack(tmp_path)
    assert invoke(rt, "add", path=str(src), replace=False, yes=True) == 0
    capsys.readouterr()
    assert invoke(rt, "add", path=str(src), replace=False, yes=True) == 1
    assert capsys.readouterr().err.strip()
    assert (rt.paths.packs / PACK / "pack.yml").is_file()
    changed = make_pack(tmp_path, version="0.2.0", description="Replaced.")
    assert invoke(rt, "add", path=str(changed), replace=True, yes=True) == 0
    state = packs.load_packs(rt.paths.packs, bundled_ids={"traefik"})
    assert [p.version for p in state.packs] == ["0.2.0"] and state.problems == ()
    db.close()
