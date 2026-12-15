"""Which apps consume which certificate, membership changes and the install-time attach."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from _swap_helpers import Ctx, build, first_version, renewal

from stackhull.certs import swap
from stackhull.render.compose import RenderError


@pytest.fixture
def rt(life, tmp_path, monkeypatch):
    rt = build(life, tmp_path, monkeypatch)
    yield rt
    for stub in rt.all_stubs:
        stub.close()


def test_consumers_are_the_installed_apps_listed_in_the_setting(rt):
    first_version(rt)
    assert swap.consumers_of(rt, "default") == ["nocertports", "plexlike", "stalwartlike"]


def test_an_app_outside_the_setting_has_no_cert(rt):
    first_version(rt)
    rt.settings = rt.settings.model_copy(update={"certs": rt.settings.certs.model_copy(update={"consumers": ["plexlike"]})})
    assert swap.cert_for(rt, rt.registry.get("stalwartlike")) is None
    assert swap.consumers_of(rt, "default") == ["plexlike"]


def test_no_certificate_at_all_is_a_render_error_for_a_consumer(rt):
    with pytest.raises(RenderError, match="no certificate covers"):
        swap.cert_for(rt, rt.registry.get("plexlike"))


def test_validate_rejects_unknown_duplicate_and_non_cert_apps(rt, monkeypatch):
    first_version(rt)
    swap.validate_consumers(rt, ["plexlike"])
    with pytest.raises(ValueError, match="unknown app"):
        swap.validate_consumers(rt, ["nope"])
    with pytest.raises(ValueError, match="unique"):
        swap.validate_consumers(rt, ["plexlike", "plexlike"])
    with pytest.raises(ValueError, match="list"):
        swap.validate_consumers(rt, "plexlike")
    real = rt.registry.get
    monkeypatch.setattr(rt.registry, "get", lambda a: real(a).model_copy(update={"capabilities": ()}))
    with pytest.raises(ValueError, match="does not use certificates"):
        swap.validate_consumers(rt, ["plexlike"])


def test_validate_needs_an_active_certificate_before_any_consumer(rt):
    with pytest.raises(ValueError, match="issue a certificate first"):
        swap.validate_consumers(rt, ["plexlike"])
    swap.validate_consumers(rt, [])


def test_membership_changes_queue_one_redeploy_each_with_attach_for_the_added(rt):
    submitted = []
    rt.runner = SimpleNamespace(submit=lambda kind, params, **kw: submitted.append((kind, params)) or len(submitted))
    ids = swap.queue_membership(rt, ["plexlike"], ["stalwartlike"])
    assert ids == [1, 2]
    assert submitted == [("app.redeploy", {"app": "plexlike", "attach_cert": False}),
                         ("app.redeploy", {"app": "stalwartlike", "attach_cert": True})]  # fmt: skip


def test_membership_ignores_apps_that_are_not_installed(rt):
    rt.runner = SimpleNamespace(submit=lambda *a, **k: pytest.fail("nothing should be queued"))
    assert swap.queue_membership(rt, [], ["ghost"]) == []


def test_attach_hooks_or_handshakes_a_new_consumer_without_a_restart(rt):
    first_version(rt)
    swap.attach(Ctx(rt), "plexlike")  # the hook (mode install) loads the current files
    swap.attach(Ctx(rt), "stalwartlike")  # no hook: the freshly started app already serves current
    assert rt.restarts == []


def test_attach_fails_when_the_app_serves_another_leaf(rt):
    first_version(rt)
    rt.stubs["stalwartlike"].serve(*renewal(rt))
    ctx = Ctx(rt)
    with pytest.raises(swap.SwapError, match="stalwartlike"):
        swap.attach(ctx, "stalwartlike")
    assert "cert_verify_failed" in ctx.emitted


def test_attach_without_an_active_certificate_does_nothing(rt):
    swap.attach(Ctx(rt), "plexlike")


def test_cert_info_carries_versioned_container_paths_and_the_pfx_secret_only_with_pfx(rt):
    cs = first_version(rt)
    plex = swap.cert_info(rt, "default", 1, rt.registry.get("plexlike"))
    stal = swap.cert_info(rt, "default", 1, rt.registry.get("stalwartlike"))
    assert plex.container_paths["fullchain"] == "/certs/v1/fullchain.pem" and plex.version == 1
    assert plex.pfx_passphrase_secret and stal.pfx_passphrase_secret is None
    assert plex.host_paths["pfx"].endswith("/v1/cert.pfx") and cs.version_dir("default", 1).as_posix() in plex.host_paths["pfx"]


def _manifest(tmp_path, certs_line, caps="[certs]", port="8443", mount="- { kind: certs, target: /certs }"):
    from stackhull.apps.manifest import load_manifest

    text = f"""id: probe
