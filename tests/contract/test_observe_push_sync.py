"""The observe sync through the real link engine: the bundled Alloy's hub push and the Prometheus and Loki retention.

A site with a hub URL and a stored push token gets the site agent section appended to ``config.alloy`` and its two
credential files (0640); the token is in no other file and no log line. Retention is the install template with only
the retention line changed, so at the defaults nothing is rewritten or restarted.
"""

from __future__ import annotations

import logging
import os
import stat
from types import SimpleNamespace

import pytest
from _observe_helpers import observe_env

import stackhull.links.observe as obs
from stackhull.core import locks
from stackhull.core.settings import FederationSettings, ObserveSettings, SiteSettings
from stackhull.lifecycle import observe_sync, records, stackfiles
from stackhull.links.reconcile import sync
from stackhull.observe import agent_config as ac
from stackhull.observe import loki_login, prometheus_login, retention

HUB = "https://hub.example.com"
TOKEN = "hull_TEST_push_token_value"
LOKI_URL = "/loki/api/v1/push"


@pytest.fixture
def env(state_dir, tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    e = observe_env(state_dir, tmp_path, monkeypatch, "prometheus", "loki", "alloy")

    def settings(**update):
        e.rt.settings = e.rt.settings.model_copy(update=update)

    e.settings = settings
    e.config = lambda: e.stack("alloy", obs.ALLOY_FILE).read_text(encoding="utf-8")
    e.cred = lambda name: e.stack("alloy", name)
    e.count = lambda app: e.docker_restarts().count(f"hull-{app}")
    if not hasattr(e.rt, "bootstrap"):  # the test runtime has no bootstrap: the daemon's bridge port
        e.rt.bootstrap = SimpleNamespace(port=8443)
    settings(network=e.rt.settings.network.model_copy(update={"v4_subnet": "172.30.0.0/24", "v4_gateway": None}))
    # what the install renders (this harness installs without rendering the stack files)
    for app, name, text in ((retention.PROMETHEUS_APP, retention.PROMETHEUS_FILE, retention.prometheus_config(15)),
                            (retention.LOKI_APP, retention.LOKI_FILE, retention.loki_config(14))):  # fmt: skip
        e.stack(app, name).parent.mkdir(parents=True, exist_ok=True)
        e.stack(app, name).write_bytes(text.encode())
    _render_compose(e, with_login=True)
    observe_sync._reset_retry()
    sync(e.ctx())  # links loki -> alloy (and the metrics links); the baseline every test starts from
    e.baseline_restarts = e.docker_restarts()
    e.rt.docker.calls.clear()
    yield e
    observe_sync._reset_retry()


def _render_compose(e, *, with_login):
    """Write the two stores' compose files as a render with (or before) their logins left them."""
    for app, flag in ((retention.PROMETHEUS_APP, prometheus_login.WEB_CONFIG_FLAG + "/etc/prometheus/web.yml"),
                      (retention.LOKI_APP, loki_login.GATEWAY_FLAG)):  # fmt: skip
        compose = e.rt.paths.stacks / app / "compose.yml"
        compose.parent.mkdir(parents=True, exist_ok=True)
        compose.write_text(f"services:\n  main:\n    command: [{flag if with_login else '--x'}]\n", encoding="utf-8")


def spoke(env, *, token=True, hub_url=HUB, site="b", push_logs=True):
    env.settings(federation=FederationSettings(role="spoke", hub_url=hub_url, push_logs=push_logs),
                 site=SiteSettings(id=site))  # fmt: skip
    if token:
        env.rt.secrets.set(observe_sync.PUSH_SECRET, TOKEN, kind="token")


def no_token_anywhere(env, caplog):
    """The token is in its credential file and nowhere else under the state dir, nor in any log line."""
    assert TOKEN not in caplog.text
    holders = []
    for path in env.rt.paths.stacks.rglob("*"):
        if path.is_file() and TOKEN.encode() in path.read_bytes():
            holders.append(path)
    assert holders == [env.cred(ac.PUSH_CRED)]


def test_without_a_hub_the_config_is_todays_and_no_credential_is_written(env):
    before = env.config()
    assert obs.alloy_parse(before) is not None and obs.ALLOY_PUSH_MARKER not in before
    spoke(env, token=False)  # a hub URL but no token
    sync(env.ctx())
    spoke(env, hub_url=None)  # a token but no hub URL
    sync(env.ctx())
    assert env.config() == before and not env.cred(ac.PUSH_CRED).exists() and env.count("alloy") == 0
    spoke(env)  # both, but no bridge (before setup): nothing to scrape or push through
    env.settings(network=env.rt.settings.network.model_copy(update={"v4_subnet": None}))
    sync(env.ctx())
    assert env.config() == before and not env.cred(ac.PUSH_CRED).exists() and env.count("alloy") == 0


def test_a_spoke_with_a_hub_and_a_token_pushes_and_the_token_stays_in_its_file(env, caplog):
    url = obs.alloy_parse(env.config())[0]
    spoke(env)
    sync(env.ctx())
    text = env.config()
    assert obs.alloy_parse(text)[0] == url and obs.ALLOY_PUSH_MARKER in text
    assert f'url = "{HUB}/api/observe/ingest/metrics"' in text and f'url = "{HUB}/api/observe/ingest/logs"' in text
    assert "loki.write.hub.receiver]" in text and url.endswith(LOKI_URL)
    assert env.cred(ac.PUSH_CRED).read_text(encoding="utf-8") == TOKEN
    assert env.cred(ac.DAEMON_CRED).read_text(encoding="utf-8") == env.rt.secrets.get("metrics_scrape_token").reveal()
    if os.name != "nt":
        assert stat.S_IMODE(env.cred(ac.PUSH_CRED).stat().st_mode) == 0o640
    assert env.count("alloy") == 1
    no_token_anywhere(env, caplog)
    env.rt.docker.calls.clear()
    sync(env.ctx())  # nothing changed: no rewrite, no restart
    assert env.config() == text and env.count("alloy") == 0
    no_token_anywhere(env, caplog)


def test_a_rotated_token_rewrites_only_its_file_and_never_restarts(env):
    spoke(env)
    sync(env.ctx())
    text = env.config()
    env.rt.docker.calls.clear()
    env.rt.secrets.set(observe_sync.PUSH_SECRET, TOKEN + "2", kind="token")
    sync(env.ctx())
    assert env.cred(ac.PUSH_CRED).read_text(encoding="utf-8") == TOKEN + "2"
    assert env.config() == text and env.count("alloy") == 0  # local.file re-reads it on its own


def test_dropping_the_token_restores_todays_bytes_and_removes_both_files(env):
    before = env.config()
    spoke(env)
    sync(env.ctx())
    env.rt.secrets.delete(observe_sync.PUSH_SECRET)
    env.rt.docker.calls.clear()
    sync(env.ctx())
    assert env.config() == before and env.count("alloy") == 1
    assert not env.cred(ac.PUSH_CRED).exists() and not env.cred(ac.DAEMON_CRED).exists()


def test_push_logs_off_keeps_the_container_logs_local(env):
    spoke(env, push_logs=False)
    sync(env.ctx())
    text = env.config()
    assert 'loki.write "hub"' not in text and "loki.write.hub.receiver" not in text
    assert 'prometheus.remote_write "hub"' in text


def test_the_hub_pushes_its_metrics_to_itself_over_the_bridge(env):
    env.settings(federation=FederationSettings(role="hub"), site=SiteSettings(id="hub"))
    env.rt.secrets.set(observe_sync.PUSH_SECRET, TOKEN, kind="token")
    sync(env.ctx())
    text = env.config()
    bridge = text.split('"__address__" = "', 1)[1].split('"', 1)[0]
    assert f'url = "http://{bridge}/api/observe/ingest/metrics"' in text
    assert 'loki.write "hub"' not in text and "https://" not in text.partition(obs.ALLOY_PUSH_MARKER)[2]


def _daemon_scrape(env):
    from stackhull.links import daemon_scrape as ds

    return [env.stack("prometheus", obs.scrape_file(ds.JOB)), env.stack("prometheus", obs.cred_file(ds.JOB))]


def test_a_hub_that_pushes_itself_stops_scraping_its_daemon_directly(env):
    assert all(p.is_file() for p in _daemon_scrape(env))  # before the push: Prometheus scrapes the daemon
    env.settings(federation=FederationSettings(role="hub"), site=SiteSettings(id="hub"))
    env.rt.secrets.set(observe_sync.PUSH_SECRET, TOKEN, kind="token")
    sync(env.ctx())
    assert observe_sync.hub_pushes_itself(env.rt)
    assert not any(p.exists() for p in _daemon_scrape(env))  # the series arrive once, through the push
    env.rt.secrets.delete(observe_sync.PUSH_SECRET)  # no push any more: the direct scrape comes back
    sync(env.ctx())
    assert not observe_sync.hub_pushes_itself(env.rt)
    assert all(p.is_file() for p in _daemon_scrape(env))


def test_a_hub_whose_alloy_is_not_running_keeps_the_direct_daemon_scrape(env):
    env.settings(federation=FederationSettings(role="hub"), site=SiteSettings(id="hub"))
    env.rt.secrets.set(observe_sync.PUSH_SECRET, TOKEN, kind="token")
    env.rt.docker.containers["hull-alloy"].status = "exited"  # the push section is on disk, but nothing runs it
    sync(env.ctx())
    assert not observe_sync.hub_pushes_itself(env.rt)
    assert all(p.is_file() for p in _daemon_scrape(env))


def test_a_spoke_or_a_hub_without_the_push_keeps_the_direct_daemon_scrape(env):
    spoke(env)  # a spoke pushes its daemon to the hub; its own Prometheus keeps the local scrape
    sync(env.ctx())
    assert obs.ALLOY_PUSH_MARKER in env.config() and not observe_sync.hub_pushes_itself(env.rt)
    assert all(p.is_file() for p in _daemon_scrape(env))
    env.rt.secrets.delete(observe_sync.PUSH_SECRET)
    env.settings(federation=FederationSettings(role="hub"), site=SiteSettings(id=None))  # a hub with no site id
    env.rt.secrets.set(observe_sync.PUSH_SECRET, TOKEN, kind="token")
    sync(env.ctx())
    assert not observe_sync.hub_pushes_itself(env.rt) and all(p.is_file() for p in _daemon_scrape(env))


def test_the_1x_scrape_files_are_removed_and_prometheus_restarts_once(env):
    scrape = env.stack("prometheus", "scrape")
    scrape.mkdir(parents=True, exist_ok=True)
    for name in ("observe_pve-a.yml", "observe_web-2.cred", "federation-b.yml", "federation-b.cred"):
        (scrape / name).write_text("x", encoding="utf-8")
    (scrape / "sonarr.yml").write_text("kept", encoding="utf-8")  # a link hook's file is not a 1.x leftover
    sync(env.ctx())
    assert sorted(p.name for p in scrape.iterdir() if p.name.startswith(("observe_", "federation-"))) == []
    assert (scrape / "sonarr.yml").is_file() and env.count("prometheus") == 1
    env.rt.docker.calls.clear()
    sync(env.ctx())
    assert env.count("prometheus") == 0


def test_a_relinked_log_store_keeps_the_hub_section(env):
    from stackhull.apps.alloy import hooks

    spoke(env)
    sync(env.ctx())
    text = env.config()
    store = {"data": text.encode()}

    creds = {}

    def write(root, rel, data, **kw):
        if rel != obs.ALLOY_FILE:  # the Loki login's credential file
            creds[rel] = data
            return False
        changed, store["data"] = data.encode() != store["data"], data.encode()
        return changed

    ctx = SimpleNamespace(files=SimpleNamespace(read=lambda root, rel: store["data"], write=write,
                                                remove=lambda root, rel: creds.pop(rel, None) is not None))  # fmt: skip
    url = obs.alloy_parse(text)[0]
    host, port = url.removeprefix("http://").split("/", 1)[0].split(":")
    provider = SimpleNamespace(provides=SimpleNamespace(auth=None, port=int(port), path="/"), port=int(port),
                               alias=host, name="Loki", id="loki",
                               secret=lambda name: env.rt.secrets.get(f"loki.{name}"))  # fmt: skip
    hooks.link_log_store(ctx, provider)
    assert store["data"].decode() == text  # the same provider again: the same bytes, hub section kept
    provider.alias = "loki-two"
    hooks.link_log_store(ctx, provider)
    assert obs.alloy_parse(store["data"]) == (f"http://loki-two:{port}{LOKI_URL}", obs.alloy_parse(text)[1])


def test_retention_at_the_defaults_writes_nothing_and_restarts_nothing(env):
    # the first sync (the fixture's) left Loki alone too (Prometheus restarted then for the daemon's scrape file)
    assert "hull-loki" not in env.baseline_restarts
    prom = env.stack("prometheus", retention.PROMETHEUS_FILE).read_bytes()
    loki = env.stack("loki", retention.LOKI_FILE).read_bytes()
    assert prom.decode() == retention.prometheus_config(15) and loki.decode() == retention.loki_config(14)
    sync(env.ctx())
    assert env.stack("prometheus", retention.PROMETHEUS_FILE).read_bytes() == prom
    assert env.stack("loki", retention.LOKI_FILE).read_bytes() == loki
    assert env.count("prometheus") == 0 and env.count("loki") == 0


def test_a_retention_change_restarts_each_store_exactly_once(env):
    env.settings(observe=ObserveSettings(retention_metrics_days=30, retention_logs_days=7))
    sync(env.ctx())
    assert env.stack("prometheus", retention.PROMETHEUS_FILE).read_text(encoding="utf-8") == \
        retention.prometheus_config(30)
    assert env.stack("loki", retention.LOKI_FILE).read_text(encoding="utf-8") == retention.loki_config(7)
    assert env.count("prometheus") == 1 and env.count("loki") == 1
    env.rt.docker.calls.clear()
    sync(env.ctx())  # unchanged bytes: no restart
    assert env.count("prometheus") == 0 and env.count("loki") == 0


def test_a_loki_restart_that_failed_after_the_write_happens_on_the_next_sync(env, monkeypatch):
    env.settings(observe=ObserveSettings(retention_logs_days=7))
    real = obs.restart_if_running

    def boom(ctx):
        raise RuntimeError("docker down")

    monkeypatch.setattr(obs, "restart_if_running", boom)
    with pytest.raises(RuntimeError):
        observe_sync._run_loki(env.ctx())
    assert env.stack("loki", retention.LOKI_FILE).read_text(encoding="utf-8") == retention.loki_config(7)
    assert env.count("loki") == 0
    monkeypatch.setattr(obs, "restart_if_running", real)
    observe_sync._run_loki(env.ctx())  # the bytes are already right; the pending marker restarts it
    assert env.count("loki") == 1
    observe_sync._run_loki(env.ctx())
    assert env.count("loki") == 1


def test_a_hub_defaults_to_90_and_30_days(env):
    env.settings(federation=FederationSettings(role="hub"))
    sync(env.ctx())
    assert env.stack("prometheus", retention.PROMETHEUS_FILE).read_text(encoding="utf-8") == \
        retention.prometheus_config(90)
    assert env.stack("loki", retention.LOKI_FILE).read_text(encoding="utf-8") == retention.loki_config(30)
    assert env.count("prometheus") == 1 and env.count("loki") == 1


def _hook_listed(env, app: str) -> set[str]:
    path = env.hook_files(app)
    return set(path.read_text(encoding="utf-8").splitlines()) - {""} if path.exists() else set()


def test_the_retention_files_are_render_output_never_hook_owned(env):
    env.settings(observe=ObserveSettings(retention_metrics_days=30, retention_logs_days=7))
    sync(env.ctx())
    assert retention.PROMETHEUS_FILE not in _hook_listed(env, "prometheus")
    assert retention.LOKI_FILE not in _hook_listed(env, "loki")


def test_an_entry_an_earlier_build_listed_is_dropped_once_and_nothing_restarts(env):
    # an earlier 2.0 build listed both files as hook-owned: a rollback would have kept them over its own template
    for app, name in ((retention.PROMETHEUS_APP, retention.PROMETHEUS_FILE), (retention.LOKI_APP, retention.LOKI_FILE)):
        listed = _hook_listed(env, app) | {name, "other.yml"}
        env.hook_files(app).write_text("\n".join(sorted(listed)) + "\n", encoding="utf-8")
        dep = records.insert_deployment(env.rt.db, app, rev=1, image_refs={}, render_hash="sha256:x")
        records.activate(env.rt.db, dep)
        stackfiles.harvest(env.rt, app, dep)  # a hook-listed file is left out of the baseline
        assert f"files/{name}" not in {r.path for r in records.deployment_files(env.rt.db, dep)}
    sync(env.ctx())  # the defaults: the bytes on disk are already the render's
    for app, name in ((retention.PROMETHEUS_APP, retention.PROMETHEUS_FILE), (retention.LOKI_APP, retention.LOKI_FILE)):
        # once render output, the file is in the baseline with its bytes: the drift report does not name it
        drift = stackfiles.file_drift(env.rt, app, records.active_deployment(env.rt.db, app))
        assert f"files/{name}" not in drift, (app, drift)
    assert retention.PROMETHEUS_FILE not in _hook_listed(env, "prometheus") and \
        "other.yml" in _hook_listed(env, "prometheus")
    assert retention.LOKI_FILE not in _hook_listed(env, "loki") and "other.yml" in _hook_listed(env, "loki")
    assert env.count("prometheus") == 0 and env.count("loki") == 0


def test_a_rollback_render_replaces_the_synced_loki_config(env):
    from stackhull.render.stack import _write_files

    env.settings(observe=ObserveSettings(retention_logs_days=7))
    sync(env.ctx())
    assert env.stack("loki", retention.LOKI_FILE).read_text(encoding="utf-8") == retention.loki_config(7)
    older = b"server:\n  http_listen_port: 3100\n"  # what an earlier build's template renders (no gateway)
    _write_files(env.stack("loki", retention.LOKI_FILE).parent, {retention.LOKI_FILE: older}, 0)
    assert env.stack("loki", retention.LOKI_FILE).read_bytes() == older


def test_a_config_the_install_did_not_render_is_never_created(env):
    env.stack("loki", retention.LOKI_FILE).unlink()
    env.settings(observe=ObserveSettings(retention_logs_days=7))
    sync(env.ctx())
    assert not env.stack("loki", retention.LOKI_FILE).exists() and env.count("loki") == 0


def test_an_upgraded_store_without_its_login_keeps_its_old_config_until_the_login_redeploy(env):
    # a 1.x render: Loki listens on :3100 itself and no gateway runs beside it; Prometheus has no web.cred yet
    old_loki = retention.loki_config(14).replace("  http_listen_address: 127.0.0.1\n", "").replace("3101", "3100")
    old_prom = "global:\n  scrape_interval: 30s\n"
    env.stack("loki", retention.LOKI_FILE).write_text(old_loki, encoding="utf-8")
    env.stack("prometheus", retention.PROMETHEUS_FILE).write_text(old_prom, encoding="utf-8")
    _render_compose(env, with_login=False)
    env.settings(observe=ObserveSettings(retention_metrics_days=30, retention_logs_days=7))
    sync(env.ctx())
    assert env.stack("loki", retention.LOKI_FILE).read_text(encoding="utf-8") == old_loki
    assert env.stack("prometheus", retention.PROMETHEUS_FILE).read_text(encoding="utf-8") == old_prom
    assert env.count("loki") == 0 and env.count("prometheus") == 0
    _render_compose(env, with_login=True)  # the login redeploy rendered the gateway and web.cred
    sync(env.ctx())
    assert env.stack("loki", retention.LOKI_FILE).read_text(encoding="utf-8") == retention.loki_config(7)
    assert env.stack("prometheus", retention.PROMETHEUS_FILE).read_text(encoding="utf-8") == \
        retention.prometheus_config(30)
    assert env.count("loki") == 1 and env.count("prometheus") == 1


def test_prometheus_scrapes_a_loki_rendered_before_its_login_without_asking_to_save_one(env):
    env.rt.secrets.delete("loki.web_password")  # a 1.x Loki: no gateway, no login yet, nothing for the operator to save
    sync(env.ctx())
    assert env.stack("prometheus", obs.scrape_file("loki")).is_file()
    assert not env.stack("prometheus", obs.cred_file("loki")).exists()


def test_a_loki_password_rotation_job_gives_alloy_the_new_value_before_loki_starts(env, monkeypatch):
    """Through the real job lock list and ``ctx.locked``; the render, stop and compose up are stubbed."""
    from stackhull.core.jobs import _KINDS, JobContext, JobRunner
    from stackhull.lifecycle import rotate

    cred = env.cred(loki_login.CRED_FILE)
    assert cred.is_file()  # Alloy is linked to Loki with its login
    old = cred.read_bytes()
    seen: dict[str, object] = {}
    params = {"app": "loki", "secret": "web_password"}
    spec = _KINDS["secret.rotate"]
    names = spec.locks(params, env.rt)
    assert "app:alloy" in names and "app:loki" in names

    def apply(ctx, m, name, new, plan, **kw):  # the compose up: Loki starts here
        seen["cred_at_up"] = cred.read_bytes().decode()
        seen["new"] = new
        seen["locked"] = locks.held()
        return SimpleNamespace(pending={"loki.web_password": (new, "password")}), None

    monkeypatch.setattr(rotate, "_apply", apply)
    monkeypatch.setattr(rotate, "stop_app", lambda *a, **k: None)
    monkeypatch.setattr(rotate, "refuse_pending_join", lambda *a, **k: None)
    monkeypatch.setattr(rotate.stack_net, "ensure_app", lambda *a, **k: None)
    monkeypatch.setattr(rotate.alloc, "allocate_app", lambda *a, **k: None)
    monkeypatch.setattr(rotate.stackfiles, "harvest", lambda *a, **k: None)
    monkeypatch.setattr("stackhull.links.reconcile.on_secret_rotated", lambda *a, **k: None)
    monkeypatch.setattr(loki_login, "after_rotation", lambda *a, **k: None)
    monkeypatch.setattr(prometheus_login, "after_rotation", lambda *a, **k: None)
    ctx = JobContext(JobRunner(env.rt), 1)
    with ctx.locked(*names):
        rotate.rotate_secret(ctx, "loki", "web_password")
    assert seen["new"] and seen["cred_at_up"] == seen["new"] != old.decode()
    assert {"app:loki", "app:alloy"} <= set(seen["locked"])
    assert cred.read_bytes().decode() == seen["new"]
