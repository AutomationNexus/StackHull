"""Observe targets through the real link engine: the links sync writes each target's scrape file and credential.

The files go through a Prometheus hook context (``.hook-files``), so a render keeps them and drift never reports
them. A changed file is checked by ``promtool`` in the container (scripted here) and restored when it is refused.
"""

from __future__ import annotations

import logging
import shutil

import pytest
import yaml
from _links_helpers import reload
from _observe_helpers import BUNDLED, observe_env

from stackhull.core import locks
from stackhull.core.settings import ObserveSettings
from stackhull.docker.controller import DockerError, ExecResult
from stackhull.lifecycle import hookctx, observe_sync, records, stackfiles
from stackhull.links import reconcile
from stackhull.links.reconcile import sync

NODE = {"id": "web-1", "kind": "node", "address": "10.0.0.5:9100"}
BEARER = {"id": "web-2", "kind": "node", "address": "web-2.example.com", "auth": "bearer"}
PVE = {"id": "pve-a", "kind": "pve", "address": "192.168.1.20", "pve_user": "monitor@pve", "pve_key_name": "hull"}
TOKEN = "hull_TEST_observe_token"
PROMTOOL = list(observe_sync.PROMTOOL)


@pytest.fixture
def env(state_dir, tmp_path, monkeypatch):
    e = observe_env(state_dir, tmp_path, monkeypatch, "prometheus")
    e.scrape_dir = e.rt.paths.stacks / "prometheus" / "files" / "scrape"
    e.observe = lambda *targets, **kw: setattr(e.rt, "settings", e.rt.settings.model_copy(
        update={"observe": ObserveSettings(targets=list(targets), **kw)}))  # fmt: skip
    e.promtool_calls = lambda: [c for c in e.rt.docker.calls if c.method == "exec" and c.args["argv"] == PROMTOOL]
    observe_sync._reset_retry()
    yield e
    observe_sync._reset_retry()


def script(env, *verdicts):
    """Answer the next promtool runs with exit codes ``verdicts`` (then fail loudly); other execs run as usual."""
    seq = iter([ExecResult(code, "", "") for code in verdicts])
    real = env.rt.docker.exec
    env.rt.docker.exec = lambda c, argv, **kw: next(seq) if list(argv) == PROMTOOL else real(c, argv, **kw)


def files(env):
    return sorted(p.name for p in env.scrape_dir.glob("observe_*")) if env.scrape_dir.is_dir() else []


def job(env, target_id):
    return yaml.safe_load((env.scrape_dir / f"observe_{target_id}.yml").read_text(encoding="utf-8"))["scrape_configs"][0]


def test_a_sync_writes_each_target_and_a_second_sync_is_a_no_op(env):
    env.observe(NODE, BEARER)
    env.rt.secrets.set("observe-target-web-2", TOKEN, kind="api_key")
    sync(env.ctx())
    assert files(env) == ["observe_web-1.yml", "observe_web-2.cred", "observe_web-2.yml"]
    assert job(env, "web-1")["static_configs"][0]["targets"] == ["10.0.0.5:9100"]
    assert (env.scrape_dir / "observe_web-2.cred").read_text(encoding="utf-8") == TOKEN
    assert env.docker_restarts() == ["hull-prometheus"]
    hook = env.hook_files("prometheus").read_text(encoding="utf-8").splitlines()
    assert {"scrape/observe_web-1.yml", "scrape/observe_web-2.cred", "scrape/observe_web-2.yml"} <= set(hook)
    checks = len(env.promtool_calls())
    assert checks == 1  # one run for every changed target together
    sync(env.ctx())
    assert env.docker_restarts() == ["hull-prometheus"] and len(env.promtool_calls()) == checks


def test_no_file_but_the_credential_file_holds_the_secret(env):
    env.observe(BEARER)
    env.rt.secrets.set("observe-target-web-2", TOKEN, kind="api_key")
    sync(env.ctx())
    stack = env.rt.paths.stacks / "prometheus"
    holders = [p.name for p in stack.rglob("*") if p.is_file() and TOKEN in p.read_text(encoding="utf-8")]
    assert holders == ["observe_web-2.cred"]


