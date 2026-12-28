"""The ``settings`` routes and the storage routes."""

from __future__ import annotations

import ipaddress
import sys
from pathlib import PurePosixPath

import pytest
from _api_helpers import make_api
from _auth_helpers import PASSWORD, Browser, freeze, setup_admin

from stackhull.api.routers import settings as settings_router
from stackhull.apps import registry
from stackhull.core import activity
from stackhull.core.settings import GROUPS
from stackhull.docker.controller import DockerUnavailable
from stackhull.lifecycle import records
from stackhull.storage import layout_job, ownership
from stackhull.storage.layout import LayoutReport

linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs Linux dir_fd")


@pytest.fixture
def api(cli):
    return make_api(cli, apps={"base": {}})


def test_get_all_groups_has_values_and_read_only(api):
    body = api.client().get("/api/settings").json()
    assert set(body) == set(GROUPS)
    for group in body.values():
        assert set(group) == {"values", "read_only", "read_only_reasons", "own_route"}
    assert body["media"]["values"]["puid"] == 911 and body["media"]["read_only"] == []
    assert body["network"]["values"]["trusted_proxy_cidrs"] == ["172.30.0.0/24",
                                                                "2001:db8:30::/64"]  # fmt: skip
    assert "trusted_proxy_cidrs" in body["network"]["read_only"]


def test_every_read_only_field_carries_a_reason_on_get_and_put(api):
    c = api.client()
    net = c.get("/api/settings/network").json()
    assert set(net["read_only_reasons"]) == set(net["read_only"])
    assert "Worked out" in net["read_only_reasons"]["trusted_proxy_cidrs"]
    assert "Docker network already exists" in net["read_only_reasons"]["v4_subnet"]
    put = c.put("/api/settings/network", json={"probe_target": "example.com:443"}).json()
    assert put["read_only_reasons"] == net["read_only_reasons"]
    records.upsert_app(api.rt.db, "base", options={}, exposure="lan", auth_mode="none")
    records.mark_installed(api.rt.db, "base", 1)
    paths = c.get("/api/settings/paths").json()
    assert set(paths["read_only_reasons"]) == set(GROUPS["paths"].model_fields) - {
        "virtual_root", "virtual_library", *settings_router.READY}
    assert all("Apps are installed" in v for v in paths["read_only_reasons"].values())
    assert c.get("/api/settings/media").json()["read_only_reasons"] == {}


def test_get_one_group_matches_the_aggregate(api):
    c = api.client()
    everything = c.get("/api/settings").json()
    for group in GROUPS:
        assert c.get(f"/api/settings/{group}").json() == everything[group]


def test_put_changes_keys_and_writes_one_activity_row(api):
    r = api.client().put("/api/settings/media", json={"puid": 1000, "umask": "022"})
    assert r.status_code == 200 and r.json()["values"]["puid"] == 1000
    assert api.rt.settings.media.umask == "022"
    rows = [a for a in activity.list_recent(api.rt.db, 20) if a.action == "settings.update"]
    media = [a for a in rows if a.target == "media"]
    assert len(media) == 1 and media[0].detail == {"changed": ["puid", "umask"]}
    assert media[0].actor == "operator"


def test_put_null_clears_an_optional_field(api):
    c = api.client()
    c.put("/api/settings/certs", json={"email": "a@example.com"})
    assert c.get("/api/settings/certs").json()["values"]["email"] == "a@example.com"
    c.put("/api/settings/certs", json={"email": None})
    assert c.get("/api/settings/certs").json()["values"]["email"] is None


def test_unknown_and_derived_fields_are_422(api):
    c = api.client()
    for body in ({"nope": 1}, {"trusted_proxy_cidrs": ["10.0.0.0/8"]}):
        r = c.put("/api/settings/network", json=body)
        assert (r.status_code, r.json()["code"]) == (422, "validation_error"), body


def test_invalid_values_are_422_without_echoing_the_input(api):
    c = api.client()
    r = c.put("/api/settings/media", json={"puid": -5})
    assert r.status_code == 422 and "-5" not in r.text
    # a whole-group rule (checked after the merge) answers the same way, with no `input`
    r = c.put("/api/settings/edge", json={"http_port": 8443, "https_port": 8443})
    assert (r.status_code, r.json()["code"]) == (422, "validation_error")
    assert "input" not in r.text and "8443" not in r.text.replace("must differ", "")


def test_the_traefik_dashboard_is_refused_without_a_domain(api):
    """The setting needs a domain; it is a 422 that names the field, and nothing is stored."""
    api.rt.store.update("edge", {"domain": None, "domain_skipped": True}, actor="operator")
    c = api.client()
    r = c.put("/api/settings/edge", json={"traefik_dashboard": True})
    assert (r.status_code, r.json()["code"]) == (422, "validation_error")
    assert "needs a domain" in r.text
    assert c.get("/api/settings/edge").json()["values"]["traefik_dashboard"] is False
    api.rt.store.update("edge", {"domain": "example.com"}, actor="operator")
    r = c.put("/api/settings/edge", json={"traefik_dashboard": True})
    assert r.status_code == 200 and r.json()["values"]["traefik_dashboard"] is True
    r = c.put("/api/settings/edge", json={"panel_host": "traefik"})
    assert r.status_code == 422 and "Traefik dashboard" in r.text


