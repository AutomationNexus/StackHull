"""Prometheus' own login: StackHull generates it, renders only its hash for Prometheus, and every client sends it."""

from __future__ import annotations

import json

import base64
from types import SimpleNamespace

import bcrypt
import pytest
import yaml

from stackhull.apps.grafana import hooks as grafana_hooks
from stackhull.apps.registry import Registry
from stackhull.core import observe_checks as checks
from stackhull.core.db import now_iso
from stackhull.core.secrets import SecretNotFound
from stackhull.lifecycle import records
from stackhull.lifecycle.redeploy import _seed_new_secrets
from stackhull.links import homepage
from stackhull.links import observe as obs
from stackhull.observe import prometheus_login, retention, sinks
from stackhull.render.compose import secret_function
from stackhull.render.files import load_templates, observe_context, render_files
from stackhull.render.stack import ensure_derived

SECRET = f"prometheus.{prometheus_login.SECRET}"
BUNDLED = Registry.load()


def _render(rt):
    m = BUNDLED.get("prometheus")
    ensure_derived(m, rt.secrets)
    resolve = secret_function(m, lambda n: rt.secrets.get(f"prometheus.{n}").reveal())
    return render_files(load_templates("prometheus"), {"app": {"id": "prometheus"}, "observe": observe_context(15, 14)}, resolve)


def test_the_web_config_holds_a_hash_of_the_stored_password_and_never_the_password(cli):
    rt = cli.build()
    password = rt.secrets.generate(SECRET, kind="password", owner_app="prometheus").reveal()
    files = _render(rt)
    web = files["web.yml"].decode()
    assert password not in web
    digest = yaml.safe_load(web)["basic_auth_users"][prometheus_login.USER]
    assert bcrypt.checkpw(password.encode(), digest.encode())
    # the self-scrape names its password file by path; the file holds the password alone
    assert files["web.cred"].decode() == password
    job = yaml.safe_load(files["prometheus.yml"].decode())["scrape_configs"][0]
    assert job["basic_auth"] == {"username": prometheus_login.USER, "password_file": "/etc/prometheus/web.cred"}
    assert password not in files["prometheus.yml"].decode()


def test_the_manifest_starts_prometheus_with_its_login_and_the_probe_sends_it(cli):
    m = BUNDLED.get("prometheus")
    main = next(c for c in m.model_dump()["containers"] if c.get("name", "main") == "main") if isinstance(
        m.model_dump()["containers"], list) else m.model_dump()["containers"]["main"]
    assert "--web.config.file=/etc/prometheus/web.yml" in main["command"]
    assert tuple(m.health.http.expect) == (200,) and m.health.http.auth.secret == "web_password"
    specs = {s.name: s for s in m.secrets}
    assert specs["web_password"].harvest == "preseed" and specs["web_password_hash"].from_ == "web_password"


def test_retention_still_renders_prometheus_yml_alone():
    assert "time: 30d" in retention.prometheus_config(30)


def _capture(monkeypatch, status=204):
    sent = []
    monkeypatch.setattr(sinks, "missing", lambda _rt: [])
    monkeypatch.setattr(sinks, "_resolve", lambda _rt, _app: "http://10.0.0.9:9090")
    monkeypatch.setattr(sinks, "_send", lambda url, headers, body, timeout: sent.append(headers) or status)
    sinks.forget_addresses()
    return sent


def test_the_ingest_sink_sends_the_login_and_no_error_carries_it(papi, monkeypatch):
    rt = papi.rt
    sent = _capture(monkeypatch)
    sinks.forward_metrics(rt, b"x")
    assert "Authorization" not in sent[0]  # a Prometheus rendered before the login asks for none
    password = rt.secrets.generate(SECRET, kind="password", owner_app="prometheus").reveal()
    sinks.forward_metrics(rt, b"x")
    want = base64.b64encode(f"{prometheus_login.USER}:{password}".encode()).decode()
    assert sent[1]["Authorization"] == f"Basic {want}"
    sent = _capture(monkeypatch, status=401)
    with pytest.raises(sinks.SinkFailed) as info:
        sinks.forward_metrics(rt, b"x")
    assert password not in str(info.value) and want not in str(info.value)
    assert "Authorization" not in sinks.METRICS_HEADERS  # the shared constant is never changed