def test_the_files_are_hook_owned_so_drift_never_reports_them(env):
    stack = env.rt.paths.stacks / "prometheus"
    (stack / "files").mkdir(parents=True, exist_ok=True)
    (stack / "compose.yml").write_text("services: {}\n", encoding="utf-8")  # a deployment's rendered file
    dep =records.insert_deployment(env.rt.db, "prometheus", image_refs={}, render_hash="x")
    records.activate(env.rt.db, dep)
    stackfiles.harvest(env.rt, "prometheus", dep)
    env.observe(NODE)
    sync(env.ctx())
    assert files(env) == ["observe_web-1.yml"]
    assert stackfiles.file_drift(env.rt, "prometheus", records.active_deployment(env.rt.db, "prometheus")) == []


def test_a_disabled_or_removed_target_loses_both_files(env):
    env.observe(NODE, BEARER)
    env.rt.secrets.set("observe-target-web-2", TOKEN, kind="api_key")
    sync(env.ctx())
    env.observe(NODE, {**BEARER, "enabled": False})
    sync(env.ctx())
    assert files(env) == ["observe_web-1.yml"]
    env.observe()
    sync(env.ctx())
    assert files(env) == []
    assert not any("observe_" in line for line in env.hook_files("prometheus").read_text(encoding="utf-8").splitlines())
    assert env.docker_restarts() == ["hull-prometheus"] * 3


def test_a_target_whose_secret_is_missing_or_unusable_gets_no_files(env, caplog):
    env.observe(BEARER)
    with caplog.at_level(logging.WARNING):
        sync(env.ctx())
    assert files(env) == []
    env.rt.secrets.set("observe-target-web-2", "has a space", kind="api_key")
    with caplog.at_level(logging.WARNING):
        sync(env.ctx())
    assert files(env) == [] and "has a space" not in caplog.text
    assert "web-2" in caplog.text and "ValueError" in caplog.text


def test_dropping_auth_removes_the_credential_file(env):
    env.observe(BEARER)
    env.rt.secrets.set("observe-target-web-2", TOKEN, kind="api_key")
    sync(env.ctx())
    env.observe({**BEARER, "auth": "none"})
    sync(env.ctx())
    assert files(env) == ["observe_web-2.yml"]
    assert "authorization" not in job(env, "web-2")


def test_a_pve_target_waits_for_the_exporter_and_its_token(env, tmp_path):
    env.observe(PVE)
    env.rt.secrets.set("observe-target-pve-a", TOKEN, kind="api_key")
    sync(env.ctx())
    assert files(env) == []  # no pve-exporter installed: nothing could answer the scrape
    root = tmp_path / "obsapps"  # the bundled exporter joins the catalog, then is installed
    shutil.copytree(BUNDLED / "pve-exporter", root / "pve-exporter", ignore=shutil.ignore_patterns("__pycache__"))
    reload(env.rt, root)
    records.upsert_app(env.rt.db, "pve-exporter", options={}, exposure="internal", auth_mode="sso")
    records.mark_installed(env.rt.db, "pve-exporter", 1)
    sync(env.ctx())
    assert files(env) == ["observe_pve-a.yml"]  # the token lives in the exporter's pve.yml, never here
    assert job(env, "pve-a")["relabel_configs"][-1] == {"target_label": "__address__", "replacement": "pve-exporter:9221"}
    env.rt.secrets.delete("observe-target-pve-a")
    sync(env.ctx())
    assert files(env) == []


def test_a_config_promtool_refuses_is_restored_and_not_loaded(env, caplog):
    env.observe(NODE)
    sync(env.ctx())
    before = (env.scrape_dir / "observe_web-1.yml").read_bytes()
    seq = iter([ExecResult(1, "", "FAILED"), ExecResult(0, "", "")])  # refused with it, valid without it
    real = env.rt.docker.exec
    env.rt.docker.exec = lambda c, argv, **kw: next(seq) if list(argv) == PROMTOOL else real(c, argv, **kw)
    env.observe({**NODE, "interval_s": 30})
    with caplog.at_level(logging.WARNING):
        sync(env.ctx())
    assert (env.scrape_dir / "observe_web-1.yml").read_bytes() == before
    assert env.docker_restarts() == ["hull-prometheus"]  # only the first sync's
    assert "promtool refused" in caplog.text and "web-1" in caplog.text