def test_mount_declarations_are_validated_through_the_paths_route(api):
    c = api.client()
    for body in (
        {"mounts": {"data_root": {"policy": "managed", "identity": {"fstype": "ext4"}}}},
        {"mounts": {"data_root": {"policy": "required_external"}}},
        {"mounts": {"media_root": {"policy": "managed"}}},
    ):
        r = c.put("/api/settings/paths", json=body)
        assert (r.status_code, r.json()["code"]) == (422, "validation_error"), body
        assert "nfs4" not in r.text
    ok = c.put("/api/settings/paths", json={"mounts": {"data_root": {
        "policy": "required_external",
        "identity": {"fstype": "nfs4", "source": "nas.example.com:/export"}}}})
    assert ok.status_code == 200
    got = c.get("/api/settings/paths").json()["values"]["mounts"]
    assert got["data_root"]["policy"] == "required_external"
    assert got["data_root"]["identity"] == {"fstype": "nfs4", "source": "nas.example.com:/export",
                                            "root": None, "major_minor": None}  # fmt: skip
    assert c.put("/api/settings/paths", json={"mounts": {}}).status_code == 200  # clearing is fine
    assert c.get("/api/settings/paths").json()["values"]["mounts"] == {}


def test_paths_are_read_only_once_an_app_is_installed(api):
    c = api.client()
    other = {"config_root": "/srv/other/config"}
    assert c.put("/api/settings/paths", json=other).status_code == 200
    records.upsert_app(api.rt.db, "base", options={}, exposure="lan", auth_mode="none")
    records.mark_installed(api.rt.db, "base", 1)
    assert set(c.get("/api/settings/paths").json()["read_only"]) == set(GROUPS["paths"].model_fields) - {
        "virtual_root", "virtual_library", *settings_router.READY}
    r = c.put("/api/settings/paths", json={"config_root": "/srv/third/config"})
    assert r.status_code == 409 and r.json()["code"] == "read_only"
    assert r.json()["detail"] == {"fields": ["config_root"]}
    assert api.rt.settings.paths.config_root == "/srv/other/config"
    # sending the unchanged value is not a change
    assert c.put("/api/settings/paths", json=other).status_code == 200


def test_network_subnets_are_read_only_once_the_network_exists(api):
    c = api.client()
    assert set(c.get("/api/settings/network").json()["read_only"]) >= {
        "name", "v4_subnet", "v4_gateway", "v6_mode", "v6_subnet", "v6_gateway", "trusted_proxy_cidrs",
    }
    r = c.put("/api/settings/network", json={"v4_subnet": "10.99.0.0/24", "v4_gateway": "10.99.0.1"})
    assert r.status_code == 409 and r.json()["detail"] == {"fields": ["v4_gateway", "v4_subnet"]}
    assert c.put("/api/settings/network", json={"probe_target": "example.com:443"}).status_code == 200


def test_the_gateways_are_read_only_once_the_network_exists(api):
    """The manager listens on the stored gateway, so a value the live bridge does not have would cut the edge off."""
    c = api.client()
    now = c.get("/api/settings/network").json()["values"]
    other = str(ipaddress.ip_network(now["v4_subnet"])[77])
    r = c.put("/api/settings/network", json={"v4_gateway": other})
    assert r.status_code == 409 and (r.json()["code"], r.json()["detail"]) == ("read_only", {"fields": ["v4_gateway"]})
    r = c.put("/api/settings/network", json={"v6_gateway": "fd00:1234::1"})
    assert r.status_code == 409 and r.json()["detail"] == {"fields": ["v6_gateway"]}
    # sending the unchanged values is not a change
    same = {k: now[k] for k in ("v4_gateway", "v6_gateway")}
    assert c.put("/api/settings/network", json=same).status_code == 200


def live_network(api, *, v4="172.30.0.1", v6="2001:db8:30::1"):
    """Give the fake network the pools a real one has; ``None`` leaves the gateway out, as Docker does for a default."""
    pools = [("172.30.0.0/24", v4), ("2001:db8:30::/64", v6)]
    api.rt.docker.networks[api.rt.settings.network.name]["IPAM"]["Config"] = [
        {"Subnet": s, **({"Gateway": g} if g else {})} for s, g in pools]


WRONG = {"v4_gateway": "172.30.0.77", "v6_gateway": "2001:db8:30::77"}  # inside the subnets, not on the bridge


@pytest.mark.parametrize(("field", "right"), [("v4_gateway", "172.30.0.1"), ("v6_gateway", "2001:db8:30::1"),
                                              ("v4_gateway", None), ("v6_gateway", None)])  # fmt: skip
def test_a_wrong_stored_gateway_can_be_put_right_and_nothing_else(api, field, right):
    live_network(api)
    api.rt.store.update("network", WRONG, actor="operator")  # stored before the field was locked
    c = api.client()
    third = WRONG[field].replace("77", "78")
    r = c.put("/api/settings/network", json={field: third})
    assert r.status_code == 409 and r.json()["detail"] == {"fields": [field]}
    r = c.put("/api/settings/network", json={field: right})
    assert r.status_code == 200 and r.json()["values"][field] == right
    r = c.put("/api/settings/network", json={field: WRONG[field]})  # and not back again
    assert r.status_code == 409


def test_a_null_gateway_is_refused_when_the_live_one_is_not_the_default(api):
    live_network(api, v4="172.30.0.77")
    c = api.client()  # the settings say .1
    assert c.put("/api/settings/network", json={"v4_gateway": None}).status_code == 409
    assert c.put("/api/settings/network", json={"v4_gateway": "172.30.0.77"}).status_code == 200


def test_a_right_gateway_does_not_unlock_the_other_fields(api):
    live_network(api)
    api.rt.store.update("network", WRONG, actor="operator")
    r = api.client().put("/api/settings/network", json={"v4_gateway": "172.30.0.1", "v4_subnet": "172.30.0.0/25",
                                                        "v6_gateway": "2001:db8:30::5"})  # fmt: skip
    assert r.status_code == 409 and r.json()["detail"] == {"fields": ["v4_subnet", "v6_gateway"]}
    assert str(api.rt.settings.network.v4_gateway) == WRONG["v4_gateway"]


