"""WP-34a2: ``secret.rotate`` / ``secret.reharvest`` (pending value, restore on a failed gate, derived, cancel)."""

from __future__ import annotations

import hashlib

import pytest
from _lifecycle_helpers import StubCtx, serve

from stackhull.core.jobs import JobCancelled
from stackhull.core.secrets import api_key_conforms
from stackhull.lifecycle import records, rotate, stackfiles
from stackhull.lifecycle.hookctx import HookResult
from stackhull.lifecycle.install import install_app
from stackhull.lifecycle.redeploy import LifecycleError

SECRETS = [
    {"name": "pw", "kind": "password", "harvest": "preseed", "env": "APP_PW"},
    {"name": "pw_hash", "kind": "derived", "from": "pw", "algo": "bcrypt"},
    {"name": "fixed", "kind": "password", "harvest": "preseed", "rotatable": False},
    {"name": "made", "kind": "api_key", "harvest": "readback"},
]

# WP-274: an app whose API key feeds an exporter sidecar (the exportarr shape) and whose WebUI password does too.
EXPORTED = """
id: exported
name: Exported
group: manage
manifest_version: 1
containers:
  main: { image: example.com/exported, tag: "1", runs_as: image, web_port: 28011 }
sidecars:
  exporter: { image: example.com/exported-exporter, tag: "1", runs_as: image }
own_login: true
auth: { default: sso, allowed: [sso] }
exposure: { default: lan, allowed: [lan] }
health: { http: { container: main, port: __HEALTH_PORT__, path: / }, timeout: 3 }
secrets:
  - { name: key, kind: api_key, harvest: preseed, container_env: { exporter: APIKEY }, format: api_key_alnum }
  - { name: loose, kind: api_key, harvest: preseed, container_env: { exporter: LOOSEKEY } }
  - { name: pw, kind: password, harvest: preseed, container_env: { exporter: PASSWORD } }
"""


@pytest.fixture
def server():
    srv, port = serve()
    srv.port = port
    yield srv
    srv.shutdown()


@pytest.fixture
def rt(life, server):
    runtime = life.build(web={"port": server.port, "secrets": SECRETS})
    runtime.secrets.set("web.made", "made-by-the-app", kind="api_key", owner_app="web")  # a readback secret
    install_app(StubCtx(runtime), "web")
    runtime.docker.calls.clear()
    return runtime


@pytest.fixture
def exported(life, tmp_path, server):
    """A runtime whose ``exported`` app reads its API key and password through an exporter sidecar (WP-274)."""
    root = tmp_path / "apps"
    (root / "exported").mkdir(parents=True)
    (root / "exported" / "app.yml").write_text(
        EXPORTED.replace("__HEALTH_PORT__", str(server.port)), encoding="utf-8"
    )
    runtime = life.build()
    install_app(StubCtx(runtime), "exported")
    runtime.docker.calls.clear()
    return runtime


@pytest.fixture
def hooks(monkeypatch):
    """Record each harvest-hook call as ``(stage, pending name, pending value)``."""
    seen = []

    def fake(jctx, app_id, phase, *a, mode="install", stage=None, pending=None, **k):
        seen.append((stage, *(pending or (None, None))))
        return HookResult(True, "ok")

    monkeypatch.setattr(rotate, "run_phase", fake)
    return seen


@pytest.fixture
def synced(monkeypatch):
    from stackhull.links import reconcile

    calls = []
    monkeypatch.setattr(reconcile, "on_secret_rotated", lambda rt, app, name: calls.append((app, name)))
    return calls


def value(rt, name="web.pw"):
    return rt.secrets.get(name).reveal()


def methods(rt):
    return [c.method for c in rt.docker.calls]


class StickyCtx(StubCtx):
    """A context like ``JobContext``: every step is a cancellation point and a set token stays set."""

    def step(self, name):
        super().step(name)
        self.check_cancel()