def test_a_new_target_promtool_refuses_is_not_left_on_disk(env):
    seq = iter([ExecResult(1, "", ""), ExecResult(0, "", "")])
    real = env.rt.docker.exec
    env.rt.docker.exec = lambda c, argv, **kw: next(seq) if list(argv) == PROMTOOL else real(c, argv, **kw)
    env.observe(BEARER)
    env.rt.secrets.set("observe-target-web-2", TOKEN, kind="api_key")
    sync(env.ctx())
    assert files(env) == [] and env.docker_restarts() == []


def test_a_config_broken_by_something_else_does_not_block_a_target(env):
    env.rt.docker.script_exec("hull-prometheus", PROMTOOL, ExecResult(1, "", "FAILED"))
    env.observe(NODE)
    sync(env.ctx())
    assert files(env) == ["observe_web-1.yml"]  # it failed without the file too: the Python check judged it


def test_when_promtool_cannot_run_the_python_check_is_the_guard(env):
    env.rt.docker.fail_next("exec", DockerError(409, "not running"))
    env.observe(NODE)
    sync(env.ctx())
    assert files(env) == ["observe_web-1.yml"]
    assert observe_sync.promtool_verdict(env.rt) is True
    env.rt.docker.script_exec("hull-prometheus", PROMTOOL, ExecResult(127, "", "not found"))
    assert observe_sync.promtool_verdict(env.rt) is None


def test_without_prometheus_the_files_go_and_no_context_is_built(env, monkeypatch):
    env.observe(NODE)
    sync(env.ctx())
    records.mark_removed(env.rt.db, "prometheus")

    def refuse(*_a, **_kw):
        raise AssertionError("the hook context must not be built without Prometheus")

    monkeypatch.setattr(hookctx, "build_context", refuse)
    assert observe_sync.run(env.ctx()) is True
    assert files(env) == []
    assert "observe_" not in env.hook_files("prometheus").read_text(encoding="utf-8")
    assert observe_sync.run(env.ctx()) is False


def test_a_busy_prometheus_lock_writes_nothing(env, monkeypatch):
    def busy(*_a, **_kw):
        raise locks.LockBusy("app:prometheus")

    monkeypatch.setattr(observe_sync.locks, "acquire", busy)
    env.observe(NODE)
    assert observe_sync.run(env.ctx()) is False
    assert files(env) == []
    assert observe_sync.retry_pending()  # a links sync follows in about a minute, not at the nightly one


def test_the_reconcile_hook_reraises_a_cancel_and_swallows_the_rest(env, monkeypatch):
    class JobCancelled(Exception):
        pass

    def cancel(_ctx):
        raise JobCancelled()

    monkeypatch.setattr(observe_sync, "run", cancel)
    with pytest.raises(JobCancelled):
        reconcile._sync_daemon(env.ctx())

    def boom(_ctx):
        raise RuntimeError("x")

    monkeypatch.setattr(observe_sync, "run", boom)
    reconcile._sync_daemon(env.ctx())  # only logs


def test_several_changes_are_checked_once_and_only_a_refusal_looks_closer(env, caplog):
    env.observe(NODE, BEARER)
    env.rt.secrets.set("observe-target-web-2", TOKEN, kind="api_key")
    script(env, 1, 0, 0, 1)  # refused together; fine without both; fine with web-1; refused with web-2
    with caplog.at_level(logging.WARNING):
        sync(env.ctx())
    assert files(env) == ["observe_web-1.yml"]  # the refused new target left nothing behind, not even its credential
    assert "promtool refused" in caplog.text and "web-2" in caplog.text and TOKEN not in caplog.text
    assert env.docker_restarts() == ["hull-prometheus"]
    assert observe_sync.unverified_ids(env.rt) == set()