def test_a_gateway_stays_locked_while_docker_cannot_say(api, monkeypatch):
    api.rt.store.update("network", WRONG, actor="operator")

    def down(name):
        raise DockerUnavailable("The Docker daemon is not reachable.")

    monkeypatch.setattr(api.rt.docker, "network_inspect", down)
    assert api.client().put("/api/settings/network", json={"v4_gateway": "172.30.0.1"}).status_code == 409


@pytest.mark.parametrize("bad", ["example.com", "example.com:0", "example.com:65536", "example.com:", ":443", "",
                                 "https://example.com:443", "exa mple.com:443", "[2001:db8::1]:443",
                                 "example.com:443\n", "a" * 254 + ":443",
                                 # an IPv4 address, in any spelling, has no AAAA record: the IPv6 check could never pass
                                 "192.0.2.10:8443", "192.0.2.10.:443", "127.1:443", "0x7f000001:443"])  # fmt: skip
def test_a_probe_target_that_no_probe_could_use_is_422(api, bad):
    c = api.client()
    r = c.put("/api/settings/network", json={"probe_target": bad})
    assert r.status_code == 422 and r.json()["detail"]["errors"][0]["loc"] == ["probe_target"]
    if bad:
        assert bad not in r.json()["message"]  # never echo the input
    assert api.rt.settings.network.probe_target is None


def test_a_probe_target_can_be_set_kept_and_cleared(api):
    c = api.client()
    for good in ("example.com:443", "4.example.com:8443", "example.com:65535"):
        assert c.put("/api/settings/network", json={"probe_target": good}).status_code == 200
        assert api.rt.settings.network.probe_target == good
    assert c.put("/api/settings/network", json={"probe_target": None}).status_code == 200
    assert api.rt.settings.network.probe_target is None
    # a value an older version stored without the check still loads, and sending it back unchanged is no change
    for old in ("example.com", "192.0.2.10:8443"):
        api.rt.store.update("network", {"probe_target": old}, actor="operator")
        assert c.get("/api/settings/network").json()["values"]["probe_target"] == old
        assert c.put("/api/settings/network", json={"probe_target": old}).status_code == 200


def test_settings_stay_readable_without_docker_and_the_subnets_stay_fixed(api, monkeypatch):
    def down(name):
        raise DockerUnavailable("The Docker daemon is not reachable.")

    monkeypatch.setattr(api.rt.docker, "network_inspect", down)
    c = api.client()
    assert c.get("/api/settings").status_code == 200
    assert set(c.get("/api/settings/network").json()["read_only"]) >= set(
        settings_router.NETWORK_FIXED
    )
    r = c.put("/api/settings/network", json={"v4_subnet": "10.99.0.0/24"})
    assert r.status_code == 409 and r.json()["code"] == "read_only"


def test_network_is_editable_before_the_network_exists(cli):
    c = make_api(cli, network=False).client()
    assert c.get("/api/settings/network").json()["read_only"] == ["trusted_proxy_cidrs"]
    body = {"v4_subnet": "10.99.0.0/24", "v4_gateway": "10.99.0.1", "v6_mode": "off"}
    assert c.put("/api/settings/network", json=body).status_code == 200


def test_the_settings_hook_fires_once_after_commit_and_a_raising_listener_is_harmless(api):
    calls = []

    def boom(group, changed, actor):
        raise RuntimeError("listener broke")

    api.rt.store.add_listener(boom)
    api.rt.store.add_listener(lambda g, changed, actor: calls.append((g, changed, actor)))
    assert api.client().put("/api/settings/media", json={"pgid": 1001}).status_code == 200
    assert calls == [("media", ["pgid"], "operator")]
    assert api.rt.settings.media.pgid == 1001
    api.client().put("/api/settings/media", json={"pgid": 1001})  # no change: no call
    assert len(calls) == 1


# -- storage ----------------------------------------------------------------------------------


def test_storage_check_returns_the_storage_checks(api):
    body = api.client().post("/api/settings/storage/check").json()
    assert {c["id"] for c in body["checks"]} == set(settings_router.STORAGE_CHECKS) - {
        "storage.virtual_mount", "storage.virtual_library", "storage.copy_tag", "storage.copy_prepare"}  # silent without a streaming app
    assert set(body) == {"version", "checks", "summary"}


def test_storage_layout_queues_a_job_that_logs_the_report(api, monkeypatch):
    r = api.client().post("/api/settings/storage/layout")
    assert r.status_code == 202 and r.headers["location"] == f"/api/jobs/{r.json()['job_id']}"
    j = api.rt.runner.get(r.json()["job_id"])
    assert (j.kind, j.status, j.actor) == ("storage.layout", "queued", "operator")
    report = LayoutReport(created=["/data/media"], existing=["/data"],
                          mode_fixed=[{"path": "/data/cross-seeds", "mode": 0o755}],
                          mismatched=[{"path": "/data/torrents", "uid": 0, "gid": 0, "mode": 0o755}])
    monkeypatch.setattr(layout_job, "create_layout", lambda settings: report)
    api.rt.runner.run_inline("storage.layout", {}, actor="operator")
    lines, _ = api.rt.runner.read_log(2)
    text = "\n".join(lines)
    assert "created /data/media" in text and "/data/torrents" in text
    assert "set mode 0775 (was 0755): /data/cross-seeds" in text
    assert "1 created, 1 existing, 1 mode fixed, 1 mismatched" in text


