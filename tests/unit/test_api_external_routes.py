"""The external-routes API and ``hull routes``."""

from __future__ import annotations

import json

import pytest
from _api_helpers import make_api
from _auth_helpers import PASSWORD, Browser, freeze, setup_admin

from stackhull.lifecycle import external_routes, records

BASE = "/api/edge/external-routes"
ROUTES = [("GET", BASE), ("POST", BASE), ("PUT", f"{BASE}/router"), ("DELETE", f"{BASE}/router")]


@pytest.fixture
def api(cli, cheap_hash):
    return make_api(cli, apps={"web": {}})


def body(**over):
    return {"host": "router", "backend_url": "https://192.0.2.1:8443", "tls_verify": False, **over}


def aged(api, monkeypatch):
    clock = freeze(monkeypatch)
    setup_admin(api)
    b = Browser(api)
    assert b.login().status_code == 200
    clock.advance(seconds=400)  # past the re-auth window
    return b


def test_no_session_is_401(api):
    for method, path in ROUTES:
        r = api.client(token=False).request(method, path, json={})
        assert r.status_code == 401 and r.json()["code"] == "unauthorized", path


def test_crud_round_trip(api):
    c = api.client()
    assert c.get(BASE).json() == []
    r = c.post(BASE, json=body())
    assert r.status_code == 201
    assert r.json() == {"host": "router", "fqdn": "router.example.com", "backend_url": "https://192.0.2.1:8443",
                        "tls_verify": False, "auth": "sso", "enabled": True, "source": "operator",
                        "pending": False, "conflict": None}  # fmt: skip
    r = c.put(f"{BASE}/router", json={"enabled": False, "backend_url": "http://nas.example.com:5000"})
    assert r.status_code == 200 and (r.json()["enabled"], r.json()["backend_url"]) == (False, "http://nas.example.com:5000")
    assert [x["host"] for x in c.get(BASE).json()] == ["router"]
    assert c.delete(f"{BASE}/router").status_code == 204
    assert c.get(BASE).json() == []


def test_errors_are_422_409_and_404(api):
    c = api.client()
    r = c.post(BASE, json=body(backend_url="http://127.0.0.1:80"))
    assert r.status_code == 422 and "127.0.0.1" not in r.text
    assert c.post(BASE, json=body(host="a.b")).status_code == 422
    assert c.post(BASE, json=body(extra=1)).status_code == 422
    assert c.post(BASE, json=body()).status_code == 201
    r = c.post(BASE, json=body())
    assert r.status_code == 409 and r.json()["code"] == "conflict"
    assert c.post(BASE, json=body(host="stackhull")).status_code == 409
    assert c.put(f"{BASE}/router", json={"host": "other"}).status_code == 422
    assert c.put(f"{BASE}/router", json={"backend_url": "ftp://192.0.2.1"}).status_code == 422
    assert c.put(f"{BASE}/nope", json={"enabled": False}).status_code == 404
    assert c.delete(f"{BASE}/nope").status_code == 404


def test_a_route_on_an_app_host_is_listed_with_its_conflict(api):
    host = api.rt.registry.get("web").http_host
    with api.rt.db.transaction() as conn:
        conn.execute("INSERT INTO external_routes VALUES (?, 'http://192.0.2.9', 1, 'sso', 1, 'operator', 'x', 'x')",
                     (host,))  # fmt: skip
    records.upsert_app(api.rt.db, "web", options={}, exposure="domain", auth_mode="sso")
    records.mark_installed(api.rt.db, "web", 1)
    assert api.client().get(BASE).json()[0]["conflict"] == "web"
    with api.rt.db.transaction() as conn:
        conn.execute("UPDATE external_routes SET enabled = 0")
    assert api.client().get(BASE).json()[0]["conflict"] is None  # a disabled route serves nothing: no conflict


def test_a_new_backend_or_an_open_route_needs_a_recent_reauth(api, monkeypatch):
    b = aged(api, monkeypatch)
    for auth in ("none", "sso"):  # every create names a new backend target
        r = b.post(BASE, body(auth=auth))
        assert (r.status_code, r.json()["code"]) == (403, "reauth_required")
    assert external_routes.get_route(api.rt.db, "router") is None
    external_routes.create_route(api.rt, "router", "https://192.0.2.1:8443", tls_verify=False, auth="sso", enabled=True)
    for change in ({"auth": "none"}, {"backend_url": "http://192.0.2.7:80"}):
        r = b.request("PUT", f"{BASE}/router", json=change)
        assert (r.status_code, r.json()["code"]) == (403, "reauth_required")
    assert b.request("PUT", f"{BASE}/router", json={"enabled": False}).status_code == 200
    assert b.request("PUT", f"{BASE}/router", json={"backend_url": "https://192.0.2.1:8443"}).status_code == 200
    assert b.post("/api/auth/reauth", {"password": PASSWORD}).status_code == 200
    assert b.request("PUT", f"{BASE}/router", json={"auth": "none"}).status_code == 200
    assert b.request("DELETE", f"{BASE}/router").status_code == 204


