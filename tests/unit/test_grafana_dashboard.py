"""The provisioned Grafana dashboards: "Stackhull overview", "StackHull Proxmox" and "StackHull hosts" (provider file,
JSON models, data source variables)."""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Iterator
from typing import Any

import pytest
import yaml

from stackhull.apps.registry import Registry
from stackhull.core import naming
import stackhull.links.observe as obs
from stackhull.render.files import load_templates, render_files

PROVIDER = f"dashboards/{naming.GRAFANA_PROVIDER_FILE}"
DASHBOARD = f"{naming.GRAFANA_DIR}/hull-overview.json"
# the observe targets' dashboards: Prometheus only, filtered by the ``hull_target`` and ``host`` variables
OBSERVE_DASHBOARDS = {"hull-proxmox": "StackHull Proxmox", "hull-hosts": "StackHull hosts"}
# the push-observe dashboards: Prometheus only, filtered by the ``site`` and ``agent`` variables
PUSH_DASHBOARDS = {"hull-estate": "StackHull estate", "hull-storage": "StackHull storage and backups",
                   "hull-probes": "StackHull probes and certificates", "hull-containers": "StackHull containers"}
DASHBOARDS = (DASHBOARD, *(f"{naming.GRAFANA_DIR}/{uid}.json" for uid in (*OBSERVE_DASHBOARDS, *PUSH_DASHBOARDS)))
VARIABLES = {"ds_prom": ("prometheus", "${ds_prom}"), "ds_loki": ("loki", "${ds_loki}")}
# Grafana's named colours, and the one neutral grey of the "Scrape targets" base step (an empty panel must not look red)
COLOURS = {"green", "red", "yellow", "blue", "orange", "#6E7681"}
# Metrics the exporters, Prometheus and Loki provide; the command tag is not part of their names.
NON_TAG_METRICS = frozenset({
    "up", "monitor_status",
    "traefik_service_requests_total", "traefik_service_request_duration_seconds_bucket",
    "prometheus_tsdb_head_series",
    "loki_distributor_bytes_received_total", "loki_write_dropped_entries_total", "loki_write_batch_retries_total",
    "sonarr_episode_missing_total", "radarr_movie_missing_total", "lidarr_albums_missing_total",
    "sonarr_episode_cutoff_unmet_total", "radarr_movie_cutoff_unmet_total",
    "sonarr_system_health_issues", "radarr_system_health_issues", "lidarr_system_health_issues",
    "prowlarr_system_health_issues",
    "sabnzbd_speed_bps", "sabnzbd_queue_length", "qbittorrent_global_download_speed_bytes",
    "prowlarr_history_total", "sonarr_history_total", "radarr_history_total", "lidarr_history_total",
    # node_exporter (an observe ``node`` target)
    "node_cpu_seconds_total", "node_memory_MemAvailable_bytes", "node_memory_MemTotal_bytes", "node_load5",
    "node_filesystem_avail_bytes", "node_filesystem_size_bytes", "node_network_receive_bytes_total",
    "node_network_transmit_bytes_total", "node_systemd_unit_state",
    # prometheus-pve-exporter 3.x (an observe ``pve`` target)
    "pve_up", "pve_cpu_usage_ratio", "pve_memory_usage_bytes", "pve_memory_size_bytes", "pve_disk_usage_bytes",
    "pve_disk_size_bytes", "pve_guest_info", "pve_onboot_status",
    # Alloy's blackbox probes, node_exporter's zfs collector and smartctl_exporter
    "probe_success", "probe_http_status_code", "probe_duration_seconds", "probe_ssl_earliest_cert_expiry",
    "node_zfs_zpool_state", "smartctl_device_smart_status",
})  # fmt: skip
# The metrics Stackhull exposes itself: each name is one ``naming.metric(...)`` builds.
TAG_METRICS = frozenset(naming.metric(name) for name in (
    "db_connections", "jobs", "jobs_oldest_queued_seconds", "process_open_fds", "scheduler_lag_seconds"))