def test_ownership_preview_is_bounded_and_shaped(api, monkeypatch):
    seen = {}

    def fake_scan(roots, uid, gid, **kw):
        seen.update(roots=roots, uid=uid, gid=gid, **kw)
        return ownership.ScanReport(
            roots=[ownership.RootScan("/data", entries=10_000, wrong=3, wrong_bytes=9,
                                      samples=["/data/a"])],
            skipped_mounts=1, truncated=True,
        )  # fmt: skip

    monkeypatch.setattr(ownership, "scan", fake_scan)
    body = api.client().post("/api/settings/storage/ownership/preview").json()
    assert body == {"roots": [{"root": "/data", "entries": 10_000, "wrong": 3, "wrong_bytes": 9,
                               "samples": ["/data/a"]}], "entries": 10_000, "wrong": 3,
                    "skipped_mounts": 1, "truncated": True}  # fmt: skip
    assert (seen["budget"].entries, seen["budget"].seconds) == (10_000, 5.0)
    assert (seen["uid"], seen["gid"], seen["cross_mounts"]) == (911, 911, False)


def test_ownership_preview_excludes_image_owned_sidecar_config_sources(api, monkeypatch):
    seen = {}

    def fake_scan(roots, uid, gid, **kw):
        seen.update(kw)
        return ownership.ScanReport(roots=[ownership.RootScan("/data")])

    monkeypatch.setattr(ownership, "app_excludes", lambda: {"Immich": ["postgres"]})
    monkeypatch.setattr(ownership, "scan", fake_scan)
    api.client().post("/api/settings/storage/ownership/preview")
    assert seen["exclude"] == ownership.excluded_paths(api.rt.settings, {"Immich": ["postgres"]})
    assert len(seen["exclude"]) == 1


@linux
def test_ownership_preview_scans_the_real_tree(api, tmp_path):
    data = tmp_path / "data"
    (data / "sub").mkdir(parents=True)
    for name in ("a", "sub/b"):
        (data / name).write_text("x", encoding="utf-8")
    api.rt.store.update("paths", {"data_root": str(data), "config_root": str(tmp_path / "cfg")},
                        actor="operator")  # fmt: skip
    api.rt.store.update("media", {"puid": 4242, "pgid": 4242}, actor="operator")
    body = api.client().post("/api/settings/storage/ownership/preview").json()
    assert body["truncated"] is False and body["entries"] >= 3 and body["wrong"] >= 3
    assert len(body["roots"][0]["samples"]) <= 20


def test_a_second_ownership_job_is_409_job_conflict(api):
    c = api.client()
    first = c.post("/api/settings/storage/ownership", json={"cross_mounts": True})
    assert first.status_code == 202
    assert first.headers["location"] == f"/api/jobs/{first.json()['job_id']}"
    j = api.rt.runner.get(first.json()["job_id"])
    assert (j.kind, j.actor) == ("storage.ownership", "operator")
    again = c.post("/api/settings/storage/ownership")
    assert (again.status_code, again.json()["code"]) == (409, "job_conflict")


@pytest.mark.usefixtures("cheap_hash")
@pytest.mark.parametrize("route", ["/api/settings/storage/layout", "/api/settings/storage/ownership",
                                   "/api/settings/storage/virtual-library"])  # fmt: skip
def test_the_storage_jobs_need_a_fresh_reauth(api, monkeypatch, route):
    assert api.client().put("/api/settings/paths", json={"virtual_root": "/mnt/virtual", "virtual_library": True}).status_code == 200
    clock = freeze(monkeypatch)
    setup_admin(api)
    b = Browser(api)
    assert b.login().status_code == 200
    clock.advance(seconds=400)
    stale = b.post(route)
    assert (stale.status_code, stale.json()["code"]) == (403, "reauth_required")
    assert api.rt.runner.list(status="queued") == []
    assert b.post("/api/auth/reauth", {"password": PASSWORD}).status_code == 200
    assert b.post(route).status_code == 202


def test_certs_consumers_must_be_known_apps(api):
    r = api.client().put("/api/settings/certs", json={"consumers": ["nope"]})
    assert r.status_code == 422 and "unknown app" in r.json()["message"]
    assert api.rt.settings.certs.consumers == []


def test_certs_consumers_need_an_active_certificate(api):
    r = api.client().put("/api/settings/certs", json={"consumers": ["base"]})
    assert r.status_code == 422


def test_a_consumers_change_queues_the_membership_redeploys(api, monkeypatch):
    seen = []
    monkeypatch.setattr(settings_router.swap, "validate_consumers", lambda rt, ids, **k: None)
    monkeypatch.setattr(settings_router.swap, "queue_membership", lambda rt, before, after: seen.append((before, after)))
    r = api.client().put("/api/settings/certs", json={"consumers": ["base"]})
    assert r.status_code == 200 and seen == [([], ["base"])]
    api.client().put("/api/settings/certs", json={"email": "ops@example.com"})
    assert len(seen) == 1  # other keys queue nothing


def test_encrypt_and_registry_entries_have_their_own_routes(api):
    c = api.client()
    # encrypt now defaults on, and the generic PUT only refuses a *change*; pin it off so both
    # sides of that check are exercised as this test intends.
    api.rt.store.update("backups", {"encrypt": False}, actor="operator")
    body = c.get("/api/settings").json()
    assert "Change it with the encryption switch" in body["backups"]["own_route"]["encrypt"]
    assert "Settings" in body["registries"]["own_route"]["entries"]
    assert "encrypt" not in body["backups"]["read_only"] and "entries" not in body["registries"]["read_only"]
    r = c.put("/api/settings/backups", json={"encrypt": True})
    assert (r.status_code, r.json()["code"], r.json()["detail"]) == (409, "read_only", {"fields": ["encrypt"]})
    assert c.put("/api/settings/backups", json={"encrypt": False, "include_manager_db": False}).status_code == 200
    entry = {"host": "reg.example.com", "username": "bob", "secret": "registry.reg.example.com"}
    r = c.put("/api/settings/registries", json={"entries": [entry]})
    assert (r.status_code, r.json()["detail"]) == (409, {"fields": ["entries"]})
    assert api.rt.settings.registries.entries == []
    assert c.put("/api/settings/registries", json={"entries": []}).status_code == 200