name: Probe
group: manage
manifest_version: 1
containers:
  main:
    image: example.com/probe
    tag: "1"
    runs_as: image
    web_port: {port}
    mounts:
      {mount}
capabilities: {caps}
{certs_line}
exposure: {{ default: domain, allowed: [domain] }}
health: {{ tcp: {{ container: main, port: {port} }} }}
"""
    path = tmp_path / "app.yml"
    path.write_text(text, encoding="utf-8")
    return load_manifest(path)


def test_the_manifest_block_is_validated(tmp_path):
    assert _manifest(tmp_path, "certs: { verify_ports: [8443] }").certs.verify_ports == (8443,)
    with pytest.raises(Exception, match="needs capability certs"):
        _manifest(tmp_path, "certs: { verify_ports: [8443] }", caps="[]")
    with pytest.raises(Exception, match="duplicate port"):
        _manifest(tmp_path, "certs: { verify_ports: [8443, 8443] }")
    with pytest.raises(Exception, match="not a port of a container with the certs mount"):
        _manifest(tmp_path, "certs: { verify_ports: [9999] }")
    with pytest.raises(Exception, match="not a port of a container with the certs mount"):
        _manifest(tmp_path, "certs: { verify_ports: [8443] }", mount="- { kind: config, target: /config }")


def test_validate_accepts_a_valid_version_whose_last_attempt_failed(rt):
    """A row a failed issue demoted still serves its valid version."""
    first_version(rt)
    with rt.db.transaction() as conn:
        conn.execute("UPDATE certs SET status='failed', last_error='PreflightError: x'")
    swap.validate_consumers(rt, ["plexlike"])
    with rt.db.transaction() as conn:
        conn.execute("UPDATE certs SET not_after='2000-01-01T00:00:00Z'")
    with pytest.raises(ValueError, match="issue a certificate first"):
        swap.validate_consumers(rt, ["plexlike"])


def test_validate_refuses_a_pending_row_even_with_a_valid_version(rt):
    """Only a 'failed' row may count as serving; 'pending' never does."""
    first_version(rt)
    with rt.db.transaction() as conn:
        conn.execute("UPDATE certs SET status='pending'")
    with pytest.raises(ValueError, match="issue a certificate first"):
        swap.validate_consumers(rt, ["plexlike"])


def _mounts(rt, container):
    rt.docker.containers[container].inspect_extra = {
        "Mounts": [{"Type": "bind", "Source": "/var/lib/stackhull/certs/legacy", "Destination": "/certs"}]}


def test_mounted_cert_is_unknown_without_inspect_mounts_and_reads_the_certs_target(rt):
    first_version(rt)
    m = rt.registry.get("plexlike")
    assert swap.mounted_cert(rt, m) is None and swap._mount_ok(rt, m, "default")  # nothing to tell: treated as ok
    rt.docker.containers["hull-plexlike"].inspect_extra = {"Mounts": [
        {"Type": "bind", "Source": "/state/certs/appsso.example.com", "Destination": "/data"},
        {"Type": "bind", "Source": "/state/certs/default/", "Destination": "/certs/"}]}  # fmt: skip
    assert swap.mounted_cert(rt, m) == "default" and swap._mount_ok(rt, m, "default")
    assert not swap._mount_ok(rt, m, "appsso.example.com")


def test_a_running_consumer_mounting_another_cert_gets_a_redeploy_not_a_restart(rt):
    first_version(rt)
    submitted = []
    rt.runner = SimpleNamespace(submit=lambda kind, params, **kw: submitted.append((kind, params, kw)) or 1)
    _mounts(rt, "hull-plexlike")
    ctx = Ctx(rt)
    with pytest.raises(swap.SwapError, match="plexlike mounts certificate legacy, not default: a redeploy is queued"):
        swap.run(ctx, "default", *renewal(rt))
    assert submitted == [("app.redeploy", {"app": "plexlike", "attach_cert": True},
                          {"app_id": "plexlike", "actor": "system"})]  # fmt: skip
    assert "hull-plexlike" not in rt.restarts  # a restart would keep the old bind mount
    assert "hull-stalwartlike" in rt.restarts
    assert "cert_verify_failed" in ctx.emitted  # the swap does not claim the consumer verified
    assert "cert_renewed" not in ctx.emitted


def test_a_stopped_consumer_mounting_another_cert_is_recreated_not_started(rt):
    first_version(rt)
    submitted = []
    rt.runner = SimpleNamespace(submit=lambda kind, params, **kw: submitted.append((kind, params, kw)) or 1)
    _mounts(rt, "hull-plexlike")
    rt.docker.containers["hull-plexlike"].status = "exited"
    ctx = Ctx(rt)
    with pytest.raises(swap.SwapError, match="plexlike mounts certificate legacy, not default: a recreate is queued"):
        swap.run(ctx, "default", *renewal(rt))
    assert submitted == [("app.redeploy", {"app": "plexlike", "create_only": True},
                          {"app_id": "plexlike", "actor": "system"})]  # fmt: skip
    assert "hull-plexlike" not in rt.restarts
    assert "cert_verify_failed" in ctx.emitted
    assert "cert_renewed" not in ctx.emitted


def test_the_safety_net_queues_a_redeploy_for_a_consumer_mounting_another_cert_and_reports_it(rt):
    first_version(rt)
    submitted = []
    rt.runner = SimpleNamespace(submit=lambda kind, params, **kw: submitted.append((kind, params, kw)) or 1)
    _mounts(rt, "hull-plexlike")
    ctx = Ctx(rt)
    with pytest.raises(swap.SwapError, match="plexlike mounts certificate legacy, not default: it needs a redeploy"):
        swap.safety_net(ctx)
    assert submitted == [("app.redeploy", {"app": "plexlike", "attach_cert": True},
                          {"app_id": "plexlike", "actor": "system"})]  # fmt: skip
    assert "cert_verify_failed" in ctx.emitted
    assert "hull-plexlike" not in rt.restarts


def test_verify_all_without_a_certificate_row_is_empty(rt):
    assert swap.verify_all(rt, "default") == []


def test_mounts_without_a_certificate_target_is_not_ok(rt):
    first_version(rt)
    m = rt.registry.get("plexlike")
    rt.docker.containers["hull-plexlike"].inspect_extra = {"Mounts": []}
    assert swap.mounted_cert(rt, m) == "" and not swap._mount_ok(rt, m, "default")
    rt.docker.containers["hull-plexlike"].inspect_extra = {"Mounts": [
        {"Type": "bind", "Source": "/state/certs/default", "Destination": "/data"}]}  # fmt: skip
    assert swap.mounted_cert(rt, m) == "" and not swap._mount_ok(rt, m, "default")


def test_the_safety_net_recreates_a_stopped_consumer_that_mounts_another_cert(rt):
    first_version(rt)
    submitted = []
    rt.runner = SimpleNamespace(submit=lambda kind, params, **kw: submitted.append((kind, params, kw)) or 1)
    _mounts(rt, "hull-plexlike")
    rt.docker.containers["hull-plexlike"].status = "exited"
    ctx = Ctx(rt)
    with pytest.raises(swap.SwapError, match="plexlike is stopped and mounts certificate legacy, not default"):
        swap.safety_net(ctx)
    assert submitted == [("app.redeploy", {"app": "plexlike", "create_only": True},
                          {"app_id": "plexlike", "actor": "system"})]  # fmt: skip
    assert "cert_verify_failed" in ctx.emitted
