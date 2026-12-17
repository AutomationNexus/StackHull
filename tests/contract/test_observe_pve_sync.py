"""The pve-exporter's ``pve.yml`` through the observe sync: one module per pve target, never empty, restart on change only.

The exporter reads ``pve.yml`` once at its start and refuses to start without a module in it, so the app ships a
placeholder module and the sync rewrites the whole file (hook-owned, 0640) and restarts the exporter only when its
bytes change. The API token lives in this file and in the secret store, and nowhere else.
"""

from __future__ import annotations

import logging
import os

import pytest
import yaml
from _observe_helpers import observe_env
from _render_helpers import ctx as render_ctx

from stackhull.core import locks
from stackhull.core.settings import ObserveSettings, ObserveTarget
from stackhull.lifecycle import observe_sync, records, stackfiles
from stackhull.links.reconcile import sync
from stackhull.render.compose import render_app
from stackhull.render.files import load_templates, render_files
from stackhull.render.stack import write_stack

PVE = {"id": "pve-a", "kind": "pve", "address": "192.168.1.20", "pve_user": "monitor@pve", "pve_key_name": "hull"}
PVE_B = {"id": "pve-b", "kind": "pve", "address": "pve-b.example.com", "pve_user": "ro@pve", "pve_key_name": "obs",
         "verify_ssl": False}  # fmt: skip
TOKEN = "hull_TEST_pve_token_a"
TOKEN_B = "hull_TEST_pve_token_b"
EXPORTER = "hull-pve-exporter"


@pytest.fixture
def env(state_dir, tmp_path, monkeypatch):
    e = observe_env(state_dir, tmp_path, monkeypatch, "prometheus", "pve-exporter")
    e.pve = e.rt.paths.stacks / "pve-exporter" / "files" / "pve.yml"
    e.scrape_dir = e.rt.paths.stacks / "prometheus" / "files" / "scrape"
    e.observe = lambda *targets, **kw: setattr(e.rt, "settings", e.rt.settings.model_copy(
        update={"observe": ObserveSettings(targets=list(targets), **kw)}))  # fmt: skip
    e.restarted = lambda: e.docker_restarts().count(EXPORTER)
    e.modules = lambda: yaml.safe_load(e.pve.read_text(encoding="utf-8"))
    return e


def render_stack(env, files_changed_only=False):
    """What an install or redeploy does: render the app's templates and write its stack files."""
    m = env.rt.registry.get("pve-exporter")
    result = render_app(m, render_ctx(digests={"main": "sha256:" + "a" * 64}), load_templates("pve-exporter"))
    gid = os.getgid() if hasattr(os, "getgid") else 0
    return write_stack(result, m, env.rt.secrets, env.rt.paths, files_gid=gid)


def placeholder() -> bytes:
    return render_files(load_templates("pve-exporter"), {"app": {"id": "pve-exporter"}}, lambda n: "")["pve.yml"]


def test_a_pve_target_gets_a_module_with_its_token_and_a_second_sync_is_a_no_op(env):
    render_stack(env)
    env.observe(PVE, PVE_B)
    env.rt.secrets.set("observe-target-pve-a", TOKEN, kind="api_key")
    env.rt.secrets.set("observe-target-pve-b", TOKEN_B, kind="api_key")
    assert observe_sync.run(env.ctx()) is True
    assert env.modules() == {
        "pve-a": {"user": "monitor@pve", "token_name": "hull", "token_value": TOKEN, "verify_ssl": True},
        "pve-b": {"user": "ro@pve", "token_name": "obs", "token_value": TOKEN_B, "verify_ssl": False},
    }
    assert env.restarted() == 1
    before = env.pve.read_bytes()
    assert observe_sync.run(env.ctx()) is False
    assert env.pve.read_bytes() == before and env.restarted() == 1  # the bytes did not change: no restart
    assert "pve.yml" in env.hook_files("pve-exporter").read_text(encoding="utf-8").splitlines()


@pytest.mark.linux
def test_the_file_is_group_readable_and_not_world_readable(env):
    env.observe(PVE)
    env.rt.secrets.set("observe-target-pve-a", TOKEN, kind="api_key")
    observe_sync.run(env.ctx())
    assert (env.pve.stat().st_mode & 0o777) == 0o640