def env_text(rt):
    return (rt.paths.stacks / "web" / ".env").read_text()


def test_a_rotation_stops_runs_the_hook_with_the_pending_value_then_stores(rt, hooks, synced):
    old, old_hash = value(rt), value(rt, "web.pw_hash")
    before = {s.name: s for s in rt.secrets.list()}["web.pw"].rotated_at
    rotate.rotate_secret(StubCtx(rt), "web", "pw")
    new = value(rt)
    assert new != old and value(rt, "web.pw_hash") != old_hash  # the derived hash follows its source
    assert hooks == [("rotate", "pw", new)]
    assert methods(rt).index("compose_stop") < methods(rt).index("compose_up")
    assert synced == [("web", "pw")]
    assert before is None and {s.name: s for s in rt.secrets.list()}["web.pw"].rotated_at


def test_a_rotation_refreshes_the_active_baseline_without_a_new_deployment(rt, hooks, synced):
    """WP-353: the render is reused (a secret is not in the hash), so the active deployment's .env is re-harvested."""
    dep = records.active_deployment(rt.db, "web")
    count = rt.db.connection().execute("SELECT count(*) FROM deployments").fetchone()[0]
    rotate.rotate_secret(StubCtx(rt), "web", "pw")
    after = records.active_deployment(rt.db, "web")
    assert after.id == dep.id
    assert rt.db.connection().execute("SELECT count(*) FROM deployments").fetchone()[0] == count
    new_value = value(rt)
    env_on_disk = env_text(rt).encode()
    assert new_value in env_text(rt)
    rows = {r.path: r for r in records.deployment_files(rt.db, dep.id)}
    assert rows[".env"].sha256 == hashlib.sha256(env_on_disk).hexdigest()
    assert stackfiles.file_drift(rt, "web", after) == []


def test_a_failed_gate_puts_the_old_value_back_and_fails_the_job(rt, hooks, synced, monkeypatch):
    old, old_hash = value(rt), value(rt, "web.pw_hash")
    gates = []

    def gate(ctx, m):
        gates.append(1)
        if len(gates) == 1:
            raise LifecycleError("not healthy")

    monkeypatch.setattr(rotate, "health_gate", gate)
    with pytest.raises(LifecycleError, match="not healthy"):
        rotate.rotate_secret(StubCtx(rt), "web", "pw")
    assert value(rt) == old and value(rt, "web.pw_hash") == old_hash
    assert [h[0] for h in hooks] == ["rotate", "rotate"] and hooks[1][2] == old
    assert hooks[0][2] != old and len(gates) == 2 and synced == []


def test_a_reset_uses_the_operators_value_once_and_never_the_job_params(rt, hooks, synced):
    token = rotate.hold("operator-chosen-value")
    assert "operator-chosen" not in token
    rotate.rotate_secret(StubCtx(rt), "web", "pw", token)
    assert value(rt) == "operator-chosen-value" and hooks[0][2] == "operator-chosen-value"
    with pytest.raises(LifecycleError, match="lost"):
        rotate.rotate_secret(StubCtx(rt), "web", "pw", token)


def test_cancel_before_the_stop_leaves_the_app_untouched(rt, hooks):
    old = value(rt)
    ctx = StubCtx(rt)
    ctx.steps.append("go")
    ctx.cancel_on = "go"
    with pytest.raises(JobCancelled):
        rotate.rotate_secret(ctx, "web", "pw")
    assert value(rt) == old and hooks == [] and "compose_stop" not in methods(rt)


@pytest.mark.parametrize("name", ["fixed", "made", "pw_hash", "nope"])
def test_what_cannot_be_rotated_is_refused(rt, hooks, name):
    with pytest.raises(LifecycleError):
        rotate.rotate_secret(StubCtx(rt), "web", name)
    assert hooks == []


