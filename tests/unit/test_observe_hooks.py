"""The Grafana and Alloy link hooks, driven by fakes: the files they write and the restarts they ask for."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import yaml

from stackhull.apps.alloy import hooks as alloy
from stackhull.apps.grafana import hooks as grafana
from stackhull.lifecycle.hooks import LinkFailed
from stackhull.links import observe as obs


class Files:
    def __init__(self, disk=None):
        self.disk = dict(disk or {})  # (root, rel) -> text
        self.secret = {}

    def write(self, root, rel, text, secret=False):
        changed = self.disk.get((root, rel)) != text
        self.disk[(root, rel)] = text
        self.secret[rel] = secret
        return changed

    def read(self, root, rel):
        return self.disk.get((root, rel))

    def remove(self, root, rel):
        return self.disk.pop((root, rel), None) is not None


class Docker:
    def __init__(self, running=True):
        self.running = running
        self.restarted = []

    def containers(self):
        return ["c1"]

    def inspect(self, name):
        return {"State": {"Running": self.running}}

    def restart(self, name):
        self.restarted.append(name)


def make_ctx(running=True, disk=None):
    return SimpleNamespace(files=Files(disk), docker=Docker(running))


class Secret:
    def __init__(self, v):
        self.v = v

    def reveal(self):
        return self.v


def provider(pid="prometheus", *, port=9090, secrets=None, provides=None, alias=None, url=None):
    def secret(name):
        if name not in (secrets or {}):
            raise KeyError(name)
        return Secret(secrets[name])

    return SimpleNamespace(id=pid, name=pid.title(), port=port, alias=alias or pid, secret=secret, provides=provides,
                           url=url or f"http://{pid}:{port}")


def auth(header="Authorization", secret="token", scheme="Bearer", value=None):
    return SimpleNamespace(header=header, secret=secret, scheme=scheme, value=value)


def entry(port=None, path=None, a=None):
    return SimpleNamespace(port=port, path=path, auth=a)


# ---------------------------------------------------------------- grafana datasources


def test_a_metrics_store_link_writes_a_default_datasource_and_returns_its_ref():
    ctx = make_ctx()
    (ref,) = grafana.link_metrics_store(ctx, provider())
    doc = yaml.safe_load(ctx.files.disk[("stack", obs.datasource_file("prometheus"))])
    (ds,) = doc["datasources"]
    assert (ds["type"], ds["isDefault"], ds["url"]) == ("prometheus", True, "http://prometheus:9090")
    assert (ref.kind, ref.name) == ("datasource", "Prometheus")
    assert ctx.files.secret[obs.datasource_file("prometheus")] is False  # no login: no secret mode


def test_the_bundled_prometheus_login_goes_into_a_secret_mode_file():
    ctx = make_ctx()
    p = provider(secrets={obs.PROMETHEUS_SECRET: "pw-1"})
    grafana.link_metrics_store(ctx, p)
    rel = obs.datasource_file("prometheus")
    assert ctx.files.secret[rel] is True and "pw-1" in ctx.files.disk[("stack", rel)]


def test_a_third_party_store_never_gets_the_bundled_login():
    p = provider("victoria", secrets={obs.PROMETHEUS_SECRET: "pw"})
    assert grafana._prometheus_login(p) is None
    assert grafana._loki_login(provider("loki", secrets={})) is None  # the bundled one before its login exists


def test_a_log_store_datasource_is_loki_and_never_the_default():
    ctx = make_ctx()
    grafana.link_log_store(ctx, provider("loki", port=3100, secrets={obs.LOKI_SECRET: "pw-2"}))
    (ds,) = yaml.safe_load(ctx.files.disk[("stack", obs.datasource_file("loki"))])["datasources"]
    assert (ds["type"], ds["isDefault"]) == ("loki", False)


def test_a_store_without_a_port_is_refused():
    with pytest.raises(LinkFailed, match="no port"):
        grafana.link_metrics_store(make_ctx(), provider(port=None))


def test_a_login_a_header_cannot_carry_is_refused_without_writing():
    ctx = make_ctx()
    with pytest.raises(LinkFailed, match="cannot be sent"):
        grafana.link_metrics_store(ctx, provider(secrets={obs.PROMETHEUS_SECRET: "has space"}))
    assert not ctx.files.disk


def test_an_unlink_leaves_a_delete_file_and_restarts_only_a_running_grafana():
    ctx = make_ctx()
    grafana.link_log_store(ctx, provider("loki", port=3100))
    grafana.unlink_log_store(ctx, provider("loki", port=3100))
    text = ctx.files.disk[("stack", obs.datasource_file("loki"))]
    assert "deleteDatasources" in text and "datasources:" not in text.replace("deleteDatasources:", "")
    assert ctx.docker.restarted == ["c1"]
    grafana.unlink_metrics_store(ctx, provider())
    assert ctx.docker.restarted == ["c1", "c1"]
    again = make_ctx(running=False)
    grafana.unlink_metrics_store(again, provider())
    assert again.docker.restarted == []  # a stopped one reads the file at its next start
    grafana.unlink_metrics_store(again, provider())  # unchanged file: nothing to restart
    assert again.docker.restarted == []


# ---------------------------------------------------------------- grafana contact point


def _contact(ctx):
    return yaml.safe_load(ctx.files.disk[("stack", obs.contact_point_file("ntfy"))])


def test_an_alert_sink_becomes_a_secret_webhook_contact_point_with_its_credential():
    ctx = make_ctx()
    sink = provider("ntfy", port=80, secrets={"token": "tk_abc"},
                    provides=entry(port=8080, path="/base/", a=auth()))
    (ref,) = grafana.link_alert_sink(ctx, sink)
    text = ctx.files.disk[("stack", obs.contact_point_file("ntfy"))]
    assert "http://ntfy:8080/base/" in text and "tk_abc" in text and "Bearer" in text
    assert ctx.files.secret[obs.contact_point_file("ntfy")] is True
    assert ref.kind == "contact-point" and _contact(ctx)


def test_an_alert_sink_without_auth_uses_the_providers_port():
    ctx = make_ctx()
    grafana.link_alert_sink(ctx, provider("ntfy", port=2586, provides=entry()))
    assert "http://ntfy:2586/" in ctx.files.disk[("stack", obs.contact_point_file("ntfy"))]
    grafana.link_alert_sink(make_ctx(), provider("ntfy", port=2586, provides=None))


@pytest.mark.parametrize(("sink", "message"), [
    (provider("ntfy", port=None, provides=entry()), "no port"),
    (provider("ntfy", provides=entry(a=auth(header="X-Key"))), "X-Key header"),
    (provider("ntfy", provides=entry(a=auth())), "no token yet"),
    (provider("ntfy", secrets={"token": "t"}, provides=entry(a=auth(value="raw"))), "own header value"),
    (provider("ntfy", secrets={"token": "t"}, provides=entry(a=auth(scheme=None))), "without a scheme"),
    (provider("ntfy", alias="Bad Host", provides=entry()), "not a host name"),
])
def test_an_unusable_alert_sink_is_refused_and_writes_nothing(sink, message):
    ctx = make_ctx()
    with pytest.raises(LinkFailed, match=message):
        grafana.link_alert_sink(ctx, sink)
    assert not ctx.files.disk


def test_unlinking_the_alert_sink_deletes_the_contact_point_and_restarts():
    ctx = make_ctx()
    grafana.link_alert_sink(ctx, provider("ntfy", port=80, provides=entry()))
    grafana.unlink_alert_sink(ctx, provider("ntfy", port=80))
    assert "deleteContactPoints" in ctx.files.disk[("stack", obs.contact_point_file("ntfy"))]
    assert ctx.docker.restarted == ["c1"]


# ---------------------------------------------------------------- alloy


def _cfg(ctx):
    return ctx.files.disk[("stack", obs.ALLOY_FILE)]


def test_a_log_store_link_writes_the_pipeline_pushing_to_the_store():
    ctx = make_ctx()
    (ref,) = alloy.link_log_store(ctx, provider("victoria", port=3100, provides=entry(path="/x")))
    assert "http://victoria:3100/x" + obs.LOKI_PUSH_PATH in _cfg(ctx)
    assert ref.kind == "config" and ref.name.endswith(obs.LOKI_PUSH_PATH)
    assert ("stack", obs.LOKI_CRED_FILE) not in ctx.files.disk


def test_the_bundled_loki_password_goes_to_a_secret_file_never_the_config():
    ctx = make_ctx()
    alloy.link_log_store(ctx, provider(obs.LOKI_APP, port=3100, secrets={obs.LOKI_SECRET: "lokipw"}))
    assert ctx.files.disk[("stack", obs.LOKI_CRED_FILE)] == "lokipw"
    assert ctx.files.secret[obs.LOKI_CRED_FILE] is True
    assert "lokipw" not in _cfg(ctx) and obs.alloy_login(_cfg(ctx))


def test_a_loki_before_its_login_removes_a_stale_credential_file():
    ctx = make_ctx(disk={("stack", obs.LOKI_CRED_FILE): "old"})
    alloy.link_log_store(ctx, provider(obs.LOKI_APP, port=3100, secrets={}))
    assert ("stack", obs.LOKI_CRED_FILE) not in ctx.files.disk and not obs.alloy_login(_cfg(ctx))


def test_a_password_a_header_cannot_carry_is_refused_before_any_write():
    ctx = make_ctx()
    with pytest.raises(LinkFailed, match="cannot be sent"):
        alloy.link_log_store(ctx, provider(obs.LOKI_APP, port=3100, secrets={obs.LOKI_SECRET: "a b"}))
    assert not ctx.files.disk


def test_a_provide_with_auth_is_refused_and_the_pipeline_is_switched_off_with_a_restart():
    ctx = make_ctx()
    alloy.link_log_store(ctx, provider("victoria", port=3100, provides=entry()))
    ctx.files.disk[("stack", obs.LOKI_CRED_FILE)] = "x"
    with pytest.raises(LinkFailed, match="not supported"):
        alloy.link_log_store(ctx, provider("victoria", port=3100, provides=entry(a=auth())))
    assert _cfg(ctx) == obs.alloy_config(None) and ("stack", obs.LOKI_CRED_FILE) not in ctx.files.disk
    assert ctx.docker.restarted == ["c1"]


@pytest.mark.parametrize(("p", "message"), [
    (provider("victoria", port=None), "no port"),
    (provider("victoria", port=3100, alias="Bad Host"), "not a host name"),
])
def test_an_unreachable_log_store_is_refused(p, message):
    with pytest.raises(LinkFailed, match=message):
        alloy.link_log_store(make_ctx(), p)


def test_the_hub_section_on_disk_survives_a_link_and_an_unlink():
    ctx = make_ctx()
    hub = "loki.write \"hub\" {\n}\n"
    ctx.files.disk[("stack", obs.ALLOY_FILE)] = obs.alloy_config(None, hub)
    assert alloy._push(ctx) == hub
    alloy.link_log_store(ctx, provider("victoria", port=3100))
    assert hub in _cfg(ctx)
    alloy.unlink_log_store(ctx, provider("victoria", port=3100))
    assert _cfg(ctx) == obs.alloy_config(None, hub)
    assert ctx.docker.restarted == ["c1"]


def test_a_foreign_config_has_no_hub_section_and_an_unchanged_unlink_does_not_restart():
    ctx = make_ctx(disk={("stack", obs.ALLOY_FILE): "hand written"})
    assert alloy._push(ctx) is None
    alloy.unlink_log_store(ctx, provider("victoria"))
    ctx.docker.restarted.clear()
    alloy.unlink_log_store(ctx, provider("victoria"))
    assert ctx.docker.restarted == []