def test_the_token_is_in_the_exporter_file_and_nowhere_else_in_the_stacks(env):
    env.observe(PVE)
    env.rt.secrets.set("observe-target-pve-a", TOKEN, kind="api_key")
    observe_sync.run(env.ctx())
    holders = sorted(p.relative_to(env.rt.paths.stacks).as_posix() for p in env.rt.paths.stacks.rglob("*")
                     if p.is_file() and TOKEN.encode() in p.read_bytes())  # fmt: skip
    assert holders == ["pve-exporter/files/pve.yml"]
    scrape = (env.scrape_dir / "observe_pve-a.yml").read_text(encoding="utf-8")
    assert "module" in scrape and TOKEN not in scrape  # Prometheus names the module, never the token


def test_no_log_line_or_activity_row_carries_the_token(env, caplog):
    # a stored row that skipped the settings validation: the builder refuses it, and its message echoes nothing
    bad = ObserveTarget.model_construct(**{**ObserveTarget.model_validate(PVE_B).model_dump(), "pve_user": "not a user"})
    env.observe(PVE, bad)
    env.rt.secrets.set("observe-target-pve-a", TOKEN, kind="api_key")
    env.rt.secrets.set("observe-target-pve-b", TOKEN_B, kind="api_key")
    with caplog.at_level(logging.DEBUG):
        observe_sync.run(env.ctx())
    assert TOKEN not in caplog.text and TOKEN_B not in caplog.text
    assert "pve-b" in caplog.text and "ValueError" in caplog.text  # the id and the type, nothing else
    rows = env.rt.db.connection().execute("SELECT * FROM activity").fetchall()
    assert TOKEN not in repr([tuple(r) for r in rows]) and TOKEN_B not in repr([tuple(r) for r in rows])
    assert list(env.modules()) == ["pve-a"]  # the refused target did not keep the other from its module


def test_a_rotated_token_rewrites_the_file_and_restarts_the_exporter_once(env):
    env.observe(PVE)
    env.rt.secrets.set("observe-target-pve-a", TOKEN, kind="api_key")
    observe_sync.run(env.ctx())
    env.rt.secrets.set("observe-target-pve-a", TOKEN_B, kind="api_key")
    assert observe_sync.run(env.ctx()) is True
    assert env.modules()["pve-a"]["token_value"] == TOKEN_B and TOKEN not in env.pve.read_text(encoding="utf-8")
    assert env.restarted() == 2


def test_with_no_target_the_file_is_the_placeholder_and_the_first_sync_changes_nothing(env):
    render_stack(env)
    assert env.pve.read_bytes() == placeholder()
    assert observe_sync.run(env.ctx()) is False  # the install's render is what the sync would write
    assert env.pve.read_bytes() == placeholder() and env.restarted() == 0
    assert "pve.yml" in env.hook_files("pve-exporter").read_text(encoding="utf-8").splitlines()


def test_the_file_is_never_empty_and_the_last_target_going_puts_the_placeholder_back(env):
    render_stack(env)
    env.observe(PVE)
    env.rt.secrets.set("observe-target-pve-a", TOKEN, kind="api_key")
    observe_sync.run(env.ctx())
    assert list(env.modules()) == ["pve-a"]
    env.observe()  # removed
    assert observe_sync.run(env.ctx()) is True
    assert env.pve.read_bytes() == placeholder() and TOKEN not in env.pve.read_text(encoding="utf-8")
    assert env.modules() and env.restarted() == 2  # a module the exporter accepts; restarted for each change
    env.observe({**PVE, "enabled": False})  # disabled: the same placeholder, nothing more to do
    assert observe_sync.run(env.ctx()) is False and env.restarted() == 2


@pytest.mark.parametrize("secret", [None, "has a space", "x" * 600])
def test_a_target_without_a_usable_token_has_no_module(env, secret):
    env.observe(PVE)
    if secret is not None:
        env.rt.secrets.set("observe-target-pve-a", secret, kind="api_key")
    observe_sync.run(env.ctx())
    assert list(env.modules()) == ["_placeholder"]
    assert not (env.scrape_dir / "observe_pve-a.yml").exists()  # and no scrape either: nothing could answer it


