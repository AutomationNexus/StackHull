"""External routes in bulk: parse a routes file or a Traefik file, plan it, apply it, export."""

from __future__ import annotations

import json
import shutil
from types import SimpleNamespace

import pytest
import yaml
from _render_helpers import FIXTURES

from stackhull.apps.registry import Registry
from stackhull.core import naming
from stackhull.lifecycle import edge, external_routes, records
from stackhull.lifecycle import external_routes_file as erf
from stackhull.lifecycle.external_routes import create_route, get_route, list_routes
from stackhull.lifecycle.external_routes_file import RoutesFileError, parse, plan

DOMAIN = "example.com"

ROUTES_FILE = """\
version: 1
routes:
  - host: nas
    backend_url: http://192.0.2.5:5000
  - host: Router.example.com
    backend_url: https://192.0.2.1:8443/
    tls_verify: false
    auth: none
  - host: lab
    backend_url: http://[2001:db8::5]:8080
    enabled: false
"""

TRAEFIK_FILE = """\
http:
  routers:
    nas:
      rule: Host(`nas.example.com`)
      entryPoints: [https]
      service: nas
      tls: {certResolver: le}
    router:
      rule: "Host(`router.example.com`)"
      service: router@file
    bare:
      rule: Host(`pve`)
      service: pve
    mw:
      rule: Host(`mw.example.com`)
      middlewares: [basic]
      service: nas
    path:
      rule: Host(`path.example.com`) && PathPrefix(`/x`)
      service: nas
    tmpl:
      rule: "Host(`tmpl.{{ env "DOMAIN" }}`)"
      service: nas
    tmplurl:
      rule: Host(`tmplurl.example.com`)
      service: tmplurl
    multi:
      rule: Host(`multi.example.com`)
      service: multi
    tlsopt:
      rule: Host(`tlsopt.example.com`)
      service: nas
      tls: {options: modern}
    docker:
      rule: Host(`docker.example.com`)
      service: whoami@docker
    again:
      rule: Host(`nas.example.com`)
      service: nas
  services:
    nas:
      loadBalancer:
        servers: [{url: "http://192.0.2.5:5000"}]
    router:
      loadBalancer:
        servers: [{url: "https://192.0.2.1:8443"}]
        serversTransport: insecure
    pve:
      loadBalancer:
        passHostHeader: true
        servers: [{url: "https://[2001:db8::7]:8006"}]
    tmplurl:
      loadBalancer:
        servers: [{url: "http://{{ env "NAS_IP" }}:5000"}]
    multi:
      loadBalancer:
        servers: [{url: "http://192.0.2.5"}, {url: "http://192.0.2.6"}]
  serversTransports:
    insecure: {insecureSkipVerify: true}
tcp:
  routers:
    ssh: {rule: "HostSNI(`*`)", service: ssh}
"""


@pytest.fixture
def env(life, tmp_path, monkeypatch):
    root = tmp_path / "manifests"
    shutil.copytree(FIXTURES / "traefik", root)
    (tmp_path / "apps").mkdir()
    rt = life.build()
    rt.registry = Registry.load(root)
    rt.bootstrap = SimpleNamespace(port=8800)
    rt.triggers = []
    monkeypatch.setattr(edge, "trigger_apply", lambda r, **kw: rt.triggers.append(kw))
    return rt


def add_app(rt, app_id):
    records.upsert_app(rt.db, app_id, options={}, exposure="domain", auth_mode="sso")
    records.mark_installed(rt.db, app_id, 1)


def by_host(cands):
    return {c.host: c for c in cands}


def by_ref(cands):
    return {c.ref: c for c in cands}


def statuses(rows):
    return {r.host: (r.status, r.reason) for r in rows}


def activity_rows(rt, action="edge.external_route.%"):
    return rt.db.connection().execute(
        "SELECT action, target, detail_json FROM activity WHERE action LIKE ? ORDER BY id", (action,)).fetchall()


# -- parse: the StackHull format --------------------------------------------------------------------