def test_stalwart_group_is_gone_and_a_stale_stored_row_is_harmless(api):
    c = api.client()
    assert c.get("/api/settings/stalwart").status_code == 404
    assert c.put("/api/settings/stalwart", json={"upgrade_enabled": True}).status_code in (404, 405)
    assert c.get("/api/settings/backups").status_code == 200


def _raw_app(monkeypatch):
    from _render_helpers import FIXTURES

    from stackhull.apps.registry import Registry
    from stackhull.render.traefik import AppEdge

    m = Registry.load(FIXTURES / "traefik").get("appraw")
    monkeypatch.setattr(settings_router, "edge_apps", lambda rt: [AppEdge(m, "domain", "app")])


def test_edge_put_refuses_a_raw_port_that_another_entrypoint_uses(api, monkeypatch):
    _raw_app(monkeypatch)
    c = api.client()
    assert c.put("/api/settings/edge", json={"domain": "example.com", "raw_tcp": True}).status_code == 200
    r = c.put("/api/settings/edge", json={"tcp_entrypoints": {"testport": 32400}})
    assert r.status_code == 422 and r.json()["code"] == "validation_error"
    err = r.json()["detail"]["errors"][0]
    assert err["loc"] == ["tcp_entrypoints"] and "32400 is the testport entrypoint" in err["msg"]
    assert "testport" not in api.rt.store.get("edge").tcp_entrypoints  # nothing was saved
    assert c.put("/api/settings/edge", json={"tcp_entrypoints": {"testport": 32401}}).status_code == 200


def test_edge_put_refuses_turning_raw_tcp_on_over_a_taken_port(api, monkeypatch):
    _raw_app(monkeypatch)
    c = api.client()
    assert c.put("/api/settings/edge", json={"domain": "example.com",
                                             "tcp_entrypoints": {"testport": 32400}}).status_code == 200
    r = c.put("/api/settings/edge", json={"raw_tcp": True})
    assert r.status_code == 422 and r.json()["detail"]["errors"][0]["loc"] == ["raw_tcp"]
    assert api.rt.store.get("edge").raw_tcp is False


def test_edge_put_422_message_carries_the_conflict_and_the_https_port_is_checked(api, monkeypatch):
    _raw_app(monkeypatch)
    c = api.client()
    assert c.put("/api/settings/edge", json={"domain": "example.com", "raw_tcp": True}).status_code == 200
    r = c.put("/api/settings/edge", json={"https_port": 32400})
    assert r.status_code == 422 and "32400 is edge.https_port" in r.json()["message"]
    assert r.json()["detail"]["errors"][0]["loc"] == ["https_port"]
    assert api.rt.store.get("edge").https_port != 32400


def test_edge_put_choosing_a_domain_ends_domain_skipped_in_the_check_too(api, monkeypatch):
    _raw_app(monkeypatch)
    c = api.client()
    assert c.put("/api/settings/edge", json={"domain": None, "domain_skipped": True}).status_code == 200
    r = c.put("/api/settings/edge", json={"domain": "example.com", "raw_tcp": True,
                                          "tcp_entrypoints": {"testport": 32400}})
    assert r.status_code == 422 and r.json()["detail"]["errors"][0]["loc"] == ["tcp_entrypoints"]
    assert api.rt.store.get("edge").raw_tcp is False


def test_edge_put_choosing_a_domain_checks_the_ports_already_stored(api, monkeypatch):
    _raw_app(monkeypatch)
    c = api.client()
    assert c.put("/api/settings/edge", json={"domain": None, "domain_skipped": True, "raw_tcp": True,
                                             "tcp_entrypoints": {"testport": 32400}}).status_code == 200
    r = c.put("/api/settings/edge", json={"domain": "example.com"})
    assert r.status_code == 422 and r.json()["detail"]["errors"][0]["loc"] == ["domain"]
    assert api.rt.store.get("edge").domain != "example.com"


def test_edge_put_without_a_domain_accepts_what_the_render_would_skip(api, monkeypatch):
    _raw_app(monkeypatch)
    c = api.client()
    assert c.put("/api/settings/edge", json={"domain": None, "domain_skipped": True}).status_code == 200
    r = c.put("/api/settings/edge", json={"raw_tcp": True, "tcp_entrypoints": {"testport": 32400}})
    assert r.status_code == 200, r.text


def test_edge_put_checks_the_installed_apps_without_a_stub(api):
    from _render_helpers import FIXTURES

    from stackhull.apps.registry import Registry

    api.rt.registry = Registry.load(FIXTURES / "traefik")
    records.upsert_app(api.rt.db, "appraw", options={}, exposure="domain", auth_mode="app")
    records.mark_installed(api.rt.db, "appraw", 1)
    c = api.client()
    assert c.put("/api/settings/edge", json={"domain": "example.com", "raw_tcp": True}).status_code == 200
    r = c.put("/api/settings/edge", json={"tcp_entrypoints": {"testport": 32400}})
    assert r.status_code == 422 and "32400 is the testport entrypoint" in r.json()["message"]