def _provider(secret=None, pid="prometheus"):
    def reveal(name):
        if secret is None or name != prometheus_login.SECRET:
            raise SecretNotFound(name)  # what ProviderView.secret raises
        return SimpleNamespace(reveal=lambda: secret)

    return SimpleNamespace(id=pid, name="Prometheus", port=9090, url="http://prometheus:9090", secret=reveal)


def test_the_grafana_datasource_logs_in_with_secure_json_data():
    assert grafana_hooks._prometheus_login(_provider()) is None
    assert grafana_hooks._prometheus_login(_provider("pw", pid="other")) is None
    login = grafana_hooks._prometheus_login(_provider("s3cret-Value"))
    assert login == (prometheus_login.USER, "s3cret-Value")
    entry = yaml.safe_load(obs.datasource("prometheus", "Prometheus", "prometheus", "http://prometheus:9090",
                                          default=True, basic_auth=login))["datasources"][0]  # fmt: skip
    assert entry["basicAuth"] is True and entry["basicAuthUser"] == prometheus_login.USER
    assert entry["secureJsonData"] == {"basicAuthPassword": "s3cret-Value"}
    with pytest.raises(ValueError) as info:
        obs.datasource("p", "P", "prometheus", "http://p:9090", default=True, basic_auth=("u", "has space"))
    assert "has space" not in str(info.value)


def test_the_homepage_widget_sends_the_login():
    ctx = SimpleNamespace(progress=lambda _m: None)
    w = homepage.widget(ctx, _provider("pw-1"))
    assert w == {"type": "prometheus", "url": "http://prometheus:9090", "password": "pw-1",
                 "username": prometheus_login.USER}  # fmt: skip


def test_a_redeploy_of_an_install_that_predates_the_login_generates_it(cli):
    rt = cli.build()
    logs = []
    runtime = SimpleNamespace(registry=BUNDLED, secrets=rt.secrets, db=rt.db)
    ctx = SimpleNamespace(runtime=runtime, step=lambda _s: None, log=logs.append)
    assert not rt.secrets.exists(SECRET)
    _seed_new_secrets(ctx, BUNDLED.get("prometheus"))
    password = rt.secrets.get(SECRET).reveal()
    assert password and all(password not in line for line in logs)
    _seed_new_secrets(ctx, BUNDLED.get("prometheus"))  # a stored value is never replaced
    assert rt.secrets.get(SECRET).reveal() == password


def test_a_redeploy_back_fills_only_secrets_the_manifest_marks_backfill(cli):
    """A missing preseed secret without ``backfill`` stays missing: only a marked one is generated."""
    rt = cli.build()
    app = next(m for m in BUNDLED.all() if m.id != "prometheus"
               and any(s.harvest == "preseed" and not s.backfill for s in m.secrets))  # fmt: skip
    runtime = SimpleNamespace(registry=BUNDLED, secrets=rt.secrets, db=rt.db)
    ctx = SimpleNamespace(runtime=runtime, step=lambda _s: None, log=lambda _l: None)
    _seed_new_secrets(ctx, app)
    assert not [s.name for s in app.secrets if rt.secrets.exists(f"{app.id}.{s.name}")]