def test_without_the_exporter_installed_nothing_is_written_and_no_context_is_built(env, monkeypatch):
    from stackhull.lifecycle import hookctx

    env.observe(PVE)
    env.rt.secrets.set("observe-target-pve-a", TOKEN, kind="api_key")
    records.mark_removed(env.rt.db, "pve-exporter")
    real = hookctx.build_context

    def only_prometheus(jctx, app_id, **kw):
        assert app_id == "prometheus", "the exporter's context must not be built while it is not installed"
        return real(jctx, app_id, **kw)

    monkeypatch.setattr(hookctx, "build_context", only_prometheus)
    observe_sync.run(env.ctx())
    assert not env.pve.exists() and env.restarted() == 0


def test_the_render_leaves_the_sync_written_file_alone_and_drift_never_reports_it(env):
    render_stack(env)
    stack = env.rt.paths.stacks / "pve-exporter"
    dep = records.insert_deployment(env.rt.db, "pve-exporter", image_refs={}, render_hash="x")
    records.activate(env.rt.db, dep)
    stackfiles.harvest(env.rt, "pve-exporter", dep)  # the baseline holds the placeholder, as after an install
    env.observe(PVE)
    env.rt.secrets.set("observe-target-pve-a", TOKEN, kind="api_key")
    observe_sync.run(env.ctx())
    written = env.pve.read_bytes()
    assert env.modules()["pve-a"]["token_value"] == TOKEN
    again = render_stack(env)  # a redeploy, an update, a settings change: the template is rendered again
    assert env.pve.read_bytes() == written and not again.files_changed
    assert [p.name for p in (stack / "files").iterdir()] == ["pve.yml"]  # and the prune keeps it
    assert stackfiles.file_drift(env.rt, "pve-exporter", records.active_deployment(env.rt.db, "pve-exporter")) == []


def test_a_render_before_any_sync_writes_the_placeholder(env):
    result = render_stack(env)
    assert result.files_changed and env.pve.read_bytes() == placeholder()
    assert not render_stack(env).files_changed  # and a second render is a no-op


def test_the_sections_run_one_after_the_other_and_never_nested(env, monkeypatch):
    seen = []
    real = locks.acquire

    def spy(name, **kw):
        if kw.get("owner") == "links.observe_sync":
            seen.append((name, locks.held()))  # what this thread held when it asked
        return real(name, **kw)

    monkeypatch.setattr(observe_sync.locks, "acquire", spy)
    env.observe(PVE)
    env.rt.secrets.set("observe-target-pve-a", TOKEN, kind="api_key")
    observe_sync.run(env.ctx())
    # each released before the next, so no order is at stake; Grafana last, to count the files really written
    assert seen == [("app:prometheus", ()), ("app:pve-exporter", ()), ("app:grafana", ())]


def test_a_busy_exporter_lock_skips_only_the_exporter_section(env, monkeypatch):
    real = locks.acquire

    def busy_for_the_exporter(name, **kw):
        if name == "app:pve-exporter":
            raise locks.LockBusy(name)
        return real(name, **kw)

    monkeypatch.setattr(observe_sync.locks, "acquire", busy_for_the_exporter)
    observe_sync._reset_retry()
    env.observe(PVE)
    env.rt.secrets.set("observe-target-pve-a", TOKEN, kind="api_key")
    assert observe_sync.run(env.ctx()) is True  # the scrape file went in
    assert (env.scrape_dir / "observe_pve-a.yml").exists() and not env.pve.exists()
    assert observe_sync.retry_pending()  # a links sync follows shortly
    observe_sync._reset_retry()
    monkeypatch.setattr(observe_sync.locks, "acquire", real)
    assert observe_sync.run(env.ctx()) is True  # the next sync repairs it
    assert env.modules()["pve-a"]["token_value"] == TOKEN


def test_the_links_sync_runs_it_end_to_end(env):
    env.observe(PVE)
    env.rt.secrets.set("observe-target-pve-a", TOKEN, kind="api_key")
    sync(env.ctx())
    assert env.modules()["pve-a"]["token_value"] == TOKEN
    assert (env.scrape_dir / "observe_pve-a.yml").exists()
    assert env.restarted() == 1
    sync(env.ctx())
    assert env.restarted() == 1
