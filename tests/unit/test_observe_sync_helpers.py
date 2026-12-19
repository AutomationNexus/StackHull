"""The observe sync's small helpers: retry scheduling, 1.x file cleanup, state files, locks, push detection."""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import pytest

from stackhull.core import locks
from stackhull.lifecycle import observe_sync as sync
from stackhull.lifecycle import records
from stackhull.links import observe as obs
from stackhull.observe import loki_login
from stackhull.links import reconcile


@pytest.fixture(autouse=True)
def _retry_clean():
    sync._reset_retry()
    yield
    sync._reset_retry()


def rt_in(tmp_path, **extra):
    return SimpleNamespace(paths=SimpleNamespace(stacks=tmp_path), **extra)


# ---------------------------------------------------------------- retry


def test_a_retry_is_due_a_minute_out_and_an_earlier_request_is_kept(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(sync, "_clock", lambda: now[0])
    assert not sync.retry_pending()
    sync.request_retry()
    now[0] = 150.0
    sync.request_retry()
    assert sync.retry_pending() and sync._retry_at[0] == 100.0 + sync.RETRY_S


def test_the_retry_waits_until_due_then_queues_one_sync_and_clears(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(sync, "_clock", lambda: now[0])
    queued = []
    monkeypatch.setattr(reconcile, "request_sync", lambda rt, actor: queued.append(actor) or 7)
    monkeypatch.setattr(sync, "_sync_queued", lambda rt: False)
    assert sync._retry(None) is None  # nothing requested
    sync.request_retry()
    now[0] = sync.RETRY_S - 1
    assert sync._retry(None) is None and not queued and sync.retry_pending()
    now[0] = sync.RETRY_S
    assert sync._retry(None) == 7 and queued == ["system"] and not sync.retry_pending()


def test_a_queued_sync_covers_the_retry(monkeypatch):
    monkeypatch.setattr(sync, "_clock", lambda: 1000.0)
    sync._retry_at[0] = 0.0
    monkeypatch.setattr(sync, "_sync_queued", lambda rt: True)
    monkeypatch.setattr(reconcile, "request_sync", lambda *a, **k: pytest.fail("queued twice"))
    assert sync._retry(None) is None and not sync.retry_pending()


def test_a_failed_queue_rearms_the_retry_without_raising(monkeypatch, caplog):
    monkeypatch.setattr(sync, "_clock", lambda: 1000.0)
    sync._retry_at[0] = 0.0
    monkeypatch.setattr(sync, "_sync_queued", lambda rt: False)

    def boom(rt, actor):
        raise RuntimeError("detail")

    monkeypatch.setattr(reconcile, "request_sync", boom)
    with caplog.at_level(logging.WARNING):
        assert sync._retry(None) is None
    assert sync.retry_pending() and "RuntimeError" in caplog.text and "detail" not in caplog.text


def test_the_schedule_registers_the_retry_inline():
    calls = []
    sync.register_schedule(SimpleNamespace(register=lambda *a: calls.append(a)))
    assert calls[0][0] == sync.RETRY_SCHEDULE and calls[0][2] is sync._retry


# ---------------------------------------------------------------- the pending-restart state file


def test_the_restart_mark_round_trips_with_0600_and_clears(tmp_path):
    rt = rt_in(tmp_path)
    assert sync._restart_pending(rt) is False
    sync._save_restart(rt, True)
    path = sync._state_path(rt)
    assert json.loads(path.read_text()) == {"restart": True} and sync._restart_pending(rt) is True
    sync._save_restart(rt, False)
    assert not path.exists() and sync._restart_pending(rt) is False
    sync._save_restart(rt, False)  # nothing to remove is fine


@pytest.mark.parametrize("content", ["not json", "[1]", "null"])
def test_an_unreadable_state_file_means_one_restart(tmp_path, content, caplog):
    rt = rt_in(tmp_path)
    path = sync._state_path(rt)
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        assert sync._restart_pending(rt) is True
    assert "restarts once" in caplog.text


def test_a_state_file_that_says_no_restart_is_not_pending(tmp_path):
    rt = rt_in(tmp_path)
    path = sync._state_path(rt)
    path.parent.mkdir(parents=True)
    path.write_text('{"restart": false, "other": 1}', encoding="utf-8")
    assert sync._restart_pending(rt) is False


# ---------------------------------------------------------------- 1.x scrape files


def _stack(tmp_path, names, listed=()):
    scrape = tmp_path / sync.APP / "files" / "scrape"
    scrape.mkdir(parents=True)
    for n in names:
        (scrape / n).write_text("x", encoding="utf-8")
    if listed:
        (tmp_path / sync.APP / ".hook-files").write_text("\n".join(listed) + "\n", encoding="utf-8")
    return scrape


def test_only_1x_scrape_names_are_listed_and_sorted(tmp_path):
    _stack(tmp_path, ["observe_b.yml", "observe_a.cred", "federation-x.yml", "keep.yml", "observe_.yml", "alloy.yml"])
    (tmp_path / sync.APP / "files" / "scrape" / "observe_dir.yml").mkdir()
    assert sync._legacy_files(rt_in(tmp_path)) == ["scrape/federation-x.yml", "scrape/observe_a.cred",
                                                    "scrape/observe_b.yml"]
    assert sync._legacy_files(rt_in(tmp_path / "nowhere")) == []


def test_removing_the_1x_files_updates_the_side_list_and_the_restart_mark(tmp_path):
    scrape = _stack(tmp_path, ["observe_a.yml", "keep.yml"], listed=["scrape/observe_a.yml", "scrape/keep.yml"])
    rt = rt_in(tmp_path)
    sync._save_restart(rt, True)
    assert sync._remove_files(rt) is True
    assert sorted(p.name for p in scrape.iterdir()) == ["keep.yml"]
    assert (tmp_path / sync.APP / ".hook-files").read_text() == "scrape/keep.yml\n"
    assert not sync._state_path(rt).exists()
    assert sync._remove_files(rt) is False


def test_removing_the_last_listed_file_empties_the_side_list(tmp_path):
    _stack(tmp_path, ["federation-x.yml"], listed=["scrape/federation-x.yml"])
    assert sync._remove_files(rt_in(tmp_path)) is True
    assert (tmp_path / sync.APP / ".hook-files").read_text() == ""


def test_removing_without_a_side_list_still_removes_the_files(tmp_path):
    scrape = _stack(tmp_path, ["observe_a.yml"])
    assert sync._remove_files(rt_in(tmp_path)) is True and not list(scrape.iterdir())


# ---------------------------------------------------------------- the datasource the rules query


class Files:
    def __init__(self, text):
        self.text = text

    def read(self, root, rel):
        assert (root, rel) == ("stack", obs.datasource_file(sync.APP))
        return self.text


@pytest.mark.parametrize(("text", "linked"), [
    ("datasources:\n  - name: P\n", True),
    ("deleteDatasources:\n  - name: P\n", False),
    ("datasources: []\n", False),
    ("{: bad yaml", False),
    ("- a list", False),
    (None, False),
])
def test_the_datasource_counts_only_while_it_is_provisioned(text, linked):
    assert sync._datasource_linked(SimpleNamespace(files=Files(text))) is linked


def _rules_rt(monkeypatch, *, installed=("prometheus",), agents=()):
    monkeypatch.setattr(records, "installed_apps", lambda db: list(installed))
    observe = SimpleNamespace(agents=list(agents), agent_silent_s=180)
    return SimpleNamespace(db=None, settings=SimpleNamespace(observe=observe, site=SimpleNamespace(id="hub")))


def test_no_rules_without_the_datasource_prometheus_or_an_agent(monkeypatch):
    assert sync.rules_text(_rules_rt(monkeypatch, agents=[object()]), linked=False) is None
    assert sync.rules_text(_rules_rt(monkeypatch, installed=(), agents=[object()]), linked=True) is None
    assert sync.rules_text(_rules_rt(monkeypatch), linked=True) is None


def test_rules_are_written_for_a_hub_with_an_agent(monkeypatch):
    scrape = SimpleNamespace(interval_s=None, enabled=True, alerts=True)
    agent = SimpleNamespace(scrape=[scrape])
    text = sync.rules_text(_rules_rt(monkeypatch, agents=[agent]), linked=True)
    assert text and obs.RULE_UID_PREFIX in text


# ---------------------------------------------------------------- notification sync trigger


def test_a_channel_kind_grafana_does_not_use_queues_nothing(monkeypatch):
    monkeypatch.setattr(reconcile, "request_sync", lambda *a, **k: pytest.fail("queued"))
    sync.request_notify_sync(SimpleNamespace(db=None), "webhook", None)
    sync.request_notify_sync(SimpleNamespace(db=None))


def test_an_ntfy_change_queues_a_sync_only_with_grafana_installed(monkeypatch):
    queued = []
    monkeypatch.setattr(reconcile, "request_sync", lambda rt, actor: queued.append(actor))
    monkeypatch.setattr(records, "installed_apps", lambda db: ["prometheus"])
    sync.request_notify_sync(SimpleNamespace(db=None), "ntfy")
    assert queued == []
    monkeypatch.setattr(records, "installed_apps", lambda db: ["grafana"])
    sync.request_notify_sync(SimpleNamespace(db=None), "webhook", "smtp", actor="alice")
    assert queued == ["alice"]


def test_a_failed_notify_queue_is_logged_not_raised(monkeypatch, caplog):
    def boom(db):
        raise OSError("disk")

    monkeypatch.setattr(records, "installed_apps", boom)
    with caplog.at_level(logging.WARNING):
        sync.request_notify_sync(SimpleNamespace(db=None), "smtp")
    assert "OSError" in caplog.text


def test_an_unreadable_notify_state_is_empty(tmp_path, caplog):
    rt = rt_in(tmp_path)
    assert sync._notify_state(rt) == {}
    path = sync._notify_state_path(rt)
    path.parent.mkdir(parents=True)
    path.write_text("{bad", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        assert sync._notify_state(rt) == {}
    path.write_text("[1]", encoding="utf-8")
    assert sync._notify_state(rt) == {}
    path.write_text('{"a": 1}', encoding="utf-8")
    assert sync._notify_state(rt) == {"a": 1}


# ---------------------------------------------------------------- does the hub push itself


def _hub(tmp_path, monkeypatch, *, role="hub", installed=("alloy",), running=True, config=None):
    monkeypatch.setattr(records, "installed_apps", lambda db: list(installed))
    state = {"State": {"Running": running}}
    docker = SimpleNamespace(inspect_container=lambda name: state)
    if config is not None:
        path = tmp_path / sync.ALLOY_APP / "files" / obs.ALLOY_FILE
        path.parent.mkdir(parents=True)
        path.write_bytes(config.encode("utf-8"))  # bytes: no CRLF on Windows
    return SimpleNamespace(db=None, paths=SimpleNamespace(stacks=tmp_path), docker=docker,
                           settings=SimpleNamespace(federation=SimpleNamespace(role=role)))


def test_a_running_alloy_with_the_daemon_scrape_means_the_hub_pushes_itself(tmp_path, monkeypatch):
    cfg = obs.alloy_config("http://loki:3100/loki/api/v1/push", f"// push\n{sync.DAEMON_JOB} {{\n}}\n")
    assert sync.hub_pushes_itself(_hub(tmp_path, monkeypatch, config=cfg)) is True


@pytest.mark.parametrize("kwargs", [{"role": "spoke"}, {"installed": ()}, {"running": False},
                                    {"config": "hand written"}, {"config": obs.alloy_config(None)}])
def test_anything_less_keeps_the_direct_scrape(tmp_path, monkeypatch, kwargs):
    kwargs.setdefault("config", obs.alloy_config(None))
    assert sync.hub_pushes_itself(_hub(tmp_path, monkeypatch, **kwargs)) is False


def test_no_config_file_or_a_docker_error_keeps_the_direct_scrape(tmp_path, monkeypatch):
    assert sync.hub_pushes_itself(_hub(tmp_path, monkeypatch)) is False
    rt = _hub(tmp_path, monkeypatch)

    def boom(name):
        raise RuntimeError("docker down")

    rt.docker.inspect_container = boom
    assert sync._alloy_running(rt) is False


def test_an_inspect_without_state_is_not_running(tmp_path, monkeypatch):
    rt = _hub(tmp_path, monkeypatch)
    rt.docker.inspect_container = lambda name: None
    assert sync._alloy_running(rt) is False


# ---------------------------------------------------------------- the section lock


def test_a_busy_section_is_skipped_logged_and_retried(monkeypatch, tmp_path):
    lines = []
    jctx = SimpleNamespace(runtime=SimpleNamespace(paths=tmp_path), log=lines.append)

    def busy(*a, **k):
        raise locks.LockBusy("held")

    monkeypatch.setattr(locks, "acquire", busy)
    monkeypatch.setattr(locks, "held", lambda: [])
    ran = []
    assert sync._section(jctx, "grafana", lambda j: ran.append(1) or True) is False
    assert not ran and sync.retry_pending() and "app:grafana" in lines[0]


def test_a_section_under_a_held_lock_runs_without_taking_it(monkeypatch):
    monkeypatch.setattr(locks, "held", lambda: ["app:loki"])
    monkeypatch.setattr(locks, "acquire", lambda *a, **k: pytest.fail("taken again"))
    jctx = SimpleNamespace(runtime=SimpleNamespace(paths=None))
    assert sync._section(jctx, "loki", lambda j: True) is True


def test_run_runs_the_four_sections_in_lock_order_and_ors_the_results(monkeypatch):
    order = []

    def fake(jctx, app, fn):
        order.append(app)
        return app == "alloy"

    monkeypatch.setattr(sync, "_section", fake)
    assert sync.run(object()) is True
    assert order == ["prometheus", "grafana", "loki", "alloy"]


# ---------------------------------------------------------------- loki login rotation helpers


def test_a_loki_rotation_declares_alloys_lock_only_when_alloy_is_installed(monkeypatch):
    rt = SimpleNamespace(db=None)
    monkeypatch.setattr(records, "installed_apps", lambda db: ["loki", "alloy"])
    assert loki_login.rotation_locks(rt, loki_login.APP, loki_login.SECRET) == ["app:alloy"]
    assert loki_login.rotation_locks(rt, "loki", "other") == []
    assert loki_login.rotation_locks(rt, "grafana", loki_login.SECRET) == []
    monkeypatch.setattr(records, "installed_apps", lambda db: ["loki"])
    assert loki_login.rotation_locks(rt, loki_login.APP, loki_login.SECRET) == []

    def boom(db):
        raise RuntimeError

    monkeypatch.setattr(records, "installed_apps", boom)
    assert loki_login.rotation_locks(rt, loki_login.APP, loki_login.SECRET) == []


def test_only_lokis_own_password_rotation_re_renders_the_edge(monkeypatch):
    seen = []
    monkeypatch.setattr(loki_login.prometheus_login, "request_edge", lambda rt: seen.append(rt))
    loki_login.after_rotation("rt", "loki", "other")
    loki_login.after_rotation("rt", "grafana", loki_login.SECRET)
    assert seen == []
    loki_login.after_rotation("rt", loki_login.APP, loki_login.SECRET)
    assert seen == ["rt"]


def test_the_login_is_not_read_from_a_store_that_fails(caplog):
    class Broken:
        def get(self, name):
            raise RuntimeError("store down")

    with caplog.at_level(logging.WARNING):
        assert loki_login.edge_logins(Broken()) == {}
    assert "RuntimeError" in caplog.text and "store down" not in caplog.text
