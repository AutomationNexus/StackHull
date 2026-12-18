"""The observe sync's plumbing: the links sync's hook around it and the delayed retry a skipped section asks for."""

from __future__ import annotations

import pytest
from _observe_helpers import observe_env

from stackhull.lifecycle import observe_sync
from stackhull.links import reconcile


@pytest.fixture
def env(state_dir, tmp_path, monkeypatch):
    e = observe_env(state_dir, tmp_path, monkeypatch, "prometheus")
    observe_sync._reset_retry()
    yield e
    observe_sync._reset_retry()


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
