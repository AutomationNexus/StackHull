"""GET /api/metrics: per-app container series from the stats history, and a hub's agent receipt series."""

from __future__ import annotations

import re

import pytest
from _api_helpers import make_api

from stackhull.api.routers import metrics as metrics_router

NOW = 1_800_000_000.0
APP_FAMILIES = {
    "hull_app_cpu_percent": "gauge", "hull_app_memory_bytes": "gauge", "hull_app_memory_limit_bytes": "gauge",
    "hull_app_net_rx_bytes_total": "counter", "hull_app_net_tx_bytes_total": "counter", "hull_app_up": "gauge",
}  # fmt: skip
SAMPLE = re.compile(r'^[a-zA-Z_:][a-zA-Z0-9_:]*(\{([a-zA-Z_][a-zA-Z0-9_]*="([^"\\\n]|\\["\\n])*",?)*\})? -?[0-9.e+]+$')


@pytest.fixture
def api(cli, monkeypatch):
    monkeypatch.setattr(metrics_router, "_now", lambda: NOW)
    return make_api(cli)


def _row(api, app, age, cpu=12.5, mem=100, limit=1000, rx=5, tx=7):
    with api.rt.db.transaction() as conn:
        conn.execute(
            "INSERT INTO stats_container(at, app, cpu_percent, mem_used, mem_limit, net_rx_bytes, net_tx_bytes) "
            "VALUES (?,?,?,?,?,?,?)", (NOW - age, app, cpu, mem, limit, rx, tx),
        )  # fmt: skip


def _install(api, app):
    with api.rt.db.transaction() as conn:
        conn.execute(
            "INSERT INTO apps(id, installed, desired_state, options_json, exposure, auth_mode, created_at, updated_at)"
            " VALUES (?, 1, 'running', '{}', 'internal', 'none', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
            (app,),
        )


def _body(api) -> str:
    r = api.client().get("/api/metrics")
    assert r.status_code == 200
    return r.text


def assert_valid(body: str) -> None:
    """Every family has exactly one HELP and one TYPE, before its samples, and every sample line parses."""
    seen_help: dict[str, int] = {}
    seen_type: dict[str, int] = {}
    for i, line in enumerate(body.splitlines()):
        if line.startswith("# HELP "):
            name = line.split()[2]
            assert name not in seen_help, f"HELP twice: {name}"
            seen_help[name] = i
        elif line.startswith("# TYPE "):
            name = line.split()[2]
            assert name not in seen_type, f"TYPE twice: {name}"
            assert line.split()[3] in ("gauge", "counter")
            seen_type[name] = i
        else:
            assert SAMPLE.match(line), line
            name = re.split(r"[{ ]", line, maxsplit=1)[0]
            assert name in seen_type and seen_help[name] < seen_type[name] < i, line
    assert body.endswith("\n")


def test_fresh_rows_export_every_family_once_with_its_type(api):
    _install(api, "sonarr")
    _row(api, "sonarr", age=120, cpu=99.0)  # an older row of the same app is ignored
    _row(api, "sonarr", age=30)
    body = _body(api)
    assert_valid(body)
    for fam, kind in APP_FAMILIES.items():
        assert f"# TYPE {fam} {kind}" in body
    assert 'hull_app_cpu_percent{app="sonarr"} 12.500' in body
    assert 'hull_app_memory_bytes{app="sonarr"} 100' in body
    assert 'hull_app_memory_limit_bytes{app="sonarr"} 1000' in body
    assert 'hull_app_net_rx_bytes_total{app="sonarr"} 5' in body
    assert 'hull_app_net_tx_bytes_total{app="sonarr"} 7' in body
    assert 'hull_app_up{app="sonarr"} 1' in body


def test_a_row_older_than_90_s_is_omitted(api):
    _install(api, "sonarr")
    _install(api, "radarr")
    _row(api, "sonarr", age=91)
    _row(api, "radarr", age=89)
    body = _body(api)
    assert_valid(body)
    assert 'app="radarr"' in body
    assert 'hull_app_memory_bytes{app="sonarr"}' not in body
    assert 'hull_app_up{app="sonarr"} 0' in body  # the sampler is fresh, so the installed app reads down
    assert 'hull_app_up{app="radarr"} 1' in body


def test_a_stopped_sampler_omits_every_app_family(api):
    _install(api, "sonarr")
    _row(api, "sonarr", age=600)
    body = _body(api)
    assert_valid(body)
    for fam in APP_FAMILIES:
        assert fam not in body


def test_a_null_cpu_omits_only_that_sample(api):
    _row(api, "sonarr", age=10, cpu=None)
    body = _body(api)
    assert_valid(body)
    assert "hull_app_cpu_percent" not in body
    assert 'hull_app_memory_bytes{app="sonarr"} 100' in body


def test_label_values_are_escaped(api):
    _row(api, 'we"ird\\app\nx', age=10)
    body = _body(api)
    assert_valid(body)
    assert 'hull_app_up{app="we\\"ird\\\\app\\nx"} 1' in body
    assert metrics_router.escape_label('a"b\\c\nd') == 'a\\"b\\\\c\\nd'