# -- hull routes ------------------------------------------------------------------------------------


def test_cli_add_list_set_remove(api, cli, capsys):
    assert cli.run("routes", "add", "router", "https://192.0.2.1:8443", "--no-tls-verify") == 0
    out = capsys.readouterr().out
    assert "added router.example.com -> https://192.0.2.1:8443 [login sso, tls verify off, enabled, operator]" in out
    assert cli.run("routes", "set", "router", "--auth", "none", "--disable") == 0
    assert "login none" in capsys.readouterr().out
    assert cli.run("routes", "set", "router", "--enable") == 0
    assert "without the StackHull login" in capsys.readouterr().err
    assert cli.run("routes", "set", "router") == 2
    assert cli.run("routes", "list", "--json") == 0
    assert [r["host"] for r in json.loads(capsys.readouterr().out)] == ["router"]
    assert cli.run("routes", "remove", "router") == 0
    assert "removed external route router" in capsys.readouterr().out
    assert cli.run("routes", "list") == 0
    assert capsys.readouterr().out.strip() == "no external routes"


def test_cli_errors(api, cli, capsys):
    assert cli.run("routes", "add", "router", "http://127.0.0.1") == 2
    assert cli.run("routes", "add", "stackhull", "http://192.0.2.1") == 1
    assert cli.run("routes", "remove", "nope") == 1
    assert "no such external route" in capsys.readouterr().err


# -- import and export ------------------------------------------------------------------------------

IMPORT = f"{BASE}/import"
FILE = """version: 1
routes:
  - {host: nas, backend_url: "http://192.0.2.5:5000", auth: none}
  - {host: router, backend_url: "https://192.0.2.1:8443", tls_verify: false}
"""


def test_import_preview_writes_nothing(api, monkeypatch):
    from stackhull.lifecycle import edge

    calls = []
    monkeypatch.setattr(edge, "trigger_apply", lambda *a, **k: calls.append(1))
    r = api.client().post(IMPORT, json={"content": FILE})
    assert r.status_code == 200
    rows = {x["host"]: x for x in r.json()["rows"]}
    assert (rows["nas"]["status"], rows["nas"]["no_login"], rows["router"]["status"]) == ("create", True, "create")
    assert "applied" not in r.json() or r.json()["applied"] is None
    assert external_routes.list_routes(api.rt.db) == [] and calls == []


def test_import_apply_needs_a_recent_reauth(api, monkeypatch):
    b = aged(api, monkeypatch)
    r = b.post(IMPORT, {"content": FILE, "apply": True})
    assert (r.status_code, r.json()["code"]) == (403, "reauth_required")
    assert external_routes.list_routes(api.rt.db) == []
    assert b.post(IMPORT, {"content": FILE}).status_code == 200  # a preview needs none


def test_import_apply_creates_and_updates_with_one_trigger(api, monkeypatch):
    from stackhull.lifecycle import edge

    calls = []
    monkeypatch.setattr(edge, "trigger_apply", lambda *a, **k: calls.append(1))
    external_routes.create_route(api.rt, "router", "http://192.0.2.7:80", tls_verify=True, auth="sso", enabled=True,
                                trigger=False)  # fmt: skip
    c = api.client()
    r = c.post(IMPORT, json={"content": FILE, "apply": True})
    assert r.status_code == 200 and r.json()["applied"] == ["nas"] and calls == [1]
    assert external_routes.get_route(api.rt.db, "router").backend_url == "http://192.0.2.7:80"
    r = c.post(IMPORT, json={"content": FILE, "apply": True, "on_existing": "update"})
    assert r.json()["applied"] == ["router"] and r.json()["counts"]["unchanged"] == 1 and calls == [1, 1]
    assert external_routes.get_route(api.rt.db, "router").backend_url == "https://192.0.2.1:8443"


def test_import_bad_yaml_is_422_without_echoing_it(api):
    c = api.client()
    for text in ("version: 1\nroutes: [secret-token-xyz", "just-a-secret-string-abc"):
        for apply in (False, True):
            r = c.post(IMPORT, json={"content": text, "apply": apply})
            assert r.status_code == 422 and "secret" not in r.text, text
    assert c.post(IMPORT, json={"content": "x" * (256 * 1024 + 1)}).status_code == 422
    assert c.post(IMPORT, json={"content": FILE, "on_existing": "bogus"}).status_code == 422


