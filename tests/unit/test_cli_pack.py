"""The ``hull pack`` verb: parser wiring, add/list/trust/remove over a temp state dir."""

from __future__ import annotations

import argparse
import json
import os
from types import SimpleNamespace

import pytest
from _lifecycle_helpers import StubCtx, write_app

from stackhull.apps import packs
from stackhull.cli.commands import pack
from stackhull.cli.parser import build_parser
from stackhull.lifecycle import records, redeploy
from stackhull.lifecycle.redeploy import redeploy_app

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

    def check_packs(self, manifests):
        return {**self._apps, **manifests}

    def set_packs(self, manifests, dirs):
        self.packs = dict(manifests)

    def set_custom(self, manifests):
        self.custom = dict(manifests)

    def holder_of(self, app_id):
        return None


def make_rt(state_dir, db):
    state_dir.packs.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(paths=state_dir, registry=FakeRegistry(), db=db)


def invoke(rt, action, **kw):
    return pack.pack_cmd(rt, SimpleNamespace(action=action, **kw))


def test_the_parser_exposes_add_list_trust_and_remove():
    parser = build_parser()
    top = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    verbs = next(a for a in top.choices["pack"]._actions if isinstance(a, argparse._SubParsersAction))
    assert list(verbs.choices) == ["add", "list", "trust", "remove"]
    ns = parser.parse_args(["pack", "add", "/tmp/mypack", "--replace", "--yes"])
    assert (ns.command, ns.action, ns.path, ns.replace, ns.yes) == ("pack", "add", "/tmp/mypack", True, True)
    assert ns.restart is False and parser.parse_args(["pack", "add", "/tmp/mypack", "--restart"]).restart is True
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
    assert not [p for p in rt.paths.packs.iterdir() if p.name.startswith((".stage-", ".replaced-"))]
    db.close()


# --- add --replace: an in-place upgrade while the pack's apps are installed (FU-3) ----------------------------------

UPDATE = "    update: {scheme: semver, series: '^\\d+\\.\\d+\\.\\d+$'}\n"


def versioned_pack(tmp_path, name, *, version, tag=None, apps=(APP,), edit=None):
    """Write ``tmp_path/<name>/<PACK>``; ``tag`` pins ``main`` with an ``update:`` block, ``edit`` rewrites app.yml."""
    root = tmp_path / name / PACK
    for app_id in apps:
        write_app(root / "apps", app_id)
        yml = root / "apps" / app_id / "app.yml"
        text = yml.read_text(encoding="utf-8")
        if tag is not None:
            text = text.replace('    tag: "1"\n', f'    tag: "{tag}"\n{UPDATE}', 1)
        if edit is not None:
            text = edit(text)
        yml.write_text(text, encoding="utf-8")
    (root / "pack.yml").write_text(
        f"id: {PACK}\nname: My apps\nversion: {version}\napps: [{', '.join(apps)}]\n", encoding="utf-8")
    return root


@pytest.fixture
def prt(life, tmp_path, monkeypatch):
    """A lifecycle runtime (real registry, fake daemon) with an empty apps dir and no hook or health gate."""
    monkeypatch.setattr(redeploy, "health_gate", lambda c, m, **kw: None)
    monkeypatch.setattr(redeploy, "run_phase", lambda *a, **kw: SimpleNamespace(ok=True, status="ok", message=""))
    (tmp_path / "apps").mkdir()
    rt = life.build()
    rt.paths.packs.mkdir(parents=True, exist_ok=True)
    rt.packs = packs.PackState()
    return rt


def deployed(rt, src):
    """Add ``src``, load it as a restart would, then install and deploy its app (the fake daemon)."""
    assert invoke(rt, "add", path=str(src), replace=False, yes=True) == 0
    assert pack._reload(rt)
    records.upsert_app(rt.db, APP, options={}, exposure="lan", auth_mode="sso")
    records.mark_installed(rt.db, APP, 1)
    records.set_desired_state(rt.db, APP, "running")
    redeploy_app(StubCtx(rt), APP)


def replace(rt, src, capsys, **kw):
    capsys.readouterr()
    code = invoke(rt, "add", path=str(src), replace=True, yes=True, **kw)
    out, err = capsys.readouterr()
    return code, out, err