# The series the hub, the daemons and the node agents' backup script push (the push dashboards read them).
PUSH_TAG_METRICS = frozenset(naming.metric(name) for name in (
    "observe_agent_expected", "observe_agent_last_push_timestamp_seconds", "apps_total", "apps_unhealthy",
    "updates_available", "app_up", "app_cpu_percent", "app_memory_bytes", "app_net_rx_bytes", "app_net_tx_bytes",
    "backup_last_success_timestamp_seconds", "backup_last_result", "backup_job_covered"))
# The words inside a PromQL expression that are not metric selectors: keywords, functions and label names.
NOT_A_METRIC = frozenset({
    "by", "code", "histogram_quantile", "label_replace", "le", "min", "or", "rate", "reason", "service", "status",
    "sum", naming.METRIC_APP_LABEL,
    "avg", "count", "on", "group_left", "mode", "state", "fstype", "device", "id", "host", "bool",
    obs.TARGET_LABEL, obs.TARGET_KIND_LABEL,
    "time", "vector", "clamp_min", "deriv", "max", "and", "observe_agent", "observe_site", "site", "agent", "vmid", "app"})  # fmt: skip
_WORD = re.compile(r"(?<![0-9A-Za-z_:])[A-Za-z_:][A-Za-z0-9_:]*")


@pytest.fixture(scope="module")
def templates() -> dict[str, str]:
    return load_templates("grafana")


@pytest.fixture(scope="module")
def dash(templates) -> dict[str, Any]:
    return json.loads(templates[DASHBOARD])


@pytest.fixture(scope="module")
def dashboards(templates) -> dict[str, dict[str, Any]]:
    return {rel: json.loads(templates[rel]) for rel in DASHBOARDS}


@pytest.fixture(scope="module")
def provider(templates) -> dict[str, Any]:
    return yaml.safe_load(templates[PROVIDER])