def test_the_stackhull_format_is_read_and_normalised():
    got = by_host(parse(ROUTES_FILE, DOMAIN))
    assert list(got) == ["nas", "router", "lab"]
    nas, router, off = got["nas"], got["router"], got["lab"]
    assert (nas.backend_url, nas.tls_verify, nas.auth, nas.enabled, nas.reason) == (
        "http://192.0.2.5:5000", True, "sso", True, None)
    assert (router.backend_url, router.tls_verify, router.auth, router.no_login) == (
        "https://192.0.2.1:8443", False, "none", True)
    assert (off.backend_url, off.enabled, off.no_login) == ("http://[2001:db8::5]:8080", False, False)


@pytest.mark.parametrize(("route", "reason"), [
    ({"host": "nas", "backend_url": "http://127.0.0.1"}, "backend: a loopback address is not allowed as a backend"),
    ({"host": "nas", "backend_url": "ftp://192.0.2.5"}, "backend: the backend URL scheme must be http or https"),
    ({"host": "nas"}, "backend: a backend URL is required"),
    ({"host": "a.b.example.com", "backend_url": "http://192.0.2.5"}, "host is not one label under example.com"),
    ({"host": "nas.other.example", "backend_url": "http://192.0.2.5"}, "host is not one label under example.com"),
    ({"host": "a_b", "backend_url": "http://192.0.2.5"}, "host is not one label under example.com"),
    ({"backend_url": "http://192.0.2.5"}, "the host is missing"),
    ({"host": False, "backend_url": "http://192.0.2.5"}, "quote the host: YAML reads it as bool"),
    ({"host": "nas", "backend_url": "http://192.0.2.5", "auth": "basic"}, "the login must be sso or none"),
    ({"host": "nas", "backend_url": "http://192.0.2.5", "tls_verify": "no"}, "tls_verify must be true or false"),
    ({"host": "nas", "backend_url": "http://192.0.2.5", "enabled": 1}, "enabled must be true or false"),
    ({"host": "nas", "backend_url": "http://192.0.2.5", "source": "migrate"}, "unknown keys: source"),
    ({"host": "nas", "backend_url": 'http://{{ env "IP" }}'}, "uses the env template IP, which is not expanded"),
])  # fmt: skip
def test_a_bad_stackhull_row_is_skipped_with_the_reason_and_no_url_in_it(route, reason):
    [c] = parse(yaml.safe_dump({"version": 1, "routes": [route]}), DOMAIN)
    assert c.reason == reason
    assert "192.0.2" not in c.reason and "127.0.0.1" not in c.reason
    if c.reason.startswith("backend"):
        assert c.backend_url is None


def test_an_unquoted_yaml_boolean_host_says_to_quote_it():
    [c] = parse("version: 1\nroutes:\n  - {host: off, backend_url: 'http://192.0.2.5'}\n", DOMAIN)
    assert (c.host, c.reason) == ("false", "quote the host: YAML reads it as bool")


def test_a_bare_label_is_accepted_and_an_fqdn_needs_the_domain():
    text = yaml.safe_dump({"version": 1, "routes": [{"host": "nas", "backend_url": "http://192.0.2.5"},
                                                    {"host": "pve.example.com", "backend_url": "http://192.0.2.6"}]})
    with_domain = by_host(parse(text, DOMAIN))
    assert with_domain["nas"].reason is None and with_domain["pve"].reason is None
    without = by_host(parse(text, None))
    assert without["nas"].reason is None
    assert without["pve.example.com"].reason == "set the domain first"


@pytest.mark.parametrize(("doc", "msg"), [
    ({"version": 2, "routes": []}, "version: 1"),
    ({"version": True, "routes": []}, "version: 1"),
    ({"routes": []}, "version: 1"),
    ({"version": 1, "routes": {"nas": {}}}, "routes must be a list"),
    ({"version": 1, "routes": [], "extra": 1}, "unknown top-level keys in the routes file: 1 found"),
    ({"something": "else"}, "neither a StackHull routes file"),
])  # fmt: skip
def test_a_bad_routes_file_is_refused_as_a_whole(doc, msg):
    with pytest.raises(RoutesFileError, match=msg):
        parse(yaml.safe_dump(doc), DOMAIN)