def test_a_failed_hook_with_no_old_value_just_fails(rt, monkeypatch):
    rt.secrets.delete("web.pw")
    monkeypatch.setattr(rotate, "run_phase", lambda *a, **k: HookResult(False, "failed", "boom"))
    with pytest.raises(LifecycleError, match="boom"):
        rotate.rotate_secret(StubCtx(rt), "web", "pw")
    assert not rt.secrets.exists("web.pw")


def test_reharvest_resyncs_only_when_the_value_changed(rt, synced, monkeypatch):
    rt.secrets.set("web.made", "first", kind="api_key", owner_app="web")
    nxt = ["first", "second"]

    def fake(jctx, app_id, phase, **k):
        jctx.runtime.secrets.set("web.made", nxt.pop(0), kind="api_key", owner_app="web")
        return HookResult(True, "ok")

    monkeypatch.setattr(rotate, "run_phase", fake)
    rotate.reharvest(StubCtx(rt), "web", "made")
    assert synced == []
    rotate.reharvest(StubCtx(rt), "web", "made")
    assert synced == [("web", "made")]
    with pytest.raises(LifecycleError, match="not read back"):
        rotate.reharvest(StubCtx(rt), "web", "pw")


def test_store_current_stores_and_resyncs(rt, synced):
    rotate.store_current(rt, rt.registry.get("web"), "made", "the-apps-value")
    assert value(rt, "web.made") == "the-apps-value" and synced == [("web", "made")]
    assert records.get_app(rt.db, "web").installed


@pytest.mark.parametrize(("at", "ups"), [("render", 1), ("up", 1), ("health gate", 2)])
def test_a_cancel_mid_rotation_restores_the_old_value_and_restarts_the_app(rt, hooks, synced, at, ups):
    old = value(rt)
    assert old in env_text(rt)
    ctx = StickyCtx(rt)
    ctx.cancel_on = at  # the token stays set, so the restore would be cancelled too
    with pytest.raises(JobCancelled):
        rotate.rotate_secret(ctx, "web", "pw")
    assert value(rt) == old and old in env_text(rt)  # the stack on disk reads the OLD value again
    assert methods(rt).count("compose_up") == ups and synced == []  # and the app is running again


def test_a_failed_compose_up_restores_the_old_value_and_restarts(rt, hooks, monkeypatch):
    old = value(rt)
    real, n = rt.docker.compose_up, []

    def up(*a, **k):
        n.append(1)
        if len(n) == 1:
            raise RuntimeError("port in use")
        return real(*a, **k)

    monkeypatch.setattr(rt.docker, "compose_up", up)
    with pytest.raises(Exception, match="port in use"):
        rotate.rotate_secret(StubCtx(rt), "web", "pw")
    assert len(n) == 2 and value(rt) == old and old in env_text(rt)


def test_a_restore_that_fails_says_the_app_is_stopped(rt, hooks, monkeypatch):
    def gate(ctx, m):
        raise LifecycleError("not healthy")

    monkeypatch.setattr(rotate, "health_gate", gate)
    with pytest.raises(LifecycleError, match="the app is stopped"):
        rotate.rotate_secret(StubCtx(rt), "web", "pw")


def test_a_cancel_with_no_old_value_says_the_app_is_stopped(rt, hooks):
    rt.secrets.delete("web.pw")
    ctx = StickyCtx(rt)
    ctx.cancel_on = "up"
    with pytest.raises(LifecycleError, match="the app is stopped"):
        rotate.rotate_secret(ctx, "web", "pw")


def test_a_held_value_is_dropped_when_the_job_refuses_the_secret(rt, hooks):
    token = rotate.hold("operator-chosen-value")
    with pytest.raises(LifecycleError):
        rotate.rotate_secret(StubCtx(rt), "web", "fixed", token)
    assert token not in rotate._PENDING


def test_a_rotated_api_key_is_one_the_exporter_accepts(exported, hooks, synced):
    rotate.rotate_secret(StubCtx(exported), "exported", "key")
    new = value(exported, "exported.key")
    assert api_key_conforms(new) and hooks == [("rotate", "key", new)]
    assert synced == [("exported", "key")]


