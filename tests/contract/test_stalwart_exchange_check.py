"""WP-348b: the doctor check ``apps.stalwart_exchange`` (stale roles on a 1.2 host)."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from test_stalwart_exchange import existing
from test_stalwart_hooks import seed_marker

from stackhull.apps import stalwart_exchange_check as chk


def ctx(env):
    rt = env.rt
    chk.config_dir = lambda *a, **k: str(env.dir("stalwart") / "g1" / "etc")  # the pilot's config root is a temp dir
    return SimpleNamespace(db=rt.db, settings=rt.settings, registry=rt.registry, docker=rt.docker)


@pytest.fixture(autouse=True)
def _restore():
    real = chk.config_dir
    yield
    chk.config_dir = real


def test_a_1_2_host_without_the_marker_warns_with_the_retry_and_never_says_enable(pilot, monkeypatch):
    env = pilot("stalwart")
    existing(env, monkeypatch, tag="v1.2.3")
    res = chk.check_stalwart_exchange(ctx(env))
    assert res.status == "warn" and "cs redeploy stalwart" in res.hint and "exchange enable" not in res.hint


def test_a_current_marker_is_ok(pilot, monkeypatch):
    env = pilot("stalwart")
    existing(env, monkeypatch, tag="v1.2.3", marker="1.2")
    assert chk.check_stalwart_exchange(ctx(env)).status == "ok"


def test_a_1_1_host_is_not_stale(pilot, monkeypatch):
    env = pilot("stalwart")
    existing(env, monkeypatch, tag="v1.1.1")
    assert chk.check_stalwart_exchange(ctx(env)).status == "ok"


def test_a_recent_failure_warns_even_with_a_marker(pilot, monkeypatch):
    env = pilot("stalwart")
    existing(env, monkeypatch, tag="v1.2.3", marker="1.2")
    seed_marker(env, "1.2")
    path = env.dir("stalwart") / "g1" / "etc" / "cs-role-permissions-failed"
    path.write_text(f"{int(time.time())} 3\n", encoding="utf-8")
    res = chk.check_stalwart_exchange(ctx(env))
    assert res.status == "warn" and res.data == {"attempts": "3"}


def test_an_uninstalled_or_generation_0_stalwart_is_skipped(pilot):
    env = pilot("stalwart")
    assert chk.check_stalwart_exchange(ctx(env)) is None