def _walk(node: Any, path: str = "$") -> Iterator[tuple[str, Any]]:
    """Every (path, value) in a JSON document, containers and leaves alike."""
    yield path, node
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _walk(value, f"{path}.{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _walk(value, f"{path}[{i}]")


def _panels(dash: dict[str, Any]) -> list[dict[str, Any]]:
    """The panels of the dashboard, including those nested in a collapsed row."""
    found = [p for p in dash["panels"]]
    found += [n for p in dash["panels"] for n in p.get("panels", [])]
    return found


def test_the_json_parses_and_identifies_the_dashboard(dash):
    assert (dash["uid"], dash["title"]) == ("hull-overview", "Stackhull overview")
    assert dash["schemaVersion"] >= 39 and dash["refresh"] == "1m"
    assert dash["time"] == {"from": "now-6h", "to": "now"}
    assert dash["tags"] == ["stackhull"]


def test_every_data_source_is_a_template_variable_never_a_hard_coded_uid(dash):
    sources = [(p, v) for p, v in _walk(dash) if p.endswith(".datasource")]
    assert len(sources) == 22 + 29 + 1  # the 22 non-row panels, their 29 targets and the ``app`` variable's query
    for path, value in sources:
        assert isinstance(value, dict), path
        assert (value["type"], value["uid"]) in VARIABLES.values(), path
    # the provisioned uids appear only as the variables' defaults (hull-prometheus / hull-loki when they exist)
    named = {p: v for p, v in _walk(dash) if isinstance(v, str) and v in {"hull-prometheus", "hull-loki"}}
    assert named == {"$.templating.list[0].current.value": "hull-prometheus", "$.templating.list[1].current.value": "hull-loki"}


def test_a_panel_and_its_targets_use_the_same_data_source(dash):
    for panel in _panels(dash):
        if panel["type"] == "row":
            assert "datasource" not in panel and "targets" not in panel
            continue
        assert panel["targets"], panel["title"]
        assert {json.dumps(t["datasource"], sort_keys=True) for t in panel["targets"]} == {
            json.dumps(panel["datasource"], sort_keys=True)}, panel["title"]
        for target in panel["targets"]:
            assert target["expr"].strip() and re.fullmatch(r"[A-Z]", target["refId"])


def test_the_variables_pick_the_data_sources_and_the_apps(dash):
    ds_prom, ds_loki, app = dash["templating"]["list"]
    assert [(v["name"], v["type"], v["query"]) for v in (ds_prom, ds_loki)] == [
        ("ds_prom", "datasource", "prometheus"), ("ds_loki", "datasource", "loki")]
    assert (ds_prom["current"]["value"], ds_loki["current"]["value"]) == ("hull-prometheus", "hull-loki")
    assert (app["name"], app["type"], app["definition"]) == ("app", "query", "label_values(app)")
    assert app["datasource"] == {"type": "loki", "uid": "${ds_loki}"}
    assert app["multi"] and app["includeAll"] and app["allValue"] == ".+" and app["current"]["value"] == ["$__all"]


def test_every_panel_has_a_title_and_a_unique_id(dash):
    panels = _panels(dash)
    assert panels and all(p["title"].strip() for p in panels)
    ids = [p["id"] for p in panels]
    assert len(ids) == len(set(ids))


def test_the_rows_are_apps_traffic_logs_the_collapsed_observe_stack_and_the_exporters(dash):
    top = [(p["title"], p["type"]) for p in dash["panels"]]
    assert [t for t, kind in top if kind == "row"] == ["Apps", "Traffic (Traefik)", "Logs (Loki)", "Observe stack",
                                                        "Arr and downloads", "Stackhull daemon"]
    rows = {p["title"]: p for p in dash["panels"] if p["type"] == "row"}
    assert [r["collapsed"] for r in rows.values()] == [False, False, False, True, False, False]
    assert [p["title"] for p in rows["Observe stack"]["panels"]] == [
        "Prometheus head series", "Loki ingested bytes per second", "Alloy drops and retries"]
    # a collapsed row keeps its panels inside it, an open row's panels follow it at the top level
    assert not any(rows[r]["panels"] for r in ("Apps", "Traffic (Traefik)", "Logs (Loki)", "Arr and downloads", "Stackhull daemon"))
    assert [t for t, kind in top if kind != "row"] == [
        "Scrape targets", "Uptime Kuma monitors", "Requests per second", "4xx and 5xx rate", "p95 latency",
        "Log lines per app", "Errors and warnings", "Missing media", "Cutoff unmet", "App health warnings",
        "SABnzbd download speed", "SABnzbd queue", "qBittorrent download speed", "Prowlarr history",
        "Arr history", "DB connections and open fds", "Jobs queued and running", "Oldest queued job age",
        "Scheduler lag"]


def test_lidarrs_missing_count_sits_on_missing_media_not_cutoff_unmet(dash):
    by_title = {p["title"]: p for p in dash["panels"] if p["type"] != "row"}
    missing = {t["expr"] for t in by_title["Missing media"]["targets"]}
    cutoff = [t["expr"] for t in by_title["Cutoff unmet"]["targets"]]
    assert "sum by (hull_app) (lidarr_albums_missing_total)" in missing
    assert not any("lidarr_" in expr for expr in cutoff)


def test_the_traefik_queries_strip_the_file_provider_suffix_from_the_service(dash):
    traffic = [p for p in dash["panels"] if p["title"] in {"Requests per second", "4xx and 5xx rate", "p95 latency"}]
    exprs = [t["expr"] for p in traffic for t in p["targets"]]
    assert len(exprs) == 4 and all('label_replace(' in e and '"(.+)@.+"' in e for e in exprs)
    assert all("traefik_service_" in e for e in exprs)


def test_the_logs_queries_and_the_app_variable(dash):
    by_title = {p["title"]: p for p in dash["panels"] if p["type"] != "row"}
    (lines,) = by_title["Log lines per app"]["targets"]
    assert lines["expr"] == 'sum by (app) (count_over_time({app=~".+"}[5m]))'
    (errors,) = by_title["Errors and warnings"]["targets"]
    assert errors["expr"].startswith('{app=~"$app"} |~ "(?i)(error')
    assert all(word in errors["expr"] for word in ("warn", "fatal", "panic", "exception"))


def test_colours_are_grafana_named_colours(dash):
    colours = [v for p, v in _walk(dash) if p.endswith(".color") and isinstance(v, str)]
    colours += [v for p, v in _walk(dash) if p.endswith(".fixedColor")]
    assert colours and set(colours) <= COLOURS


def test_the_provider_is_read_only_and_points_at_the_mounted_json_directory(provider, templates):
    assert provider["apiVersion"] == 1
    (entry,) = provider["providers"]
    assert (entry["name"], entry["folder"], entry["type"], entry["orgId"]) == (
        "Stackhull", "Stackhull", "file", 1)
    assert entry["allowUiUpdates"] is False and entry["disableDeletion"] is True
    manifest = Registry.load().get("grafana")
    (target,) = [m.target for m in manifest.containers.main.mounts if m.kind == "files"]
    assert target == "/etc/grafana/provisioning"
    path = entry["options"]["path"]
    assert path == f"{target}/{posixpath.dirname(DASHBOARD)}"
    # exactly the dashboards sit in that directory, and the provider file does not (Grafana would read it as a model)
    in_dir = [rel for rel in templates if f"{target}/{posixpath.dirname(rel)}" == path]
    assert sorted(in_dir) == sorted(DASHBOARDS) and PROVIDER not in in_dir


def test_the_files_render_as_they_are_because_they_carry_no_jinja(templates):
    # the files mount runs every file through Jinja (a ``.j2`` suffix only strips the name), so the JSON must hold no
    # Jinja opener: Grafana's own ``{{legend}}`` syntax would break the render
    names = (PROVIDER, *DASHBOARDS)
    for rel in names:
        assert not any(opener in templates[rel] for opener in ("{{", "{%", "{#")), rel
    rendered = render_files(templates, {"app": {"id": "grafana"}}, lambda n: pytest.fail(f"secret {n}"))
    assert {rel: rendered[rel].decode() for rel in names} == {rel: templates[rel] for rel in names}


def test_the_comment_in_the_provider_says_the_dashboards_are_read_only(templates):
    first = templates[PROVIDER].splitlines()[0]
    assert first.startswith("# Managed by Stackhull") and "read-only" in first


def test_the_daemon_row_queries_the_cs_daemon_job_with_the_real_metric_names(dash):
    panels = dash["panels"]
    start = next(i for i, p in enumerate(panels) if p["title"] == "Stackhull daemon")
    assert panels[start]["type"] == "row"
    exprs = [t["expr"] for p in panels[start + 1:] for t in p["targets"]]
    assert exprs and all('hull_app="hull-daemon"' in e for e in exprs)
    names = {"hull_db_connections", "hull_process_open_fds", "hull_jobs", "hull_jobs_oldest_queued_seconds",
             "hull_scheduler_lag_seconds"}
    assert {n for n in names if any(n + "{" in e for e in exprs)} == names


def _prometheus_expressions(dash: dict[str, Any]) -> list[str]:
    """Every expression of a panel whose target reads the Prometheus data source."""
    return [t["expr"] for panel in _panels(dash) for t in panel.get("targets", [])
            if (t.get("datasource") or {}).get("type") == "prometheus"]  # fmt: skip


def _words(expr: str) -> list[str]:
    """The identifiers of a PromQL expression: matcher strings and durations are not names."""
    return _WORD.findall(re.sub(r'"(?:[^"\\]|\\.)*"', " ", expr))


def test_every_referenced_metric_is_a_naming_metric_or_a_known_non_tag_metric(dashboards):
    for rel, model in dashboards.items():
        expressions = _prometheus_expressions(model)
        assert expressions, rel
        names = {word for expr in expressions for word in _words(expr)} - NOT_A_METRIC
        assert names <= NON_TAG_METRICS | TAG_METRICS | PUSH_TAG_METRICS, rel
    overview = {word for expr in _prometheus_expressions(dashboards[DASHBOARD]) for word in _words(expr)}
    assert TAG_METRICS <= overview


def test_the_dashboard_names_its_label_job_datasources_and_files_through_naming(dash):
    expressions = _prometheus_expressions(dash)
    assert {label for expr in expressions for label in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*_app\b", expr)} == {
        naming.METRIC_APP_LABEL}
    assert {job for expr in expressions for job in re.findall(r'"([A-Za-z0-9-]+-daemon)"', expr)} == {
        naming.SCRAPE_JOB}
    assert dash["uid"] == naming.GRAFANA_DASHBOARD_UID
    assert {v["current"]["value"] for v in dash["templating"]["list"][:2]} == {
        naming.grafana_uid("prometheus"), naming.grafana_uid("loki")}
    assert PROVIDER == posixpath.join(posixpath.dirname(naming.GRAFANA_DIR), naming.GRAFANA_PROVIDER_FILE)
    assert DASHBOARD == posixpath.join(naming.GRAFANA_DIR, f"{naming.GRAFANA_DASHBOARD_UID}.json")


# ------------------------------------------------------------------ the observe targets' dashboards


@pytest.fixture(scope="module", params=sorted(OBSERVE_DASHBOARDS))
def observe_dash(request, templates) -> dict[str, Any]:
    return json.loads(templates[f"{naming.GRAFANA_DIR}/{request.param}.json"])


def test_an_observe_dashboard_is_named_after_its_file_and_looks_like_the_overview(observe_dash):
    assert observe_dash["title"] == OBSERVE_DASHBOARDS[observe_dash["uid"]]
    assert observe_dash["schemaVersion"] >= 39 and observe_dash["refresh"] == "1m"
    assert observe_dash["time"] == {"from": "now-6h", "to": "now"} and observe_dash["tags"] == ["stackhull"]


def test_an_observe_dashboard_reads_only_the_prometheus_variable_whose_default_is_the_provisioned_uid(observe_dash):
    sources = [(p, v) for p, v in _walk(observe_dash) if p.endswith(".datasource")]
    assert sources
    assert all(v == {"type": "prometheus", "uid": "${ds_prom}"} for _p, v in sources)
    # the one provisioned uid in the model is the variable's default: no other data source is ever named
    named = {p: v for p, v in _walk(observe_dash) if isinstance(v, str) and v.startswith(f"{naming.TAG}-")
             and p.endswith(".value")}  # fmt: skip
    assert named == {"$.templating.list[0].current.value": naming.grafana_uid("prometheus")}
    uids = {v["uid"] for _p, v in sources} | {v for p, v in _walk(observe_dash) if p.endswith(".uid")
                                               and p != "$.uid"}  # fmt: skip
    assert uids == {"${ds_prom}"}


def test_an_observe_dashboard_filters_every_query_by_target_and_host(observe_dash):
    ds, site, agent, target, host = observe_dash["templating"]["list"]
    assert (ds["name"], ds["type"], ds["query"]) == ("ds_prom", "datasource", "prometheus")
    assert (site["name"], agent["name"]) == ("site", "agent")
    kind = "pve" if observe_dash["uid"] == "hull-proxmox" else "node"
    assert (target["name"], host["name"]) == (obs.TARGET_LABEL, "host")
    assert target["definition"] == (f'label_values(up{{{obs.TARGET_KIND_LABEL}="{kind}", site=~"$site", '
                                    f'agent=~"$agent"}}, {obs.TARGET_LABEL})')
    assert host["definition"].startswith(f'label_values(up{{{obs.TARGET_KIND_LABEL}="{kind}", ')
    for var in (target, host):
        assert var["multi"] and var["includeAll"] and var["allValue"] == ".+"
    for var in (site, agent):  # "All" keeps a series without the label (a 1.10 scrape, a hub's own series)
        assert var["multi"] and var["includeAll"] and var["allValue"] == ".*"
    expressions = _prometheus_expressions(observe_dash)
    assert expressions
    for expr in expressions:
        assert f'{obs.TARGET_LABEL}=~"$hull_target"' in expr and 'host=~"$host"' in expr, expr
        assert 'site=~"$site", agent=~"$agent"' in expr, expr


def test_an_observe_dashboards_panels_have_titles_unique_ids_and_named_colours(observe_dash):
    panels = _panels(observe_dash)
    assert all(p["title"].strip() for p in panels)
    ids = [p["id"] for p in panels]
    assert len(ids) == len(set(ids))
    colours = [v for p, v in _walk(observe_dash) if p.endswith(".color") and isinstance(v, str)]
    assert colours and set(colours) <= COLOURS
    for panel in panels:
        if panel["type"] != "row":
            assert panel["targets"] and all(re.fullmatch(r"[A-Z]", t["refId"]) for t in panel["targets"])


def test_the_proxmox_dashboard_reads_nodes_storage_and_guests_with_their_onboot_flag(templates):
    model = json.loads(templates[f"{naming.GRAFANA_DIR}/hull-proxmox.json"])
    by_title = {p["title"]: p for p in _panels(model) if p["type"] != "row"}
    assert sorted(by_title) == ["Guests", "Node CPU", "Node memory", "Node up", "Storage use"]
    assert all('id=~"storage/.+"' in t["expr"] for t in by_title["Storage use"]["targets"])
    guests = " ".join(t["expr"] for t in by_title["Guests"]["targets"])
    assert all(name in guests for name in ("pve_guest_info", "pve_up", "pve_onboot_status"))


def test_the_hosts_dashboard_reads_cpu_memory_load_filesystems_network_and_failed_units(templates):
    model = json.loads(templates[f"{naming.GRAFANA_DIR}/hull-hosts.json"])
    exprs = " ".join(_prometheus_expressions(model))
    for name in ("node_cpu_seconds_total", "node_memory_MemAvailable_bytes", "node_load5", "node_filesystem_avail_bytes",
                 "node_network_receive_bytes_total", 'node_systemd_unit_state{state="failed"'):
        assert name in exprs, name


@pytest.fixture(scope="module", params=sorted(PUSH_DASHBOARDS))
def push_dash(request, templates) -> dict[str, Any]:
    return json.loads(templates[f"{naming.GRAFANA_DIR}/{request.param}.json"])


def test_the_six_dashboards_beside_the_overview_are_shipped():
    assert len(OBSERVE_DASHBOARDS) + len(PUSH_DASHBOARDS) == 6


def test_a_push_dashboard_parses_and_reads_only_the_provisioned_prometheus_uid(push_dash):
    assert push_dash["title"] == PUSH_DASHBOARDS[push_dash["uid"]]
    assert push_dash["schemaVersion"] >= 39 and push_dash["tags"] == ["stackhull"]
    sources = [v for p, v in _walk(push_dash) if p.endswith(".datasource")]
    assert sources and all(v == {"type": "prometheus", "uid": "${ds_prom}"} for v in sources)
    ds = push_dash["templating"]["list"][0]
    assert (ds["name"], ds["type"], ds["current"]["value"]) == ("ds_prom", "datasource", naming.grafana_uid("prometheus"))
    # the provisioned datasource's uid is the one a provisioned link writes
    assert ds["current"]["value"] == obs.RULE_DATASOURCE


def test_a_push_dashboard_filters_every_query_by_site_and_agent(push_dash):
    names = [v["name"] for v in push_dash["templating"]["list"]]
    assert names[:3] == ["ds_prom", "site", "agent"]
    for v in push_dash["templating"]["list"][1:]:
        assert v["multi"] and v["includeAll"] and v["allValue"] == (".*" if v["name"] in ("site", "agent") else ".+")
    expressions = _prometheus_expressions(push_dash)
    assert expressions
    for expr in expressions:
        assert ('site=~"$site", agent=~"$agent"' in expr
                or 'observe_site=~"$site", observe_agent=~"$agent"' in expr), expr


def test_a_push_dashboards_panels_have_titles_unique_ids_and_fit_the_grid(push_dash):
    panels = _panels(push_dash)
    ids = [p["id"] for p in panels]
    assert panels and len(ids) == len(set(ids)) and all(p["title"].strip() for p in panels)
    for panel in panels:
        pos = panel["gridPos"]
        assert 0 <= pos["x"] and pos["x"] + pos["w"] <= 24, panel["title"]
        if panel["type"] != "row":
            assert panel["targets"] and all(re.fullmatch(r"[A-Z]", t["refId"]) for t in panel["targets"])
    colours = [v for p, v in _walk(push_dash) if p.endswith(".color") and isinstance(v, str)]
    assert set(colours) <= COLOURS


def test_the_containers_dashboard_reads_the_app_series_by_app_agent_and_site(templates):
    model = json.loads(templates[f"{naming.GRAFANA_DIR}/hull-containers.json"])
    exprs = _prometheus_expressions(model)
    assert all('app=~"$app"' in e for e in exprs)
    assert {w for e in exprs for w in _words(e)} >= {naming.metric("app_up"), naming.metric("app_cpu_percent")}