def test_unknown_top_level_keys_are_not_echoed():
    text = yaml.safe_dump({"version": 1, "routes": [], "secret-key-xyz": 1, "other": 2})
    with pytest.raises(RoutesFileError) as exc:
        parse(text, DOMAIN)
    msg = str(exc.value)
    assert "unknown top-level keys in the routes file: 2 found" in msg
    assert "secret-key-xyz" not in msg and "other" not in msg
    assert "only version and routes" in msg


@pytest.mark.parametrize(("text", "msg"), [
    ("", "empty"), ("- a\n- b\n", "not a YAML mapping"), ("http: [unclosed\n", "not valid YAML"),
    ("[http.routers.nas]\nrule = \"Host(`nas.example.com`)\"\n", "TOML is not accepted"),
    ("# a comment\nversion = 1\n", "TOML is not accepted"),
    ("[[http.routers]]\n", "TOML is not accepted"),
    ("version: 1\nroutes: !!python/object:os.system {}\n", "not valid YAML"),
    ("version: 1\n---\nversion: 1\n", "one YAML document"),
])  # fmt: skip
def test_unreadable_files_are_refused(text, msg):
    with pytest.raises(RoutesFileError, match=msg):
        parse(text, DOMAIN)


def test_toml_detection_is_a_linear_scan():
    from stackhull.lifecycle.external_routes_file import _refuse_toml

    _refuse_toml('"' * 50_000)  # long runs of quotes are not TOML and must not backtrack
    with pytest.raises(RoutesFileError, match="TOML is not accepted"):
        _refuse_toml("[" + '"' * 50_000 + "]")
    with pytest.raises(RoutesFileError, match="TOML is not accepted"):
        _refuse_toml('"' * 25_000 + " = 1")


def test_a_multi_document_traefik_file_must_be_one_document():
    text = ("http:\n  routers:\n    a: {rule: 'Host(`a`)', service: s}\n---\n"
            "http:\n  routers:\n    b: {rule: 'Host(`b`)', service: s}\n")  # fmt: skip
    with pytest.raises(RoutesFileError, match="the file must be one YAML document"):
        parse(text, DOMAIN)


def test_a_non_string_is_refused():
    with pytest.raises(RoutesFileError, match="text"):
        parse(b"version: 1", DOMAIN)  # type: ignore[arg-type]


# -- parse: limits ----------------------------------------------------------------------------------


