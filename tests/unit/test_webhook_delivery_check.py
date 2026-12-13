"""The ``apps.webhook_delivery`` doctor check: sink rows without fields and failed webhook calls are visible."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from stackhull.apps import webhook_delivery_check as wd
from stackhull.apps.registry import Registry
from stackhull.core.db import Database
from stackhull.lifecycle import records
from stackhull.render.compose import config_dir

SRC = Path(__file__).resolve().parents[2] / "src"
FULL = {"id": "crossseed", "alias": "crossseed", "port": 2468, "path": "/api/webhook", "header": "X-Api-Key",
        "scheme": None, "fields": {"infoHash": "$5"}, "require": []}  # fmt: skip
LEGACY = {"id": "sinkbox", "alias": "sinkbox", "port": 2470, "path": "/api/webhook", "header": "X-Api-Key",
          "scheme": None}  # fmt: skip
KEY = "k3y-should-never-show"


@pytest.fixture
def host(tmp_path):
    db = Database(tmp_path / "state.db")
    db.migrate()
    records.upsert_app(db, "qbittorrent", options={}, exposure="domain", auth_mode="app")
    records.mark_installed(db, "qbittorrent", 1)
    registry = Registry.load()
    settings = SimpleNamespace(paths=SimpleNamespace(config_root=str(tmp_path / "cfg")))
    paths = SimpleNamespace(stacks=tmp_path / "stacks")
    files = paths.stacks / "qbittorrent" / "files"
    files.mkdir(parents=True)
    (files / "webhooks.env").write_text(f"HULL_SINK_CROSSSEED_KEY='{KEY}'\n", encoding="utf-8")
    delivery = Path(config_dir(registry.get("qbittorrent"), settings.paths.config_root, {})) / wd.DELIVERY_DIR
    ctx = SimpleNamespace(db=db, settings=settings, registry=registry, paths=paths)
    yield SimpleNamespace(ctx=ctx, files=files, delivery=delivery)
    db.close()


def sinks(host, *rows):
    (host.files / "sinks.json").write_text(json.dumps(list(rows)), encoding="utf-8")


def fail(host, sink, age_s, code=22):
    host.delivery.mkdir(parents=True, exist_ok=True)
    (host.delivery / f"{sink}.failed").write_text(f"{int(time.time()) - age_s} {code}\n", encoding="utf-8")


def text(r):
    return f"{r.summary} {r.hint} {r.data}"


def test_linked_sinks_without_failures_are_ok(host):
    sinks(host, FULL)
    r = wd.check_webhook_delivery(host.ctx)
    assert r.status == "ok" and r.data["failed"] == [] and r.data["without_fields"] == []


def test_a_sink_row_without_fields_warns_and_names_the_sink(host):
    sinks(host, FULL, LEGACY)
    r = wd.check_webhook_delivery(host.ctx)
    assert r.status == "warn" and "sinkbox has no webhook fields" in r.summary
    assert r.data["without_fields"] == ["sinkbox"] and "sync" in r.hint


def test_a_failed_call_in_the_last_week_warns_with_its_age_and_exit_code(host):
    sinks(host, FULL)
    fail(host, "crossseed", age_s=2 * 3600, code=22)
    r = wd.check_webhook_delivery(host.ctx)
    assert r.status == "warn" and "crossseed failed 2 h ago (curl exit 22)" in r.summary
    assert KEY not in text(r) and "http://" not in text(r)


def test_an_old_failure_and_a_failure_of_an_unlinked_sink_are_ok(host):
    sinks(host, FULL)
    fail(host, "crossseed", age_s=8 * 24 * 3600)
    fail(host, "gonesink", age_s=60)
    assert wd.check_webhook_delivery(host.ctx).status == "ok"


def test_an_unreadable_failure_file_falls_back_to_its_time_and_says_no_code(host):
    sinks(host, FULL)
    host.delivery.mkdir(parents=True)
    (host.delivery / "crossseed.failed").write_text("garbage\n", encoding="utf-8")
    r = wd.check_webhook_delivery(host.ctx)
    assert r.status == "warn" and "curl exit" not in r.summary


@pytest.mark.skipif(sys.platform != "linux", reason="POSIX symlinks")
def test_a_symlinked_failure_file_is_not_followed(host, tmp_path):
    sinks(host, FULL)
    host.delivery.mkdir(parents=True)
    target = tmp_path / "elsewhere"
    target.write_text(f"{int(time.time())} 7\n", encoding="utf-8")
    os.symlink(target, host.delivery / "crossseed.failed")
    assert wd.check_webhook_delivery(host.ctx).status == "ok"


def test_nothing_is_reported_when_no_sink_is_linked(host):
    assert wd.check_webhook_delivery(host.ctx) is None  # no sinks.json yet
    sinks(host)
    assert wd.check_webhook_delivery(host.ctx) is None  # an empty list


def test_an_unreadable_config_dir_reports_nothing_instead_of_crashing(host, monkeypatch):
    sinks(host, FULL)
    fail(host, "crossseed", age_s=60)

    def denied(self):
        raise PermissionError(13, "denied")

    monkeypatch.setattr(Path, "is_symlink", denied)
    r = wd.check_webhook_delivery(host.ctx)
    assert r.status == "ok" and r.data["failed"] == []


def test_the_fields_predicate_accepts_only_a_non_empty_mapping():
    assert wd.has_fields(FULL) and not wd.has_fields(LEGACY)
    assert not wd.has_fields({**FULL, "fields": {}}) and not wd.has_fields({**FULL, "fields": ["infoHash"]})


def test_nothing_is_reported_when_qbittorrent_is_not_installed(tmp_path):
    db = Database(tmp_path / "state.db")
    db.migrate()
    ctx = SimpleNamespace(db=db, settings=SimpleNamespace(paths=SimpleNamespace(config_root=str(tmp_path))),
                          registry=Registry.load(), paths=SimpleNamespace(stacks=tmp_path))  # fmt: skip
    assert wd.check_webhook_delivery(ctx) is None
    db.close()


def test_importing_the_runtime_registers_the_webhook_delivery_check():
    probe = (
        "import stackhull.core.runtime\n"
        "from stackhull.core import checks\n"
        f"print({wd.CHECK!r} in checks._REGISTRY)\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        cwd=str(SRC.parent),
        env={**os.environ, "PYTHONPATH": str(SRC)},
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["True"], done.stderr