def test_a_sync_cut_off_after_writing_leaves_the_target_to_be_checked_again(env, monkeypatch):
    env.observe(NODE)

    def die(*_a, **_kw):
        raise KeyboardInterrupt  # the process dies between the write and the verdict ...

    monkeypatch.setattr(observe_sync, "_judge", die)
    monkeypatch.setattr(observe_sync, "_restore", lambda *a, **kw: None)  # ... so nothing is put back either
    with pytest.raises(KeyboardInterrupt):
        sync(env.ctx())
    assert files(env) == ["observe_web-1.yml"] and observe_sync.unverified_ids(env.rt) == {"web-1"}
    monkeypatch.undo()
    script(env, 1, 0)  # the same bytes are not "unchanged": promtool refuses them, so they go
    sync(env.ctx())
    assert files(env) == [] and observe_sync.unverified_ids(env.rt) == set()


def test_an_error_while_checking_restores_the_old_bytes(env, monkeypatch):
    env.observe(NODE)
    sync(env.ctx())
    before = (env.scrape_dir / "observe_web-1.yml").read_bytes()

    def boom(*_a, **_kw):
        raise RuntimeError("x")

    monkeypatch.setattr(observe_sync, "_judge", boom)
    env.observe({**NODE, "interval_s": 30})
    sync(env.ctx())  # the reconcile hook logs the error
    assert (env.scrape_dir / "observe_web-1.yml").read_bytes() == before
    assert observe_sync.unverified_ids(env.rt) == {"web-1"}  # checked again by the next sync


def test_a_target_kept_in_a_broken_config_is_checked_again_until_accepted(env):
    script(env, 1, 1, 0)  # refused with and without it (something else broke the config), then accepted
    env.observe(NODE)
    sync(env.ctx())
    assert files(env) == ["observe_web-1.yml"] and observe_sync.unverified_ids(env.rt) == {"web-1"}
    sync(env.ctx())  # the same bytes are checked again (one run), and now accepted
    assert observe_sync.unverified_ids(env.rt) == set() and files(env) == ["observe_web-1.yml"]
    sync(env.ctx())  # accepted and unchanged: no more runs (the scripted answers are used up)


def test_a_rotated_credential_alone_does_not_restart_prometheus(env):
    env.observe(BEARER)
    env.rt.secrets.set("observe-target-web-2", TOKEN, kind="api_key")
    sync(env.ctx())
    env.rt.secrets.set("observe-target-web-2", TOKEN + "2", kind="api_key")
    sync(env.ctx())
    assert (env.scrape_dir / "observe_web-2.cred").read_text(encoding="utf-8") == TOKEN + "2"
    assert env.docker_restarts() == ["hull-prometheus"]  # it re-reads credentials_file at every scrape


def test_a_restart_near_the_deadline_is_deferred_to_a_retry(env, monkeypatch):
    monkeypatch.setattr(observe_sync, "RESTART_MIN_S", 10_000.0)  # far more than the hook clock has left
    env.observe(NODE)
    sync(env.ctx())
    assert files(env) == ["observe_web-1.yml"] and env.docker_restarts() == []
    assert observe_sync.retry_pending()
    monkeypatch.setattr(observe_sync, "RESTART_MIN_S", 15.0)
    sync(env.ctx())  # nothing changed, but the pending restart is done now
    assert env.docker_restarts() == ["hull-prometheus"]
    sync(env.ctx())
    assert env.docker_restarts() == ["hull-prometheus"]