def test_replace_with_an_installed_app_that_stays_succeeds_and_says_to_restart(prt, tmp_path, capsys):
    deployed(prt, versioned_pack(tmp_path, "v1", version="0.1.0"))
    code, out, err = replace(prt, versioned_pack(tmp_path, "v2", version="0.2.0"), capsys)
    assert code == 0, err
    lines = out.splitlines()
    assert f"{PACK} 0.1.0 -> 0.2.0" in lines
    assert f"{APP}: no redeploy pending" in lines
    assert pack.RESTART in lines and pack.AFTER_RESTART in lines
    assert pack.MIXED in err  # no --restart: the mixed state is spelled out
    state = packs.load_packs(prt.paths.packs, bundled_ids=set())
    assert [p.version for p in state.packs] == ["0.2.0"] and state.problems == ()
    assert prt.registry.source_of(APP) == "pack" and records.get_app(prt.db, APP) is not None


def test_replace_refuses_a_pack_that_drops_an_installed_app(prt, tmp_path, capsys):
    deployed(prt, versioned_pack(tmp_path, "v1", version="0.1.0"))
    before = packs.read_trust(prt.paths.packs)
    code, _out, err = replace(prt, versioned_pack(tmp_path, "v2", version="0.2.0", apps=("other",)), capsys)
    assert code == 1 and "no longer provides installed apps: papp" in err and "hull remove" in err
    assert packs.read_trust(prt.paths.packs) == before
    assert [p.version for p in packs.load_packs(prt.paths.packs, bundled_ids=set()).packs] == ["0.1.0"]


def test_replace_reports_a_definition_change_as_pending(prt, tmp_path, capsys):
    deployed(prt, versioned_pack(tmp_path, "v1", version="0.1.0"))
    changed = versioned_pack(tmp_path, "v2", version="0.2.0",
                             edit=lambda t: t.replace("    runs_as: image\n", "    runs_as: image\n    command: [serve]\n"))
    code, out, err = replace(prt, changed, capsys)
    assert code == 0, err
    assert f"{APP}: redeploy pending: definition - `hull redeploy {APP}` after the restart" in out.splitlines()


def test_replace_with_a_health_only_change_is_not_pending(prt, tmp_path, capsys):
    deployed(prt, versioned_pack(tmp_path, "v1", version="0.1.0"))
    changed = versioned_pack(tmp_path, "v2", version="0.2.0", edit=lambda t: t.replace("path: / }", "path: /ready }"))
    assert "/ready" in (changed / "apps" / APP / "app.yml").read_text(encoding="utf-8")
    code, out, err = replace(prt, changed, capsys)
    assert code == 0, err
    assert f"{APP}: no redeploy pending" in out.splitlines()


def test_a_lower_pin_keeps_the_running_tag(prt, tmp_path, capsys):
    deployed(prt, versioned_pack(tmp_path, "v1", version="0.1.0", tag="1.2.3"))
    assert records.active_deployment(prt.db, APP).image_refs["main"]["tag"] == "1.2.3"
    code, out, err = replace(prt, versioned_pack(tmp_path, "v2", version="0.2.0", tag="1.2.0"), capsys)
    assert code == 0, err
    lines = out.splitlines()
    assert f"{APP}/main: the pack pins 1.2.0, below the running 1.2.3; the running tag is kept" in lines
    assert f"{APP}: no redeploy pending" in lines  # a tag-only change is not a pending definition
    redeploy_app(StubCtx(prt), APP)  # the redeploy after the restart keeps the running tag
    assert records.active_deployment(prt.db, APP).image_refs["main"]["tag"] == "1.2.3"


@pytest.mark.parametrize("release", ["1.1.0", None])
def test_the_report_compares_the_pin_with_the_release_a_1x_image_was_found_to_be(prt, tmp_path, capsys, release):
    deployed(prt, versioned_pack(tmp_path, "v1", version="0.1.0", tag="1.2.3"))
    dep = records.active_deployment(prt.db, APP)
    ref = {**dep.image_refs["main"], "v1": True, "release": {"tag": release, "final": True} if release else None}
    with prt.db.transaction() as conn:  # the row names 1.2.3, which is not the release that runs
        conn.execute("UPDATE deployments SET image_refs_json = ? WHERE id = ?", (json.dumps({"main": ref}), dep.id))
    code, out, err = replace(prt, versioned_pack(tmp_path, "v2", version="0.2.0", tag="1.2.3"), capsys)
    assert code == 0, err
    said = [line for line in out.splitlines() if line.startswith(f"{APP}/main:")]
    assert said == ([f"{APP}/main: the pack pins 1.2.3, above the running 1.1.0; it is offered as an update"]
                    if release else [])  # fmt: skip