def test_the_seed_uses_the_manifest_being_rendered_not_the_registry_one(cli, monkeypatch):
    """An update renders the new generation: a back-fill secret only it declares is generated."""
    from stackhull.apps.manifest import SecretSpec

    rt = cli.build()
    base = BUNDLED.get("prometheus")
    extra = SecretSpec.model_validate({"name": "extra_key", "kind": "password", "harvest": "preseed", "backfill": True})
    m = base.model_copy(update={"secrets": (*base.secrets, extra)})
    runtime = SimpleNamespace(registry=BUNDLED, secrets=rt.secrets, db=rt.db)
    monkeypatch.setattr(prometheus_login, "request_edge", lambda _rt: None)
    _seed_new_secrets(SimpleNamespace(runtime=runtime, step=lambda _s: None, log=lambda _l: None), m)
    assert rt.secrets.exists("prometheus.extra_key") and rt.secrets.exists(SECRET)


def test_an_update_seeds_a_back_fill_secret_from_the_new_generations_manifest(cli, monkeypatch):
    """The shared render step (redeploy, update, create, rotation, cutover) seeds from the manifest it renders.

    The registry still holds the installed generation; the update renders a new one that declares an extra
    back-fill secret: that secret is generated before the render reads it, and nothing else is touched.
    """
    from stackhull.apps.manifest import SecretSpec
    from stackhull.lifecycle import redeploy

    class Rendering(Exception):
        pass

    def stop_at_the_render(*_a, **_k):
        raise Rendering

    rt = cli.build()
    installed = BUNDLED.get("prometheus")
    extra = SecretSpec.model_validate({"name": "new_gen_key", "kind": "password", "harvest": "preseed", "backfill": True})
    new_gen = installed.model_copy(update={"secrets": (*installed.secrets, extra)})
    monkeypatch.setattr(prometheus_login, "request_edge", lambda _rt: None)
    monkeypatch.setattr(redeploy, "write_docker_config", stop_at_the_render)  # the step right after the seed
    runtime = SimpleNamespace(settings=None, registry=BUNDLED, secrets=rt.secrets, db=rt.db, paths=None)
    ctx = SimpleNamespace(runtime=runtime, step=lambda _s: None, log=lambda _l: None)
    assert not rt.secrets.exists("prometheus.new_gen_key")
    with pytest.raises(Rendering):
        redeploy._prepare(ctx, new_gen, SimpleNamespace(options={}), None, SimpleNamespace(attachments=()))
    assert rt.secrets.exists("prometheus.new_gen_key")  # from the new generation, not the registry's manifest
    assert "new_gen_key" not in {s.name for s in BUNDLED.get("prometheus").secrets}

@pytest.mark.parametrize("spec", [
    {"name": "x", "kind": "password", "harvest": "readback", "backfill": True},
    {"name": "x", "kind": "password", "harvest": "none", "backfill": True},
    {"name": "x", "kind": "password", "harvest": "preseed", "one_shot": True, "backfill": True},
])
def test_the_manifest_refuses_backfill_on_a_secret_stackhull_does_not_own(spec):
    from pydantic import ValidationError

    from stackhull.apps.manifest import SecretSpec

    with pytest.raises(ValidationError, match="backfill"):
        SecretSpec.model_validate(spec)


def test_doctor_warns_when_the_hub_prometheus_was_rendered_without_its_login(cli):
    rt = cli.build()
    rt.store.update("federation", {"role": "hub"}, actor="operator")
    for app in ("prometheus", "loki"):
        records.upsert_app(rt.db, app, options={}, exposure="internal", auth_mode="sso")
        records.mark_installed(rt.db, app, 1)
    stack = rt.paths.stacks / "prometheus"
    stack.mkdir(parents=True, exist_ok=True)
    ctx = SimpleNamespace(settings=rt.settings, db=rt.db, secrets=rt.secrets, paths=rt.paths)
    (stack / "compose.yml").write_text(f"command: [{checks.RECEIVER_FLAG}]\n", encoding="utf-8")
    r = checks.check_ingest(ctx)
    assert r.status == "warn" and r.data["login"] is False and "hull redeploy prometheus" in r.hint
    (stack / "compose.yml").write_text(
        f"command: [{checks.RECEIVER_FLAG}, {checks.WEB_CONFIG_FLAG}/etc/prometheus/web.yml]\n", encoding="utf-8")
    assert checks.check_ingest(ctx).status == "ok"


