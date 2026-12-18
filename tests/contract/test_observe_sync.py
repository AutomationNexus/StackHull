"""Observe targets through the real link engine: the links sync writes each target's scrape file and credential.

The files go through a Prometheus hook context (``.hook-files``), so a render keeps them and drift never reports
them. A changed file is checked by ``promtool`` in the container (scripted here) and restored when it is refused.
"""

from __future__ import annotations


import pytest
import yaml
from _observe_helpers import observe_env

from stackhull.core.settings import ObserveSettings
from stackhull.docker.controller import ExecResult
from stackhull.lifecycle import observe_sync
from stackhull.links import reconcile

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