def test_a_held_api_key_the_exporter_refuses_is_refused_before_anything_stops(exported, hooks, synced):
    old = value(exported, "exported.key")
    token = rotate.hold("a" * 21 + "-" + "b" * 21)  # 43 URL-safe characters: what an older Stackhull generated
    with pytest.raises(LifecycleError, match="20-32 letters or digits"):
        rotate.rotate_secret(StubCtx(exported), "exported", "key", token)
    assert value(exported, "exported.key") == old
    assert hooks == [] and synced == []
    assert not {"compose_stop", "compose_up", "stop_container"} & set(methods(exported))


def test_a_held_password_for_an_exporter_bound_spec_is_still_accepted(exported, hooks, synced):
    # only a spec whose manifest sets ``format: api_key_alnum`` is judged (qBittorrent's WebUI password shares the
    # same binding but no format)
    token = rotate.hold("hunter2!")
    rotate.rotate_secret(StubCtx(exported), "exported", "pw", token)
    assert value(exported, "exported.pw") == "hunter2!" and synced == [("exported", "pw")]


def test_a_held_api_key_for_a_loosely_parsed_spec_is_accepted(exported, hooks, synced):
    # SABnzbd's exporter takes any key: its ``api_key`` has a ``container_env`` but no format, so no rule applies
    loose = "a" * 21 + "-" + "b" * 21
    rotate.rotate_secret(StubCtx(exported), "exported", "loose", rotate.hold(loose))
    assert value(exported, "exported.loose") == loose and synced == [("exported", "loose")]


def test_drop_and_the_age_limit_forget_held_values(monkeypatch):
    t = rotate.hold("x")
    rotate.drop(t)
    rotate.drop(t)  # twice is fine
    assert t not in rotate._PENDING
    stale = rotate.hold("y")
    monkeypatch.setattr(rotate.time, "monotonic", lambda: 10**9)
    rotate.hold("z")
    assert stale not in rotate._PENDING


def test_store_current_runs_the_activity_record_before_the_resync(rt, monkeypatch):
    from stackhull.links import reconcile

    def boom(rt, app, name):
        raise RuntimeError("sync broke")

    monkeypatch.setattr(reconcile, "on_secret_rotated", boom)
    seen = []
    with pytest.raises(RuntimeError):
        rotate.store_current(rt, rt.registry.get("web"), "made", "v", audit=lambda: seen.append(1))
    assert seen == [1]


def test_has_pending_compares_the_dry_render_with_the_running_deployment(rt, monkeypatch):
    from stackhull.lifecycle import options

    m = rt.registry.get("web")
    assert options.has_pending(rt, m) is False  # an untouched install renders what it runs
    monkeypatch.setattr(options, "_hash", lambda *a, **k: "different")
    assert options.has_pending(rt, m) is True
    monkeypatch.setattr(options, "_hash", lambda *a, **k: None)
    assert options.has_pending(rt, m) is False


def test_a_pending_joiner_is_refused_before_anything_stops(rt, hooks, synced, monkeypatch):  # REV-614 #4
    from stackhull.lifecycle import redeploy

    old = value(rt)
    monkeypatch.setattr(redeploy, "pending_join", lambda r, a: a == "web")
    with pytest.raises(LifecycleError, match="join the shared VPN first"):
        rotate.rotate_secret(StubCtx(rt), "web", "pw")
    assert value(rt) == old and hooks == [] and synced == []
    assert not {"compose_stop", "compose_up", "stop_container"} & set(methods(rt))


def test_a_rotated_password_keeps_its_earlier_length(exported, hooks, synced):
    # WP-274 review: only an api_key changed shape; every other kind rotates to token_urlsafe(24) as before
    rotate.rotate_secret(StubCtx(exported), "exported", "pw")
    assert len(value(exported, "exported.pw")) == 32