def test_edge_put_validates_panel_hosts_and_panel_proxies(api):
    c = api.client()
    many_hosts = [f"h{i}.example.net" for i in range(17)]
    many_proxies = [f"10.20.30.{i}" for i in range(17)]
    for body in (
        {"panel_hosts": ["not_a_host"]},
        {"panel_hosts": ["singlelabel"]},
        {"panel_hosts": ["panel.example.net", "panel.example.net"]},
        {"panel_hosts": many_hosts},
        {"panel_proxies": ["127.0.0.1"]},
        {"panel_proxies": ["0.0.0.1"]},
        {"panel_proxies": ["0.0.0.0"]},
        {"panel_proxies": ["224.0.0.1"]},
        {"panel_proxies": ["240.0.0.1"]},
        {"panel_proxies": ["255.255.255.255"]},
        {"panel_proxies": ["fd00::40"]},  # the bridge listener is IPv4-only
        {"panel_proxies": ["10.20.30.40", "10.20.30.40"]},
        {"panel_proxies": many_proxies},
    ):
        r = c.put("/api/settings/edge", json=body)
        assert (r.status_code, r.json()["code"]) == (422, "validation_error"), body
    assert c.get("/api/settings/edge").json()["values"]["panel_hosts"] == []
    assert c.get("/api/settings/edge").json()["values"]["panel_proxies"] == []
    ok = c.put("/api/settings/edge", json={"panel_hosts": ["Panel.Example.NET"], "panel_proxies": ["10.20.30.40", "10.20.30.41"]})
    assert ok.status_code == 200, ok.text
    values = ok.json()["values"]
    assert values["panel_hosts"] == ["panel.example.net"] and values["panel_proxies"] == ["10.20.30.40", "10.20.30.41"]
    stored = c.get("/api/settings/edge").json()["values"]
    assert stored["panel_hosts"] == ["panel.example.net"] and stored["panel_proxies"] == ["10.20.30.40", "10.20.30.41"]


def test_edge_put_panel_hosts_refuses_the_edge_panel_host_itself(api):
    c = api.client()
    assert c.put("/api/settings/edge", json={"domain": "example.com"}).status_code == 200
    r = c.put("/api/settings/edge", json={"panel_hosts": ["stackhull.example.com"]})
    assert r.status_code == 422 and "already names the panel host" in r.text
    assert c.get("/api/settings/edge").json()["values"]["panel_hosts"] == []


def test_observe_agents_have_their_own_route_and_are_not_read_only(api):
    c = api.client()
    agent = {"id": "pve-a", "name": "Proxmox A", "kind": "node", "site": "home"}
    api.rt.store.update("observe", {"agents": [agent]}, actor="operator")
    got = c.get("/api/settings/observe").json()
    assert "agents" not in got["read_only"] and "agents" not in got["read_only_reasons"]
    assert "Observe" in got["own_route"]["agents"]
    assert c.get("/api/settings").json()["observe"]["own_route"] == got["own_route"]
    r = c.put("/api/settings/observe", json={"agents": []})
    assert (r.status_code, r.json()["code"], r.json()["detail"]) == (409, "read_only", {"fields": ["agents"]})
    assert "Observe" in r.json()["message"]
    assert [a.id for a in api.rt.settings.observe.agents] == ["pve-a"]
    unchanged = got["values"]["agents"]
    r = c.put("/api/settings/observe", json={"agents": unchanged, "retention_logs_days": 9})
    assert r.status_code == 200, r.text
    assert r.json()["own_route"] == got["own_route"] and "agents" not in r.json()["read_only"]


@pytest.mark.usefixtures("cheap_hash")
def test_the_virtual_folder_can_be_set_beside_installed_apps_after_a_reauth(api, monkeypatch):
    clock = freeze(monkeypatch)
    setup_admin(api)
    records.upsert_app(api.rt.db, "base", options={}, exposure="lan", auth_mode="none")
    records.mark_installed(api.rt.db, "base", 1)
    b = Browser(api)
    assert b.login().status_code == 200
    clock.advance(seconds=400)
    r = b.request("PUT", "/api/settings/paths", json={"virtual_root": "/mnt/virtual"})
    assert (r.status_code, r.json()["code"]) == (403, "reauth_required")
    assert b.post("/api/auth/reauth", {"password": PASSWORD}).status_code == 200
    r = b.request("PUT", "/api/settings/paths", json={"virtual_root": "/mnt/virtual"})
    assert r.status_code == 200, r.text
    # the app that streams into it, over its own mount or a share, keeps it in place
    for allowlist in ("VIRTUAL_PROVIDER_ALLOWED", "NETWORK_SHARE_ALLOWED"):
        with monkeypatch.context() as m:
            m.setattr(registry, allowlist, frozenset({("base", "main")}))
            r = b.request("PUT", "/api/settings/paths", json={"virtual_root": None})
        assert (r.status_code, r.json()["code"], r.json()["detail"]) == (409, "read_only", {"fields": ["virtual_root"]})
    assert api.rt.store.get("paths").virtual_root == "/mnt/virtual"


def test_a_virtual_folder_that_a_deploy_would_refuse_is_refused_when_it_is_saved(api, monkeypatch):
    c = api.client()

    def refused(path):
        r = c.put("/api/settings/paths", json={"virtual_root": path})
        assert r.status_code == 422 and api.rt.settings.paths.virtual_root is None, r.text
        return r.text

    records.upsert_app(api.rt.db, "base", options={"mount_sources": {"main:/data": "/mnt/disk/media"}}, exposure="lan",
                       auth_mode="none")  # fmt: skip
    assert "overlaps the app folder" not in refused("/etc/virtual")
    records.mark_installed(api.rt.db, "base", 1)
    assert "overlaps the app folder /mnt/disk/media" in refused("/mnt/disk")
    monkeypatch.setattr(settings_router, "install_root", lambda: PurePosixPath("/srv/app/hull"))
    assert "overlaps the install root" in refused("/srv/app")
    monkeypatch.setattr(settings_router, "virtual_root_path_problem", lambda p, owned: f"{p} is not empty")
    assert "/mnt/virtual is not empty" in refused("/mnt/virtual")


