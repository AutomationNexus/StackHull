"""GET /api/metrics: per-app container series from the stats history, and a hub's agent receipt series."""

from __future__ import annotations

import re

import pytest
from _api_helpers import make_api

from stackhull.api.routers import metrics as metrics_router

NOW = 1_800_000_000.0
APP_FAMILIES = {
    "hull_app_cpu_percent": "gauge", "hull_app_memory_bytes": "gauge", "hull_app_memory_limit_bytes": "gauge",
    "hull_app_net_rx_bytes": "gauge", "hull_app_net_tx_bytes": "gauge", "hull_app_up": "gauge",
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
    assert 'hull_app_net_rx_bytes{app="sonarr"} 5' in body
    assert 'hull_app_net_tx_bytes{app="sonarr"} 7' in body
    assert 'hull_app_up{app="sonarr"} 1' in body
    assert "_bytes_total" not in body and "# TYPE hull_app_net_rx_bytes gauge" in body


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


def test_up_covers_installed_apps_only_and_help_names_the_limit_fallback(api):
    _install(api, "sonarr")
    _row(api, "sonarr", age=10)
    _row(api, "leftover", age=10)  # a fresh row of an app that is not installed (any more)
    body = _body(api)
    assert 'hull_app_up{app="sonarr"} 1' in body and 'hull_app_up{app="leftover"}' not in body
    assert 'hull_app_memory_bytes{app="leftover"} 100' in body
    assert "without a limit counts the host's memory" in body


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
    assert 'hull_app_memory_bytes{app="we\\"ird\\\\app\\nx"} 100' in body
    assert metrics_router.escape_label('a"b\\c\nd') == 'a\\"b\\\\c\\nd'


# -- receipt series (hub only) ----------------------------------------------------------------------------------

AGENTS = [
    {"id": "pve-a", "name": "Proxmox A", "kind": "node", "site": "home"},
    {"id": "branch", "name": "Branch", "kind": "site", "site": "branch", "expected": False},
]


def _hub(api):
    api.rt.store.update("federation", {"role": "hub"}, actor="operator")
    api.rt.store.update("observe", {"agents": AGENTS}, actor="operator")


def test_a_hub_exports_expected_and_last_push_per_agent(api):
    from stackhull.observe import state

    _hub(api)
    state.flush(api.rt.db, [state.Push("pve-a", "2027-01-15T08:00:00Z", 10, 100)])
    body = _body(api)
    assert_valid(body)
    assert 'hull_observe_agent_expected{observe_agent="pve-a",observe_site="home",kind="node"} 1' in body
    assert 'hull_observe_agent_expected{observe_agent="branch",observe_site="branch",kind="site"} 0' in body
    ts = int(state.get(api.rt.db, "pve-a").last_push_ts)
    assert f'hull_observe_agent_last_push_timestamp_seconds{{observe_agent="pve-a",observe_site="home",kind="node"}} {ts}' in body
    assert 'hull_observe_agent_last_push_timestamp_seconds{observe_agent="branch",observe_site="branch",kind="site"} 0' in body


def test_no_receipt_series_off_a_hub(api):
    api.rt.store.update("observe", {"agents": AGENTS}, actor="operator")
    body = _body(api)
    assert "hull_observe_agent_" not in body


def test_the_flush_schedule_writes_kept_receipts_without_a_new_push(api, monkeypatch):
    from stackhull.api.routers import observe_ingest
    from stackhull.observe import state

    _hub(api)
    monkeypatch.setattr(observe_ingest, "_flushed_at", 1e18)  # the last write was "just now": the push is kept
    observe_ingest._receipt(api.rt, state.Push("pve-a", "2027-01-15T08:00:00Z", 1, 1))
    assert state.get(api.rt.db, "pve-a") is None
    observe_ingest._flush_due(api.rt)
    assert state.get(api.rt.db, "pve-a").last_push_at == "2027-01-15T08:00:00Z"
    registered = {}
    observe_ingest.register_schedule(type("S", (), {"register": lambda self, n, t, a: registered.update({n: (t, a)})})())
    trigger, action = registered[observe_ingest.FLUSH_KIND]
    assert trigger.seconds == 30 and action is observe_ingest._flush_due


def test_receipt_series_stay_distinct_after_the_hubs_own_push_is_stamped(api):
    """The hub pushes its /api/metrics through its own ingest, which overwrites agent/site: one series per agent."""
    from _wire_helpers import sample, time_series, write_request

    from stackhull.observe import wire

    _hub(api)
    series = []
    for line in _body(api).splitlines():
        if not line.startswith("hull_observe_agent_"):
            continue
        name, _, rest = line.partition("{")
        tags, _, value = rest.rpartition("} ")
        labels = [("__name__", name)] + [tuple(kv.split("=", 1)) for kv in tags.split(",")]
        series.append(time_series([(k, v.strip('"')) for k, v in labels], sample(float(value), 1000)))
    assert len(series) == 2 * len(AGENTS)
    out = wire.rewrite_write_request(write_request(series), agent="hub", site="home")
    seen = []
    for field in wire.iter_fields(out):
        labels = []
        for part in wire.iter_fields(out, field.value_start, field.end):
            if part.number == 1:
                kv = {p.number: out[p.value_start : p.end].decode() for p in wire.iter_fields(out, part.value_start, part.end)}
                labels.append((kv[1], kv[2]))
        seen.append(tuple(labels))
    assert len(set(seen)) == len(seen) == 2 * len(AGENTS)
    agents = {dict(s)["observe_agent"] for s in seen}
    assert agents == {"pve-a", "branch"} and {dict(s)["agent"] for s in seen} == {"hub"}


def test_a_failed_receipt_write_keeps_the_batch_for_the_next_try(api, monkeypatch):
    from stackhull.api.routers import observe_ingest
    from stackhull.observe import state

    _hub(api)
    monkeypatch.setattr(observe_ingest, "_flushed_at", 1e18)
    observe_ingest._receipt(api.rt, state.Push("pve-a", "2027-01-15T08:00:00Z", 1, 1))
    real = state.flush

    def broken(db, pushes):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(state, "flush", broken)
    with pytest.raises(RuntimeError):
        observe_ingest.flush_receipts(api.rt)
    assert observe_ingest._flushed_at == 1e18  # the write time did not move
    observe_ingest._flush_due(api.rt)  # the schedule logs and keeps it again
    monkeypatch.setattr(state, "flush", real)
    assert observe_ingest.flush_receipts(api.rt) == 1
    assert state.get(api.rt.db, "pve-a").last_push_at == "2027-01-15T08:00:00Z"


def test_a_future_dated_row_is_not_fresh(api):
    _install(api, "sonarr")
    _install(api, "radarr")
    _row(api, "sonarr", age=-60)  # written before the clock stepped back a minute
    _row(api, "radarr", age=-3)  # within the small allowance
    body = _body(api)
    assert_valid(body)
    assert 'hull_app_memory_bytes{app="sonarr"}' not in body and 'hull_app_up{app="sonarr"} 0' in body
    assert 'hull_app_up{app="radarr"} 1' in body