def test_restart_calls_systemd_and_skips_the_notice(prt, tmp_path, capsys, monkeypatch):
    calls = []

    class Recorder:
        def restart(self, unit):
            calls.append(unit)

    monkeypatch.setattr(pack, "Systemd", Recorder)
    deployed(prt, versioned_pack(tmp_path, "v1", version="0.1.0"))
    code, out, err = replace(prt, versioned_pack(tmp_path, "v2", version="0.2.0"), capsys, restart=True)
    assert code == 0, err
    assert calls == ["stackhull.service"]
    assert pack.RESTART not in out and "restarted stackhull.service" in out and pack.MIXED not in err


def test_a_failed_restart_is_reported_with_the_manual_command(state_dir, fresh_db, tmp_path, capsys, monkeypatch):
    class Broken:
        def restart(self, unit):
            raise pack.SystemdError("systemctl restart failed (1)")

    monkeypatch.setattr(pack, "Systemd", Broken)
    db = fresh_db(state_dir.db)
    rt = make_rt(state_dir, db)
    assert invoke(rt, "add", path=str(make_pack(tmp_path)), replace=False, yes=True, restart=True) == 1
    assert "restart failed" in capsys.readouterr().err and (rt.paths.packs / PACK).is_dir()
    db.close()


def test_a_plain_add_refuses_an_app_id_another_pack_provides(state_dir, fresh_db, tmp_path, capsys):
    db = fresh_db(state_dir.db)
    rt = make_rt(state_dir, db)
    assert invoke(rt, "add", path=str(make_pack(tmp_path)), replace=False, yes=True) == 0
    other = tmp_path / "other" / "otherpack"
    write_app(other / "apps", APP)
    (other / "pack.yml").write_text(f"id: otherpack\nname: Other\nversion: 1.0.0\napps: [{APP}]\n", encoding="utf-8")
    capsys.readouterr()
    assert invoke(rt, "add", path=str(other), replace=False, yes=True) == 1
    assert "already provided by another app pack" in capsys.readouterr().err
    assert not (rt.paths.packs / "otherpack").exists()
    db.close()


def test_replace_says_it_cannot_tell_when_the_new_definition_does_not_render(prt, tmp_path, capsys, monkeypatch):
    deployed(prt, versioned_pack(tmp_path, "v1", version="0.1.0"))

    def broken(*a, **kw):
        raise RuntimeError("template error")

    monkeypatch.setattr(pack.options, "_render_hash", broken)
    code, out, err = replace(prt, versioned_pack(tmp_path, "v2", version="0.2.0"), capsys)
    assert code == 0, err
    lines = out.splitlines()
    assert f"{APP}: no redeploy pending" not in lines
    assert any(line.startswith(f"{APP}: cannot tell whether a redeploy is pending (the new definition does not "
                               "render: RuntimeError)") for line in lines)  # fmt: skip
    assert pack.options.pending_reason(prt, prt.registry.get(APP)) is None  # its contract is unchanged


def test_a_pin_of_another_image_is_not_compared_with_the_running_tag(prt, tmp_path, capsys):
    deployed(prt, versioned_pack(tmp_path, "v1", version="0.1.0", tag="1.2.3"))
    moved = versioned_pack(tmp_path, "v2", version="0.2.0", tag="1.2.0",
                           edit=lambda t: t.replace(f"image: example.com/{APP}", "image: example.com/elsewhere"))
    code, out, err = replace(prt, moved, capsys)
    assert code == 0, err
    assert "the pack pins" not in out