def test_import_hosts_are_capped_and_not_echoed(api):
    long_host = "a" * 200 + "secret-token-xyz"
    r = api.client().post(IMPORT, json={"content": FILE, "apply": True, "hosts": [long_host]})
    assert r.status_code == 422 and "secret" not in r.text
    assert external_routes.list_routes(api.rt.db) == []


def test_export_headers_and_round_trip(api):
    c = api.client()
    assert c.post(IMPORT, json={"content": FILE, "apply": True}).status_code == 200
    r = c.get(f"{BASE}/export")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/yaml")
    assert r.headers["content-disposition"] == "attachment; filename=external-routes.yml"
    assert r.headers["cache-control"] == "no-store"
    again = c.post(IMPORT, json={"content": r.text, "on_existing": "update"}).json()
    assert {x["status"] for x in again["rows"]} == {"unchanged"}


def test_cli_import_dry_run_yes_and_export(api, cli, capsys, tmp_path, monkeypatch):
    f = tmp_path / "in.yml"
    f.write_text(FILE, encoding="utf-8")
    assert cli.run("routes", "import", str(f), "--dry-run") == 0
    cap = capsys.readouterr()
    assert "create    nas -> http://192.0.2.5:5000" in cap.out and "without the StackHull login" in cap.err
    assert external_routes.list_routes(api.rt.db) == []
    assert cli.run("routes", "import", str(f)) == 2  # not a terminal and no --yes: declined, nothing written
    assert "pass --yes" in capsys.readouterr().err and external_routes.list_routes(api.rt.db) == []
    assert cli.run("routes", "import", str(f), "--yes") == 0
    assert "imported 2 route(s), 0 failed" in capsys.readouterr().out
    assert cli.run("routes", "import", str(f), "--yes") == 2  # everything unchanged
    assert "nothing to import" in capsys.readouterr().err
    assert cli.run("routes", "export") == 0
    assert "host: nas" in capsys.readouterr().out
    out = tmp_path / "out.yml"
    assert cli.run("routes", "export", str(out)) == 0
    assert out.read_text(encoding="utf-8").startswith("# StackHull external routes")
    if hasattr(__import__("os"), "geteuid"):
        assert out.stat().st_mode & 0o777 == 0o600


def test_cli_import_asks_on_a_terminal_and_refuses_bad_files(api, cli, capsys, tmp_path, monkeypatch):
    from stackhull.cli import commands

    f = tmp_path / "in.yml"
    f.write_text(FILE, encoding="utf-8")
    monkeypatch.setattr(commands._common, "interactive", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    assert cli.run("routes", "import", str(f)) == 2 and external_routes.list_routes(api.rt.db) == []
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    assert cli.run("routes", "import", str(f)) == 0 and len(external_routes.list_routes(api.rt.db)) == 2
    big = tmp_path / "big.yml"
    big.write_text("#" * (256 * 1024 + 1), encoding="utf-8")
    assert cli.run("routes", "import", str(big), "--yes") == 1 and "larger than 256 KiB" in capsys.readouterr().err
    assert cli.run("routes", "import", str(tmp_path / "none.yml"), "--yes") == 1
    bad = tmp_path / "bad.yml"
    bad.write_text("just-a-secret-string", encoding="utf-8")
    assert cli.run("routes", "import", str(bad), "--yes") == 2 and "secret" not in capsys.readouterr().err


TCP_FILE = """http:
  routers:
    nas: {rule: "Host(`nas`)", service: nas}
  services:
    nas: {loadBalancer: {servers: [{url: "http://192.0.2.5:5000"}]}}
tcp:
  routers:
    ssh: {rule: "HostSNI(`*`)", service: ssh}
"""


def test_a_preview_row_without_a_host_carries_its_place_in_the_file(api, cli, capsys, tmp_path):
    r = api.client().post(IMPORT, json={"content": TCP_FILE})
    assert r.status_code == 200
    by_ref = {x["ref"]: x for x in r.json()["rows"]}
    assert by_ref["router nas"]["host"] == "nas"
    assert (by_ref["tcp router ssh"]["host"], by_ref["tcp router ssh"]["status"]) == ("", "skip")
    f = tmp_path / "tcp.yml"
    f.write_text(TCP_FILE, encoding="utf-8")
    assert cli.run("routes", "import", str(f), "--dry-run") == 0
    out = capsys.readouterr().out
    assert "skip      tcp router ssh -> -" in out and "create    nas -> http://192.0.2.5:5000" in out