def test_doctor_warns_on_a_non_hub_host_whose_prometheus_was_rendered_without_its_login(cli):
    rt = cli.build()
    records.upsert_app(rt.db, "prometheus", options={}, exposure="internal", auth_mode="sso")
    records.mark_installed(rt.db, "prometheus", 1)
    ctx = SimpleNamespace(db=rt.db, paths=rt.paths, settings=rt.settings, store=rt.store)
    stack = rt.paths.stacks / "prometheus"
    stack.mkdir(parents=True, exist_ok=True)
    (stack / "compose.yml").write_text("command: [--config.file=/etc/prometheus/prometheus.yml]\n", encoding="utf-8")
    result = checks.check_ingest(ctx)
    assert result is not None and result.status == "warn" and result.data == {"login": False}
    (stack / "compose.yml").write_text("command: [--web.config.file=/etc/prometheus/web.yml]\n", encoding="utf-8")
    assert checks.check_ingest(ctx) is None


def test_the_upgrade_queues_one_redeploy_for_a_prometheus_without_its_login(cli):
    rt = cli.build()
    records.upsert_app(rt.db, "prometheus", options={}, exposure="internal", auth_mode="sso")
    records.mark_installed(rt.db, "prometheus", 1)
    stack = rt.paths.stacks / "prometheus"
    stack.mkdir(parents=True, exist_ok=True)
    (stack / "compose.yml").write_text("services: {}\n", encoding="utf-8")
    records.set_desired_state(rt.db, "prometheus", "running")
    queued = []
    fake = SimpleNamespace(db=rt.db, paths=rt.paths,
                           runner=SimpleNamespace(submit=lambda kind, p, **kw: queued.append((kind, p))))  # fmt: skip
    prometheus_login.ensure_on_upgrade(fake)
    assert queued == [("app.redeploy", {"app": "prometheus", "origin": prometheus_login.ORIGIN})]
    (stack / "compose.yml").write_text("command: [--web.config.file=/etc/prometheus/web.yml]\n", encoding="utf-8")
    prometheus_login.ensure_on_upgrade(fake)
    assert len(queued) == 1  # rendered with its login: nothing more


def _without_login(rt, desired="running"):
    records.upsert_app(rt.db, "prometheus", options={}, exposure="internal", auth_mode="sso")
    records.mark_installed(rt.db, "prometheus", 1)
    records.set_desired_state(rt.db, "prometheus", desired)
    stack = rt.paths.stacks / "prometheus"
    stack.mkdir(parents=True, exist_ok=True)
    (stack / "compose.yml").write_text("services: {}\n", encoding="utf-8")
    queued = []
    fake = SimpleNamespace(db=rt.db, paths=rt.paths,
                           runner=SimpleNamespace(submit=lambda kind, p, **kw: queued.append(kind)))  # fmt: skip
    return fake, queued


def _job(rt, status, finished_at, params=None):
    params = json.dumps({"app": "prometheus", "origin": prometheus_login.ORIGIN} if params is None else params)
    rt.db.connection().execute(
        "INSERT INTO jobs (kind, app_id, status, created_at, finished_at, actor, log_path, params_json) "
        "VALUES ('app.redeploy', 'prometheus', ?, ?, ?, 'system', 'jobs/x.log', ?)",
        (status, finished_at, finished_at, params))  # fmt: skip
    rt.db.connection().commit()


@pytest.mark.parametrize("params", [{"app": "prometheus"}, {"app": "prometheus", "origin": "operator"}])
def test_a_failed_redeploy_the_hook_did_not_queue_does_not_hold_it_back(cli, params):
    rt = cli.build()
    fake, queued = _without_login(rt)
    _job(rt, "failed", now_iso(), params)
    prometheus_login.ensure_on_upgrade(fake)
    assert queued == ["app.redeploy"]