def test_the_virtual_library_is_off_and_needs_the_virtual_folder(api):
    c = api.client()
    assert api.rt.settings.paths.virtual_library is False
    r = c.put("/api/settings/paths", json={"virtual_library": True})
    assert r.status_code == 422 and "virtual_library needs a virtual_root" in r.text
    assert c.put("/api/settings/paths", json={"virtual_root": "/mnt/virtual", "virtual_library": True}).status_code == 200
    r = c.put("/api/settings/paths", json={"virtual_root": None})  # not while the library is on
    assert r.status_code == 422 and api.rt.settings.paths.virtual_root == "/mnt/virtual"


@pytest.mark.usefixtures("cheap_hash")
def test_switching_the_virtual_library_needs_a_fresh_reauth(api, monkeypatch):
    clock = freeze(monkeypatch)
    setup_admin(api)
    b = Browser(api)
    assert b.login().status_code == 200
    for value in (True, False):
        clock.advance(seconds=400)
        patch = {"virtual_root": "/mnt/virtual", "virtual_library": value}
        r = b.request("PUT", "/api/settings/paths", json=patch)
        assert (r.status_code, r.json()["code"]) == (403, "reauth_required")
        assert b.post("/api/auth/reauth", {"password": PASSWORD}).status_code == 200
        assert b.request("PUT", "/api/settings/paths", json=patch).status_code == 200
        clock.advance(seconds=400)
        assert b.request("PUT", "/api/settings/paths", json=patch).status_code == 200  # nothing changes


def test_the_tag_for_streamed_titles_is_off_and_needs_the_virtual_folder(api):
    c = api.client()
    assert api.rt.settings.paths.virtual_ready_tag is False
    r = c.put("/api/settings/paths", json={"virtual_ready_tag": True})
    assert r.status_code == 422 and "virtual_ready_tag needs a virtual_root" in r.text
    assert c.put("/api/settings/paths", json={"virtual_root": "/mnt/virtual", "virtual_ready_tag": True}).status_code == 200
    assert api.rt.settings.paths.virtual_library is False  # neither switch needs the other
    r = c.put("/api/settings/paths", json={"virtual_root": None})  # not while the tag is on
    assert r.status_code == 422 and api.rt.settings.paths.virtual_root == "/mnt/virtual"


@pytest.mark.parametrize("bad", [{"virtual_ready_daily": 0}, {"virtual_ready_daily": 21}, {"virtual_ready_collection": " x"},
                                 *({"virtual_ready_collection": bad} for bad in (
                                     "x" * 201, "a\n" + "x" * 201, "a\n", "\na", "a\n b", "a\r\nb", "a\n\nb", "a\nb\nc", "a\tb"))])  # fmt: skip
def test_the_preparation_of_copies_is_off_and_its_values_have_bounds(api, bad):
    paths = api.rt.settings.paths
    assert (paths.virtual_ready_collection, paths.virtual_ready_daily) == ("", 5)
    assert api.client().put("/api/settings/paths", json=bad).status_code == 422


@pytest.mark.usefixtures("cheap_hash")
@pytest.mark.parametrize(("key", "values"), [("virtual_ready_tag", (True, False)), ("virtual_ready_daily", (6, 5)),
                                            ("virtual_ready_collection", ("Old films", "Old films\nOld; shows", ""))])  # fmt: skip
def test_switching_the_tag_for_streamed_titles_needs_a_fresh_reauth(api, monkeypatch, key, values):
    clock = freeze(monkeypatch)
    setup_admin(api)
    b = Browser(api)
    assert b.login().status_code == 200
    for value in values:
        clock.advance(seconds=400)
        patch = {"virtual_root": "/mnt/virtual", key: value}
        r = b.request("PUT", "/api/settings/paths", json=patch)
        assert (r.status_code, r.json()["code"]) == (403, "reauth_required")
        assert b.post("/api/auth/reauth", {"password": PASSWORD}).status_code == 200
        assert b.request("PUT", "/api/settings/paths", json=patch).status_code == 200


def test_the_switch_of_the_virtual_library_tells_an_installed_clyde(api, monkeypatch):
    from stackhull.links import reconcile

    synced = []
    monkeypatch.setattr(reconcile, "request_sync", lambda rt, params=None, *, actor="": synced.append((params, actor)) or 7)
    c = api.client()

    def put(**values):
        r = c.put("/api/settings/paths", json=values)
        assert r.status_code == 200, r.text

    put(virtual_root="/mnt/virtual", virtual_library=True)
    assert synced == []  # Clyde is not installed
    put(virtual_library=False)
    records.upsert_app(api.rt.db, "clyde", options={}, exposure="internal", auth_mode="none")
    records.mark_installed(api.rt.db, "clyde", 1)
    put(virtual_library=True)
    put(virtual_library=True)  # unchanged
    assert synced == [({"app": "clyde"}, "operator")]

    def broken(*_a, **_k):
        raise RuntimeError("no")

    monkeypatch.setattr(reconcile, "request_sync", broken)
    put(virtual_library=False)  # the setting is saved all the same