def test_the_retry_schedule_queues_one_sync_once_due(env, monkeypatch):
    from stackhull.links import reconcile as rec

    now = [1000.0]
    monkeypatch.setattr(observe_sync, "_clock", lambda: now[0])
    queued = []
    monkeypatch.setattr(rec, "request_sync", lambda rt, actor="operator": queued.append(actor) or 7)
    assert observe_sync._retry(env.rt) is None  # nothing requested
    observe_sync.request_retry()
    observe_sync.request_retry()  # a second request keeps the first due time
    assert observe_sync._retry(env.rt) is None and queued == []  # not due yet
    now[0] += observe_sync.RETRY_S
    assert observe_sync._retry(env.rt) == 7 and queued == ["system"]
    assert observe_sync._retry(env.rt) is None and queued == ["system"]  # one request, one sync
    observe_sync.request_retry()
    now[0] += observe_sync.RETRY_S
    monkeypatch.setattr(observe_sync, "_sync_queued", lambda rt: True)  # a queued links sync covers it
    assert observe_sync._retry(env.rt) is None and queued == ["system"] and not observe_sync.retry_pending()


def test_a_config_promtool_refuses_anyway_never_restarts_prometheus(env):
    script(env, 1, 1, 0)  # broken with and without the new target, then fixed elsewhere and accepted
    env.observe(NODE)
    sync(env.ctx())
    assert files(env) == ["observe_web-1.yml"] and env.docker_restarts() == []  # never into a refused config
    assert observe_sync._state(env.rt)["restart"] is True  # pending until promtool accepts it
    sync(env.ctx())
    assert env.docker_restarts() == ["hull-prometheus"] and observe_sync._state(env.rt)["restart"] is False


def test_a_sync_cut_off_before_its_restart_restarts_once_the_recheck_accepts(env, monkeypatch):
    env.observe(NODE)

    def die(*_a, **_kw):
        raise KeyboardInterrupt

    monkeypatch.setattr(observe_sync, "_judge", die)
    monkeypatch.setattr(observe_sync, "_restore", lambda *a, **kw: None)
    with pytest.raises(KeyboardInterrupt):
        sync(env.ctx())
    monkeypatch.undo()
    assert env.docker_restarts() == []
    script(env, 0)  # the same bytes on disk now: accepted, and the restart the cut-off sync owed is done
    sync(env.ctx())
    assert env.docker_restarts() == ["hull-prometheus"] and observe_sync.unverified_ids(env.rt) == set()


def test_a_closer_look_short_of_time_still_checks_one_change_and_asks_for_a_retry(env, monkeypatch):
    monkeypatch.setattr(observe_sync, "PROMTOOL_TIMEOUT_S", 10_000)  # never time for "one more" run
    env.observe(NODE, BEARER)
    env.rt.secrets.set("observe-target-web-2", TOKEN, kind="api_key")
    script(env, 1, 0, 0)  # refused together, fine without both, fine with web-1 (web-2 is left for later)
    sync(env.ctx())
    assert files(env) == ["observe_web-1.yml"] and observe_sync.retry_pending()
    assert observe_sync._state(env.rt)["deferrals"] == 1


def test_a_target_left_without_a_verdict_keeps_the_bytes_the_sync_found(env):
    script(env, 1, 1, 1, 127)  # kept in a broken config; then refused, and promtool stops answering
    env.observe(NODE)
    sync(env.ctx())
    before = (env.scrape_dir / "observe_web-1.yml").read_bytes()
    sync(env.ctx())
    assert (env.scrape_dir / "observe_web-1.yml").read_bytes() == before  # not removed: it was never judged
    assert observe_sync.unverified_ids(env.rt) == {"web-1"} and observe_sync.retry_pending()
    assert env.docker_restarts() == []


def test_retries_stop_after_too_many_syncs_in_a_row_left_changes_unchecked(env, caplog):
    observe_sync._save_state(env.rt, set(), False, observe_sync.DEFER_MAX - 1)
    script(env, 1, 127, 0)  # refused, then no verdict (deferred); later accepted
    env.observe(NODE)
    with caplog.at_level(logging.WARNING):
        sync(env.ctx())
    assert files(env) == [] and not observe_sync.retry_pending() and "in a row" in caplog.text
    assert observe_sync._state(env.rt)["deferrals"] == observe_sync.DEFER_MAX
    sync(env.ctx())  # the next links sync checks it; a sync with a verdict resets the count
    assert files(env) == ["observe_web-1.yml"] and not observe_sync._state_path(env.rt).exists()