def test_the_size_cap():
    pad = "#" + "x" * 1000 + "\n"
    ok = ROUTES_FILE + pad * ((erf.MAX_BYTES - len(ROUTES_FILE)) // len(pad))
    assert len(ok.encode()) <= erf.MAX_BYTES and len(parse(ok, DOMAIN)) == 3
    with pytest.raises(RoutesFileError, match="larger than 256 KiB"):
        parse(ok + pad, DOMAIN)
    with pytest.raises(RoutesFileError, match="larger than"):  # counted in bytes, not characters
        parse(ROUTES_FILE + "# " + "é" * (erf.MAX_BYTES // 2), DOMAIN)


def test_the_route_count_cap_in_both_formats():
    def routes(n):
        return yaml.safe_dump({"version": 1, "routes": [{"host": f"h{i}", "backend_url": "http://192.0.2.5"}
                                                        for i in range(n)]})  # fmt: skip

    def routers(n):
        return yaml.safe_dump({"http": {"routers": {f"r{i}": {"rule": f"Host(`h{i}`)", "service": "s"}
                                                    for i in range(n)}}})  # fmt: skip

    assert len(parse(routes(erf.MAX_ROUTES), DOMAIN)) == erf.MAX_ROUTES
    assert len(parse(routers(erf.MAX_ROUTES), DOMAIN)) == erf.MAX_ROUTES
    with pytest.raises(RoutesFileError, match="more than 500 routes"):
        parse(routes(erf.MAX_ROUTES + 1), DOMAIN)
    with pytest.raises(RoutesFileError, match="more than 500 routers"):
        parse(routers(erf.MAX_ROUTES + 1), DOMAIN)


def test_yaml_aliases_are_refused_before_anything_is_built(monkeypatch):
    laughs = "a: &a [x, x, x, x, x, x, x, x, x]\n" + "".join(
        f"{c}: &{c} [*{p}, *{p}, *{p}, *{p}, *{p}, *{p}, *{p}, *{p}, *{p}]\n" for p, c in zip("abcdefgh", "bcdefghi", strict=True))
    built = []
    monkeypatch.setattr(erf, "_construct", lambda text: built.append(text))
    with pytest.raises(RoutesFileError, match="aliases"):
        parse(laughs, DOMAIN)
    with pytest.raises(RoutesFileError, match="aliases"):
        parse("http:\n  services:\n    a: &s {loadBalancer: {servers: [{url: 'http://192.0.2.5'}]}}\n    b: *s\n", DOMAIN)
    assert built == []


@pytest.fixture(params=["libyaml", "pure"])
def loader(request, monkeypatch):
    """Run a test with libyaml's safe loader (when PyYAML has it) and with the pure-Python one."""
    if request.param == "libyaml" and not hasattr(yaml, "CSafeLoader"):
        pytest.skip("PyYAML is built without libyaml")
    monkeypatch.setattr(erf, "_SAFE_LOADER", yaml.CSafeLoader if request.param == "libyaml" else yaml.SafeLoader)
    return request.param


def test_libyaml_is_used_when_available():
    assert erf._SAFE_LOADER is getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def test_deep_nesting_is_refused(loader):
    # Some libyaml builds refuse the nesting in their own parser before the depth check sees level 33; either
    # refusal is a RoutesFileError, and the pure-Python loader always reaches our check.
    msg = "nested deeper" if loader == "pure" else "nested deeper|not valid YAML"
    with pytest.raises(RoutesFileError, match=msg):
        parse("http: " + "[" * 1000 + "]" * 1000 + "\n", DOMAIN)
    with pytest.raises(RoutesFileError, match=msg):  # never handed to a recursive composer
        parse("http: " + "[" * 120_000 + "]" * 120_000 + "\n", DOMAIN)


@pytest.mark.parametrize(("text", "msg"), [
    ("http: [unclosed\n", "not valid YAML \\(line 2\\)"),
    ("version: 1\nroutes: !!python/object:os.system {}\n", "not valid YAML"),
    ("version: 1\n---\nversion: 1\n", "one YAML document"),
    ("a: &a [x]\nb: *a\n", "aliases"),
])  # fmt: skip
def test_both_loaders_refuse_the_same_files(loader, text, msg):
    with pytest.raises(RoutesFileError, match=msg):
        parse(text, DOMAIN)


def test_an_integer_past_the_digit_limit_is_refused(loader):
    with pytest.raises(RoutesFileError, match="cannot be read"):
        parse("version: " + "9" * 5000 + "\nroutes: []\n", DOMAIN)


def test_both_loaders_read_the_same_routes(loader):
    got = by_ref(parse(TRAEFIK_FILE, DOMAIN))
    assert (got["router nas"].host, got["router nas"].backend_url) == ("nas", "http://192.0.2.5:5000")


# -- parse: the Traefik format ----------------------------------------------------------------------


def test_a_traefik_file_maps_plain_routers_and_reports_the_rest():
    got = by_ref(parse(TRAEFIK_FILE, DOMAIN))
    ok = {ref: (c.host, c.backend_url, c.tls_verify, c.auth, c.enabled) for ref, c in got.items() if c.reason is None}
    assert ok == {
        "router nas": ("nas", "http://192.0.2.5:5000", True, "sso", True),  # any entry point, own cert resolver
        "router router": ("router", "https://192.0.2.1:8443", False, "sso", True),  # insecure transport
        "router bare": ("pve", "https://[2001:db8::7]:8006", True, "sso", True),  # a bare label
    }  # fmt: skip
    reasons = {ref: c.reason for ref, c in got.items() if c.reason is not None}
    assert reasons == {
        "router mw": "uses middlewares",
        "router path": "rule is not a single Host()",
        "router tmpl": "uses the env template DOMAIN, which is not expanded",
        "router tmplurl": "uses the env template NAS_IP, which is not expanded",
        "router multi": "the service needs exactly one server",
        "router tlsopt": "custom TLS options",
        "router docker": "service is from the docker provider",
        "router again": "host also in router nas",
        "tcp router ssh": "TCP router (only HTTP routers are imported)",
    }
    assert not any(c.no_login for c in got.values())  # a Traefik route gets the StackHull login
    assert got["router mw"].host == "mw" and got["router path"].host == ""


def test_a_traefik_host_off_the_domain_or_without_a_domain_is_skipped():
    text = ("http:\n  routers:\n    a: {rule: 'Host(`a.other.example`)', service: s}\n"
            "    b: {rule: 'Host(`b`)', service: s}\n"
            "  services:\n    s: {loadBalancer: {servers: [{url: 'http://192.0.2.5'}]}}\n")  # fmt: skip
    got = by_ref(parse(text, DOMAIN))
    assert (got["router a"].host, got["router a"].reason) == ("a.other.example", "host is not one label under example.com")
    assert got["router b"].reason is None
    got = by_ref(parse(text, None))
    assert got["router a"].reason == "set the domain first" and got["router b"].reason is None


def test_a_traefik_bad_backend_is_skipped_without_echoing_it():
    text = ("http:\n  routers:\n    a: {rule: 'Host(`a`)', service: s}\n"
            "  services:\n    s: {loadBalancer: {servers: [{url: 'http://169.254.169.254'}]}}\n")  # fmt: skip
    [c] = parse(text, DOMAIN)
    assert c.reason == "backend: a link-local address is not allowed as a backend" and c.backend_url is None


def test_a_huge_service_or_provider_name_is_shortened_in_the_reason():
    huge = "x" * 20000
    text = ("http:\n  routers:\n"
            f"    missing: {{rule: 'Host(`a`)', service: {huge}}}\n"
            f"    provider: {{rule: 'Host(`b`)', service: s@{huge}}}\n"
            "    transport: {rule: 'Host(`c`)', service: t}\n"
            "  services:\n    s: {loadBalancer: {servers: [{url: 'http://192.0.2.5'}]}}\n"
            f"    t: {{loadBalancer: {{servers: [{{url: 'http://192.0.2.5'}}], "
            f"serversTransport: '{huge}'}}}}\n")  # fmt: skip
    got = by_ref(parse(text, DOMAIN))
    assert got["router missing"].reason.startswith("service x") and got["router missing"].reason.endswith("is not defined")
    assert got["router provider"].reason.startswith("service is from the x")
    assert got["router transport"].reason.startswith("serversTransport x")
    for ref in ("router missing", "router provider", "router transport"):
        assert got[ref].reason is not None and len(got[ref].reason) < 320, ref


# -- plan -------------------------------------------------------------------------------------------


def test_plan_creates_updates_and_leaves_alone(env):
    create_route(env, "nas", "http://192.0.2.5:5000", trigger=False)
    create_route(env, "router", "http://192.0.2.99", trigger=False)
    cands = parse(ROUTES_FILE, DOMAIN)
    assert statuses(plan(env, cands)) == {
        "nas": ("unchanged", None),
        "router": ("skip", "already an external route; update existing routes to change it"),
        "lab": ("create", None),
    }
    assert statuses(plan(env, cands, "update"))["router"] == ("update", None)
    with pytest.raises(ValueError, match="on_existing"):
        plan(env, cands, "replace")
    assert [r.host for r in list_routes(env.db)] == ["nas", "router"]  # a plan writes nothing


def test_plan_reports_conflicts_with_their_owner(env):
    add_app(env, "appsso")
    text = yaml.safe_dump({"version": 1, "routes": [
        {"host": h, "backend_url": "http://192.0.2.5"} for h in (naming.PANEL_HOST_DEFAULT, "appsso", "desk", "free")]})
    rows = {r.host: r for r in plan(env, parse(text, DOMAIN))}
    got = {h: (r.status, r.owner) for h, r in rows.items()}
    assert got == {naming.PANEL_HOST_DEFAULT: ("conflict", "the panel"), "appsso": ("conflict", "appsso"),
                   "desk": ("conflict", "the group remote-desktop"), "free": ("create", None)}  # fmt: skip
    assert rows["appsso"].reason == "host is used by appsso"
    assert rows["free"].as_dict() == {"host": "free", "backend_url": "http://192.0.2.5", "tls_verify": True,
                                      "auth": "sso", "enabled": True, "no_login": False, "ref": "routes[3]",
                                      "status": "create", "reason": None, "owner": None}  # fmt: skip


def test_plan_keeps_parse_reasons(env):
    rows = plan(env, parse(TRAEFIK_FILE, DOMAIN))
    assert {r.status for r in rows} == {"create", "skip"}
    assert next(r for r in rows if r.candidate.ref == "router mw").reason == "uses middlewares"


# -- apply ------------------------------------------------------------------------------------------


def test_apply_writes_the_rows_triggers_once_and_records_no_url(env):
    create_route(env, "router", "http://192.0.2.99", trigger=False)
    res = erf.apply(env, ROUTES_FILE, None, "update", actor="operator")
    assert res.applied == ["nas", "router", "lab"]  # file order
    assert res.failed == [] and len(env.triggers) == 1
    got = {r.host: r for r in list_routes(env.db)}
    assert (got["router"].backend_url, got["router"].auth, got["router"].tls_verify) == (
        "https://192.0.2.1:8443", "none", False)
    assert got["lab"].enabled is False and got["nas"].source == "operator"
    rows = activity_rows(env)
    assert [r[0] for r in rows].count("edge.external_route.imported") == 1
    assert [r[0] for r in rows][-1] == "edge.external_route.imported"
    _, target, detail = rows[-1]
    detail = json.loads(detail)
    assert detail == {"counts": {"create": 2, "update": 1, "unchanged": 0, "skip": 0, "conflict": 0,
                                 "applied": 3, "failed": 0},
                      "hosts": ["nas", "router", "lab"], "failed": []}  # fmt: skip
    for _, _, d in rows:
        assert "192.0.2" not in d and "2001:db8" not in d and "http" not in d


def test_apply_imports_only_selected_hosts_that_are_still_actionable(env):
    res = erf.apply(env, ROUTES_FILE, ["NAS", "ghost"])
    assert res.applied == ["nas"] and [r.host for r in list_routes(env.db)] == ["nas"]
    assert statuses(res.rows)["lab"] == ("skip", "not selected")
    assert len(env.triggers) == 1


def test_apply_replans_and_never_trusts_the_preview(env):
    preview = statuses(plan(env, parse(ROUTES_FILE, DOMAIN)))
    assert preview["nas"] == ("create", None)
    create_route(env, "nas", "http://192.0.2.77", trigger=False)  # taken since the preview
    res = erf.apply(env, ROUTES_FILE, ["nas"])
    assert res.applied == [] and get_route(env.db, "nas").backend_url == "http://192.0.2.77"
    assert env.triggers == []  # nothing written, no edge apply
    assert activity_rows(env, erf.IMPORTED) == []  # nothing applied or failed: no summary row


def test_apply_with_nothing_to_do_records_no_activity(env):
    res = erf.apply(env, ROUTES_FILE, hosts=[])  # nothing selected
    assert res.applied == [] and res.failed == [] and env.triggers == []
    assert activity_rows(env, erf.IMPORTED) == []
    create_route(env, "nas", "http://192.0.2.5:5000", trigger=False)
    create_route(env, "router", "https://192.0.2.1:8443", tls_verify=False, auth="none", trigger=False)
    create_route(env, "lab", "http://[2001:db8::5]:8080", enabled=False, trigger=False)
    res = erf.apply(env, ROUTES_FILE)  # every row unchanged
    assert res.applied == [] and res.failed == [] and env.triggers == []
    assert activity_rows(env, erf.IMPORTED) == []


def test_one_failed_row_never_aborts_the_batch(env, monkeypatch):
    real = external_routes.create_route
    log_records = []

    def flaky(rt, host, *a, **kw):
        if host == "nas":
            raise external_routes.RouteConflict("host 'nas' is already an external route")
        if host == "router":
            raise RuntimeError("database is locked http://192.0.2.1:8443")
        return real(rt, host, *a, **kw)

    monkeypatch.setattr(erf, "create_route", flaky)
    monkeypatch.setattr(erf.log, "warning", lambda *a: log_records.append(a))
    res = erf.apply(env, ROUTES_FILE)
    assert res.applied == ["lab"] and res.failed == ["nas", "router"]
    got = statuses(res.rows)
    assert got["nas"] == ("skip", "not imported: host 'nas' is already an external route")
    assert got["router"] == ("skip", "not imported (RuntimeError)")
    assert len(env.triggers) == 1
    assert res.counts["failed"] == 2 and res.counts["skip"] == 2 and res.counts["create"] == 1
    assert "192.0.2" not in repr(log_records)
    [(_, _, detail)] = activity_rows(env, erf.IMPORTED)
    assert json.loads(detail)["failed"] == ["nas", "router"] and "192.0.2" not in detail


def test_apply_refuses_a_bad_file_and_writes_nothing(env):
    with pytest.raises(RoutesFileError):
        erf.apply(env, "[http]\n")
    with pytest.raises(ValueError, match="actor"):
        erf.apply(env, ROUTES_FILE, actor="admin")
    with pytest.raises(ValueError, match="on_existing"):
        erf.apply(env, ROUTES_FILE, on_existing="replace")
    assert list_routes(env.db) == [] and activity_rows(env) == [] and env.triggers == []


# -- export -----------------------------------------------------------------------------------------


def test_export_is_sorted_deterministic_and_round_trips_unchanged(env):
    create_route(env, "zeta", "https://[2001:db8::5]:8006", tls_verify=False, trigger=False)
    create_route(env, "alpha", "http://192.0.2.5:5000", auth="none", enabled=False, trigger=False)
    create_route(env, "mid", "http://nas.example.com", source="migrate", auth="none", trigger=False)
    text = erf.export(env)
    assert text == erf.export(env)
    doc = yaml.safe_load(text)
    assert doc["version"] == 1 and [r["host"] for r in doc["routes"]] == ["alpha", "mid", "zeta"]
    assert doc["routes"][0] == {"host": "alpha", "backend_url": "http://192.0.2.5:5000", "tls_verify": True,
                                "auth": "none", "enabled": False}  # fmt: skip
    rows = plan(env, parse(text, DOMAIN), "update")
    assert {r.status for r in rows} == {"unchanged"} and len(rows) == 3
    res = erf.apply(env, text, None, "update")
    assert res.applied == [] and env.triggers == []


def test_export_of_nothing_imports_as_nothing(env):
    text = erf.export(env)
    assert yaml.safe_load(text) == {"version": 1, "routes": []}
    assert parse(text, DOMAIN) == []


@pytest.mark.parametrize("where", ["rule", "url", "stackhull host", "stackhull url"])
def test_a_huge_env_template_name_is_clipped_in_the_reason(where):
    name = "N" * (200 * 1024)
    tmpl = '{{ env "' + name + '" }}'
    if where.startswith("stackhull"):
        row = {"host": f"x{tmpl}", "backend_url": "http://192.0.2.5"} if where.endswith("host") else \
              {"host": "nas", "backend_url": f"http://{tmpl}"}
        text = yaml.safe_dump({"version": 1, "routes": [row]}, width=10**9)
    else:
        rule, url = ("Host(`a." + tmpl + "`)", "http://192.0.2.5") if where == "rule" else ("Host(`nas`)", f"http://{tmpl}")
        text = yaml.safe_dump({"http": {"routers": {"r": {"rule": rule, "service": "s"}},
                                        "services": {"s": {"loadBalancer": {"servers": [{"url": url}]}}}}}, width=10**9)
    [c] = parse(text, DOMAIN)
    assert c.reason.startswith("uses the env template " + "N" * erf.ENV_NAME_SHOWN + "\u2026,")
    assert len(c.reason) < 300


def test_a_lone_surrogate_is_refused_as_text_not_raised():
    with pytest.raises(RoutesFileError, match="not valid"):
        parse("version: 1\nroutes:\n- host: a\ud800\n", DOMAIN)