def test_a_pending_redeploy_from_anyone_holds_the_hook_back(cli):
    rt = cli.build()
    fake, queued = _without_login(rt)
    _job(rt, "queued", now_iso(), {"app": "prometheus"})
    prometheus_login.ensure_on_upgrade(fake)
    assert queued == []


def test_the_upgrade_never_starts_a_prometheus_the_operator_stopped(cli):
    """A redeploy brings the app up and records ``running``: a stopped one keeps its render; the doctor warns."""
    rt = cli.build()
    fake, queued = _without_login(rt, desired="stopped")
    prometheus_login.ensure_on_upgrade(fake)
    assert queued == []
    row = rt.db.connection().execute("SELECT desired_state FROM apps WHERE id = 'prometheus'").fetchone()
    assert row["desired_state"] == "stopped"


@pytest.mark.parametrize("status", ["queued", "running", "failed"])
def test_the_upgrade_does_not_ask_again_while_a_redeploy_is_pending_or_failed_recently(cli, status):
    rt = cli.build()
    fake, queued = _without_login(rt)
    _job(rt, status, now_iso())
    prometheus_login.ensure_on_upgrade(fake)
    assert queued == []


def test_the_upgrade_asks_again_once_a_failure_is_old(cli):
    rt = cli.build()
    fake, queued = _without_login(rt)
    _job(rt, "failed", "2020-01-01T00:00:00Z")
    prometheus_login.ensure_on_upgrade(fake)
    assert queued == ["app.redeploy"]


def test_only_a_rotation_of_the_login_re_renders_the_edge(monkeypatch):
    asked = []
    monkeypatch.setattr(prometheus_login, "request_edge", lambda rt: asked.append(rt))
    prometheus_login.after_rotation("rt", "prometheus", "web_password")
    prometheus_login.after_rotation("rt", "prometheus", "other")
    prometheus_login.after_rotation("rt", "grafana", "web_password")
    assert asked == ["rt"]


def test_the_edge_logins_follow_the_store(cli):
    rt = cli.build()
    assert prometheus_login.edge_logins(rt.secrets) == {}
    password = rt.secrets.generate(SECRET, kind="password", owner_app="prometheus").reveal()
    want = "Basic " + base64.b64encode(f"stackhull:{password}".encode()).decode()
    assert prometheus_login.edge_logins(rt.secrets) == {"prometheus": want}


def test_the_edge_sends_the_login_behind_the_sign_in_only():
    from stackhull.render.traefik import AppEdge, EdgeRenderError, render_edge
    from stackhull.core.settings import Settings

    settings = Settings.model_validate({"network": {"v4_subnet": "172.30.0.0/24", "v4_gateway": "172.30.0.1",
                                                    "v6_subnet": "2001:db8:30::/64", "v6_gateway": "2001:db8:30::1"},
                                        "edge": {"domain": "example.com"}})  # fmt: skip
    m = BUNDLED.get("prometheus")
    login = "Basic c3RhY2todWxsOnMzY3JldA=="
    doc = yaml.safe_load(render_edge(settings, [AppEdge(m, "domain", "sso")], ("172.30.0.1", 8800),
                                     logins={"prometheus": login}).files["dynamic/prometheus.yml"])  # fmt: skip
    routers = doc["http"]["routers"]
    assert routers["app-prometheus"]["middlewares"][-1] == "app-prometheus-login@file"
    assert doc["http"]["middlewares"]["app-prometheus-login"]["headers"]["customRequestHeaders"] == {"Authorization": login}
    blocked = routers["app-prometheus-blocked"]  # the receiver stays unreachable, and wins over the login router
    assert blocked["service"] == "noop@internal" and blocked["priority"] > routers["app-prometheus"]["priority"]
    assert "app-prometheus-login@file" not in blocked["middlewares"]
    without = render_edge(settings, [AppEdge(m, "domain", "sso")], ("172.30.0.1", 8800)).files["dynamic/prometheus.yml"]
    assert b"Authorization" not in without and b"login" not in without  # no login yet: no header
    secret = "s3cret\r\nX-Evil: 1"
    with pytest.raises(EdgeRenderError) as err:
        render_edge(settings, [AppEdge(m, "domain", "sso")], ("172.30.0.1", 8800), logins={"prometheus": secret})
    assert "s3cret" not in str(err.value) and "prometheus" in str(err.value)