def test_a_run_of_the_virtual_library_by_hand(api, monkeypatch):
    c, route = api.client(), "/api/settings/storage/virtual-library"
    queued = []
    monkeypatch.setattr(api.rt.runner, "submit", lambda kind, params, **kw: queued.append((kind, params, kw)) or 5)
    assert c.post(route, json={"preview": True}).status_code == 409  # no virtual folder
    assert c.put("/api/settings/paths", json={"virtual_root": "/mnt/virtual"}).status_code == 200
    assert c.post(route).status_code == 409 and queued == []  # off
    r = c.post(route, json={"preview": True})  # a preview works before it is on
    assert (r.status_code, r.json()) == (202, {"job_id": 5}), r.text
    assert c.put("/api/settings/paths", json={"virtual_library": True}).status_code == 200
    assert c.post(route).status_code == 202 and c.post(route, json={"accept": True}).status_code == 202
    assert [(k, p, kw) for k, p, kw in queued] == [
        ("storage.virtual_library", {"preview": preview, "accept": accept}, {"actor": "operator"})
        for preview, accept in ((True, False), (False, False), (False, True))]
    assert c.post(route, json={"force": True}).status_code == 422


def test_a_federation_change_needs_a_fresh_reauth(api, monkeypatch):
    # the role and the hub URL decide where this site sends its push token and its logs
    clock = freeze(monkeypatch)
    setup_admin(api)
    b = Browser(api)
    assert b.login().status_code == 200
    clock.advance(seconds=400)
    for patch in ({"role": "spoke", "hub_url": "https://hub.example.com"}, {"role": "hub"}, {"push_logs": False}):
        r = b.request("PUT", "/api/settings/federation", json=patch)
        assert (r.status_code, r.json()["code"]) == (403, "reauth_required"), patch
    fed = api.rt.store.get("federation")
    assert (fed.role, fed.hub_url, fed.push_logs) == ("off", None, True)
    assert b.request("PUT", "/api/settings/federation", json={"role": "off"}).status_code == 200  # no change
    assert b.post("/api/auth/reauth", {"password": PASSWORD}).status_code == 200
    r = b.request("PUT", "/api/settings/federation", json={"role": "spoke", "hub_url": "https://hub.example.com"})
    assert r.status_code == 200, r.text
    assert api.client().put("/api/settings/federation", json={"push_logs": False}).status_code == 200  # local token


def test_a_federation_role_or_hub_change_queues_an_observe_sync_and_other_edits_do_not(api, monkeypatch):
    from stackhull.links import reconcile

    synced: list[str] = []
    monkeypatch.setattr(reconcile, "request_sync", lambda rt, actor="operator": synced.append(actor) or 7)
    c = api.client()
    r = c.put("/api/settings/federation", json={"role": "hub"})
    assert r.status_code == 200, r.text
    assert synced == ["operator"]
    r = c.put("/api/settings/federation", json={"role": "hub"})  # unchanged
    assert r.status_code == 200, r.text
    assert synced == ["operator"]


def test_a_role_change_to_or_from_hub_redeploys_an_installed_prometheus(api, monkeypatch):
    calls = []
    monkeypatch.setattr(api.rt.runner, "submit", lambda kind, params, **kw: (kind == "app.redeploy" and calls.append((kind, params, kw))) or 1)
    monkeypatch.setattr(api.rt.docker, "inspect_container", lambda name: {"State": {"Running": True}})
    c = api.client()
    assert c.put("/api/settings/federation", json={"role": "hub"}).status_code == 200
    assert calls == []  # Prometheus not installed: its install renders the flag
    records.upsert_app(api.rt.db, "prometheus", options={}, exposure="lan", auth_mode="none")
    records.mark_installed(api.rt.db, "prometheus", 1)
    assert c.put("/api/settings/federation", json={"push_logs": False}).status_code == 200
    assert calls == []  # still a hub
    assert c.put("/api/settings/federation", json={"role": "spoke", "hub_url": "https://hub.example.com"}).status_code == 200
    assert calls == [("app.redeploy", {"app": "prometheus"}, {"app_id": "prometheus", "actor": "operator"})]
    assert c.put("/api/settings/federation", json={"hub_url": "https://other.example.com"}).status_code == 200
    assert len(calls) == 1  # spoke to spoke: the flag does not change
    assert c.put("/api/settings/federation", json={"role": "hub"}).status_code == 200
    assert len(calls) == 2


def test_a_role_change_never_starts_a_stopped_prometheus(api, monkeypatch):
    calls = []
    monkeypatch.setattr(api.rt.runner, "submit", lambda kind, params, **kw: (kind == "app.redeploy" and calls.append((kind, params, kw))) or 1)
    records.upsert_app(api.rt.db, "prometheus", options={}, exposure="lan", auth_mode="none")
    records.mark_installed(api.rt.db, "prometheus", 1)
    for state in ({"State": {"Running": False}}, None):
        monkeypatch.setattr(api.rt.docker, "inspect_container", lambda name, s=state: s)
        role = "spoke" if api.rt.store.get("federation").role == "hub" else "hub"
        body = {"role": role, "hub_url": "https://hub.example.com"} if role == "spoke" else {"role": role}
        assert api.client().put("/api/settings/federation", json=body).status_code == 200
        assert calls[-1][1] == {"app": "prometheus", "create_only": True}  # re-rendered and created, not started
    assert len(calls) == 2


def test_a_failed_redeploy_request_never_fails_the_role_change(api, monkeypatch):
    def broken(*_a, **_kw):
        raise RuntimeError("runner down")

    monkeypatch.setattr(api.rt.runner, "submit", broken)
    records.upsert_app(api.rt.db, "prometheus", options={}, exposure="lan", auth_mode="none")
    records.mark_installed(api.rt.db, "prometheus", 1)
    assert api.client().put("/api/settings/federation", json={"role": "hub"}).status_code == 200
    assert api.rt.store.get("federation").role == "hub"