def test_add_refuses_a_pack_that_changed_after_its_hash_was_shown(state_dir, fresh_db, tmp_path, capsys, monkeypatch):
    db = fresh_db(state_dir.db)
    rt = make_rt(state_dir, db)
    src = make_pack(tmp_path)

    def confirm_then_tamper(prompt):  # the source changes while the operator reads the hash
        (src / "pack.yml").write_text((src / "pack.yml").read_text(encoding="utf-8") + "# changed\n",
                                      encoding="utf-8")  # fmt: skip
        return PACK

    monkeypatch.setattr(pack._common, "interactive", lambda: True)
    monkeypatch.setattr("builtins.input", confirm_then_tamper)
    for replace_it in (False, True):
        assert invoke(rt, "add", path=str(src), replace=replace_it, yes=False) == 1
        assert "changed after its sha256 was shown" in capsys.readouterr().err
        assert not (rt.paths.packs / PACK).exists() and packs.read_trust(rt.paths.packs) == {}
    db.close()


def test_a_replace_with_no_installed_app_has_no_mixed_state(prt, tmp_path, capsys):
    assert invoke(prt, "add", path=str(versioned_pack(tmp_path, "v1", version="0.1.0")), replace=False, yes=True) == 0
    code, out, err = replace(prt, versioned_pack(tmp_path, "v2", version="0.2.0"), capsys)
    assert code == 0, err
    assert pack.RESTART in out.splitlines() and pack.MIXED not in err


def test_a_failed_restart_after_a_replace_spells_out_the_mixed_state(prt, tmp_path, capsys, monkeypatch):
    class Broken:
        def restart(self, unit):
            raise pack.SystemdError("systemctl restart failed (1)")

    deployed(prt, versioned_pack(tmp_path, "v1", version="0.1.0"))
    monkeypatch.setattr(pack, "Systemd", Broken)
    code, out, err = replace(prt, versioned_pack(tmp_path, "v2", version="0.2.0"), capsys, restart=True)
    assert code == 1 and "restart failed" in err and pack.MIXED in err


@pytest.mark.parametrize("replace_it", [False, True])
def test_add_off_a_terminal_without_yes_is_refused(state_dir, fresh_db, tmp_path, capsys, monkeypatch, replace_it):
    db = fresh_db(state_dir.db)
    rt = make_rt(state_dir, db)
    src = make_pack(tmp_path)
    monkeypatch.setattr(pack._common, "interactive", lambda: False)
    assert invoke(rt, "add", path=str(src), replace=replace_it, yes=False) == 2
    assert f"add {PACK} needs --yes when not run from a terminal" in capsys.readouterr().err
    assert not (rt.paths.packs / PACK).exists() and packs.read_trust(rt.paths.packs) == {}
    assert invoke(rt, "add", path=str(src), replace=replace_it, yes=True) == 0
    assert (rt.paths.packs / PACK).is_dir()
    db.close()


def test_add_on_a_terminal_keeps_the_typed_prompt(state_dir, fresh_db, tmp_path, monkeypatch):
    db = fresh_db(state_dir.db)
    rt = make_rt(state_dir, db)
    src = make_pack(tmp_path)
    prompts = []
    monkeypatch.setattr(pack._common, "interactive", lambda: True)
    monkeypatch.setattr("builtins.input", lambda p: prompts.append(p) or PACK)
    assert invoke(rt, "add", path=str(src), replace=False, yes=False) == 0
    assert prompts == [f"Type {PACK} to add and trust this pack: "]
    db.close()


def test_remove_is_refused_while_an_app_lock_is_held(state_dir, fresh_db, tmp_path, capsys, monkeypatch):
    import threading

    from stackhull.core import locks

    db = fresh_db(state_dir.db)
    rt = make_rt(state_dir, db)
    assert invoke(rt, "add", path=str(make_pack(tmp_path)), replace=False, yes=True) == 0
    monkeypatch.setattr(packs, "LOCK_WAIT_S", 0.2)
    held, release = threading.Event(), threading.Event()

    def holder():  # a running install job for the pack's app
        with locks.acquire(f"app:{APP}", timeout=1, owner="job", paths=rt.paths):
            held.set()
            release.wait(5)

    t = threading.Thread(target=holder)
    t.start()
    assert held.wait(2)
    capsys.readouterr()
    try:
        assert invoke(rt, "remove", pack=PACK, yes=True) == 1
    finally:
        release.set()
        t.join()
    assert "try again" in capsys.readouterr().err
    assert (rt.paths.packs / PACK).is_dir() and PACK in packs.read_trust(rt.paths.packs)
    db.close()