def test_an_unreadable_store_renders_the_edge_without_the_login(caplog):
    from stackhull.render.traefik import _app_file

    class Broken:
        def get(self, _name):
            raise OSError("disk gone: s3cret-in-message")

    assert prometheus_login.edge_logins(Broken()) == {}
    assert "could not be read (OSError)" in caplog.text and "s3cret" not in caplog.text
    edge = SimpleNamespace(manifest=BUNDLED.get("prometheus"), auth_mode="sso", extra_hosts=())
    rendered = _app_file(edge, "example.com", prometheus_login.edge_logins(Broken()).get("prometheus"))
    assert "Authorization" not in str(rendered) and "app-prometheus-login" not in str(rendered)


def test_an_unreadable_compose_file_is_unknown_on_a_hub_and_elsewhere(cli, monkeypatch):
    rt = cli.build()
    records.upsert_app(rt.db, "prometheus", options={}, exposure="internal", auth_mode="sso")
    records.mark_installed(rt.db, "prometheus", 1)
    ctx = SimpleNamespace(db=rt.db, paths=rt.paths, settings=rt.settings, store=rt.store, secrets=rt.secrets)
    assert checks._web_config_rendered(ctx) is None  # no compose file: nothing to judge
    assert checks.check_ingest(ctx) is None  # not a hub: no warning


def test_an_app_mode_route_never_carries_the_login():
    """``mode="app"`` sits behind the app's own login, not StackHull's sign-in: the header is never added."""
    from stackhull.render.traefik import _app_file

    m = BUNDLED.get("prometheus")
    m = m.model_copy(update={"auth": m.auth.model_copy(update={"allowed": ("sso", "app")})})
    login = prometheus_login.header("pw-never-sent")
    app_mode = _app_file(SimpleNamespace(manifest=m, auth_mode="app", extra_hosts=()), "example.com", login)
    text = str(app_mode)
    assert "Authorization" not in text and "-login" not in text and "pw-never-sent" not in text
    sso = str(_app_file(SimpleNamespace(manifest=m, auth_mode="sso", extra_hosts=()), "example.com", login))
    assert "Authorization" in sso and "app-prometheus-login@file" in sso  # the same call adds it behind the sign-in


def _with_probe_secret(m, secret, *, sidecar=None):
    data = m.model_dump(mode="json", by_alias=True, exclude_unset=True)
    http = (data["sidecars"][sidecar] if sidecar else data)["health"]["http"]
    http["auth"] = {"user": "stackhull", "secret": secret}
    return data


def test_the_manifest_refuses_a_probe_login_from_an_unknown_secret():
    from pydantic import ValidationError

    from stackhull.apps.manifest import AppManifest

    m = BUNDLED.get("prometheus")
    assert AppManifest.model_validate(_with_probe_secret(m, "web_password")).health.http.auth.secret == "web_password"
    with pytest.raises(ValidationError, match=r"health\.http\.auth\.secret: unknown secret"):
        AppManifest.model_validate(_with_probe_secret(m, "no_such_secret"))


def test_the_manifest_refuses_a_sidecar_probe_login_from_an_unknown_secret():
    from pydantic import ValidationError

    from stackhull.apps.manifest import AppManifest

    m, key = next((m, k) for m in BUNDLED.all() for k, v in m.sidecars.items()
                  if v.health is not None and v.health.http is not None)  # fmt: skip
    with pytest.raises(ValidationError, match=rf"sidecars\.{key}\.health\.http\.auth\.secret: unknown secret"):
        AppManifest.model_validate(_with_probe_secret(m, "no_such_secret", sidecar=key))
