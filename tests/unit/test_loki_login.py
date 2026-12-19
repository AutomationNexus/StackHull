"""Loki's login gateway: the manifest, the gateway render, every client's credential and the upgrade hook."""

from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace

import pytest

from stackhull.apps.registry import Registry
from stackhull.core import naming
from stackhull.core.secrets import SecretNotFound
from stackhull.observe import loki_login, sinks
from stackhull.render.files import load_templates, observe_context, render_files
import stackhull.links.observe as obs

PASSWORD = "S3cret-Loki-Value-0123456789abcdef"
HASH = "$2b$12$abcdefghijklmnopqrstuuJ0gK6h1Yw0m7lN8x9yZqWcVbNmLkJhG"


class _Store:
    def __init__(self, value: str | None) -> None:
        self.value = value

    def get(self, name: str):
        if self.value is None or name != "loki.web_password":
            raise SecretNotFound(name)
        return SimpleNamespace(reveal=lambda: self.value)


@pytest.fixture(scope="module")
def manifest():
    return Registry.load().get("loki")



def _context() -> dict:
    """The template context an install renders Loki's files with, at the default retention."""
    return {"app": {"id": "loki"}, "observe": observe_context(15, 14)}

def test_gateway_runs_in_lokis_namespace_and_loki_listens_on_loopback(manifest) -> None:
    gw = manifest.sidecars["gateway"]
    assert gw.netns == "main" and not gw.link_networks and not gw.ports
    assert loki_login.GATEWAY_FLAG in gw.command
    text = render_files({"loki.yml": load_templates("loki")["loki.yml"]}, _context(),
                        lambda n: pytest.fail(n))["loki.yml"].decode()  # fmt: skip
    assert "http_listen_address: 127.0.0.1\n" in text and "grpc_listen_address: 127.0.0.1\n" in text
    assert "http_listen_port: 3101\n" in text and "instance_addr: 127.0.0.1\n" in text


def test_secrets_health_and_metrics_auth_use_the_login(manifest) -> None:
    names = {s.name: s for s in manifest.secrets}
    assert names["web_password"].backfill and names["web_password_hash"].backfill
    assert manifest.health.http.auth.user == loki_login.USER == naming.SCRAPE_USER
    assert manifest.health.http.auth.secret == loki_login.SECRET
    metrics = [p for p in manifest.provides if p.capability == "metrics"]
    assert metrics[0].auth.secret == loki_login.SECRET and metrics[0].auth.scheme == "Basic"
    assert all(p.auth is None for p in manifest.provides if p.capability == "log-store")


def test_gateway_file_holds_the_hash_only() -> None:
    def resolve(name: str):
        assert name == "web_password_hash", "the gateway file may read the hash only"
        return HASH

    text = render_files({"gateway.yml": load_templates("loki")["gateway.yml"]}, _context(),
                        resolve)["gateway.yml"].decode()  # fmt: skip
    assert f'"{loki_login.USER}:{HASH}"' in text and "removeHeader: true" in text
    assert "http://127.0.0.1:3101" in text


def test_header_edge_and_sink_follow_the_store(monkeypatch) -> None:
    assert loki_login.password(_Store(None)) is None and loki_login.edge_logins(_Store(None)) == {}
    value = loki_login.edge_logins(_Store(PASSWORD))["loki"]
    assert base64.b64decode(value.removeprefix("Basic ")).decode() == f"{loki_login.USER}:{PASSWORD}"
    sent = {}
    monkeypatch.setattr(sinks, "missing", lambda rt: set())
    monkeypatch.setattr(sinks, "_base", lambda rt, app: "http://192.0.2.10:3100")
    monkeypatch.setattr(sinks, "_send", lambda url, headers, body, t: sent.update(headers) or 204)
    sinks.forward_logs(SimpleNamespace(secrets=_Store(PASSWORD)), {"streams": []})
    assert sent["Authorization"] == value
    sent.clear()
    sinks.forward_logs(SimpleNamespace(secrets=_Store(None)), {"streams": []})
    assert "Authorization" not in sent


def test_edge_logins_never_raise_on_a_broken_store(caplog) -> None:
    class Broken:
        def get(self, name):
            raise RuntimeError(PASSWORD)

    assert loki_login.edge_logins(Broken()) == {}
    assert PASSWORD not in caplog.text


def test_alloy_config_reads_the_password_from_a_file_and_round_trips() -> None:
    url = "http://loki:3100/loki/api/v1/push"
    plain, login = obs.alloy_config(url), obs.alloy_config(url, login=True)
    assert PASSWORD not in login and "basic_auth {" not in plain
    assert f'filename  = "/etc/alloy/{loki_login.CRED_FILE}"' in login and "is_secret = true" in login
    assert f'password = local.file.{obs.ALLOY_LOGIN_LABEL}.content' in login
    # the component and argument names of the unlinked-login pipeline are unchanged
    assert login.replace(plain.split('loki.write "')[0], "").count('loki.write "') == 1
    for text, has in ((plain, False), (login, True)):
        assert obs.alloy_parse(text) == (url, None) and obs.alloy_login(text) is has
    push = 'loki.write "hub" {\n}\n'
    both = obs.alloy_config(url, push, login=True)
    assert obs.alloy_parse(both) == (url, push) and obs.alloy_login(both)


def test_rendered_with_login_reads_the_compose_file(tmp_path: Path) -> None:
    paths = SimpleNamespace(stacks=tmp_path)
    assert loki_login.rendered_with_login(paths) is None
    (tmp_path / "loki").mkdir()
    (tmp_path / "loki" / "compose.yml").write_text("services: {}\n", encoding="utf-8")
    assert loki_login.rendered_with_login(paths) is False
    (tmp_path / "loki" / "compose.yml").write_text(f"- {loki_login.GATEWAY_FLAG}\n", encoding="utf-8")
    assert loki_login.rendered_with_login(paths) is True


def test_upgrade_queues_one_redeploy_for_a_running_loki_without_login(monkeypatch, tmp_path: Path) -> None:
    from stackhull.lifecycle import records
    from stackhull.observe import prometheus_login

    (tmp_path / "loki").mkdir()
    (tmp_path / "loki" / "compose.yml").write_text("services: {}\n", encoding="utf-8")
    submitted = []
    rt = SimpleNamespace(db=object(), paths=SimpleNamespace(stacks=tmp_path),
                         runner=SimpleNamespace(submit=lambda *a, **k: submitted.append((a, k))))  # fmt: skip
    monkeypatch.setattr(records, "get_app", lambda db, app: SimpleNamespace(installed=True))
    monkeypatch.setattr(prometheus_login, "_skip_reason", lambda db, app, origin: None)
    loki_login.ensure_on_upgrade(rt)
    assert submitted == [(("app.redeploy", {"app": "loki", "origin": "loki-login"}),
                          {"app_id": "loki", "actor": "system"})]  # fmt: skip
    monkeypatch.setattr(prometheus_login, "_skip_reason", lambda db, app, origin: "stopped")
    loki_login.ensure_on_upgrade(rt)
    assert len(submitted) == 1


def test_rotation_requeues_the_edge_for_the_login_only(monkeypatch) -> None:
    from stackhull.observe import prometheus_login

    calls = []
    monkeypatch.setattr(prometheus_login, "request_edge", lambda rt: calls.append(rt))
    loki_login.after_rotation("rt", "loki", "web_password")
    loki_login.after_rotation("rt", "loki", "web_password_hash")
    loki_login.after_rotation("rt", "grafana", "web_password")
    assert calls == ["rt"]


def test_no_rendered_bundle_file_but_the_gateway_file_reads_a_secret() -> None:
    """The grep-style guard: only gateway.yml reads a Loki secret, and only the hash."""
    root = Path(__file__).resolve().parents[2] / "src" / "stackhull" / "apps" / "loki"
    for path in (root / "files").rglob("*"):
        text = path.read_text(encoding="utf-8")
        if path.name == "gateway.yml.j2":
            assert "secret('web_password_hash')" in text and "secret('web_password')" not in text
        else:
            assert "secret(" not in text, path.name
    for src in (Path(obs.__file__), Path(loki_login.__file__), Path(sinks.__file__)):
        body = src.read_text(encoding="utf-8")
        assert "log." not in body or "reveal()" not in "".join(
            line for line in body.splitlines() if "log." in line), src.name  # fmt: skip


def _fake_alloy(monkeypatch, cred: bytes | None, installed=("loki", "alloy")):
    from types import SimpleNamespace

    from stackhull.lifecycle import hookctx, records

    files = {"loki-login.cred": cred} if cred is not None else {}
    writes: list[tuple[str, bool]] = []

    def write(root, rel, data, *, secret=False):
        writes.append((rel, secret))
        changed = files.get(rel) != data.encode()
        files[rel] = data.encode()
        return changed

    ctx = SimpleNamespace(arm=lambda s: None, revoke=lambda: None,
                          files=SimpleNamespace(read=lambda root, rel: files.get(rel), write=write))
    monkeypatch.setattr(records, "installed_apps", lambda db: set(installed))
    monkeypatch.setattr(hookctx, "build_context", lambda jctx, app, **k: ctx)
    return SimpleNamespace(runtime=SimpleNamespace(db=None, paths=None)), files, writes


@pytest.fixture
def held(state_dir):
    """Hold ``names`` through the real lock module, as the job runner does around a job."""
    from contextlib import contextmanager

    from stackhull.core import locks

    @contextmanager
    def go(*names):
        with locks.acquire(*names, timeout=2.0, owner="secret.rotate", paths=state_dir):  # state_dir is a StatePaths
            yield

    return go


ROTATION_LOCKS = ("network", "app:loki", "app:alloy")


def test_a_rotation_gives_alloy_the_new_password_before_loki_starts(monkeypatch, held) -> None:
    jctx, files, writes = _fake_alloy(monkeypatch, b"old-value")
    with held(*ROTATION_LOCKS):
        assert loki_login.before_up(jctx, "loki", "web_password", "new-value") is True
        assert files["loki-login.cred"] == b"new-value" and writes == [("loki-login.cred", True)]
        assert loki_login.before_up(jctx, "loki", "web_password", "new-value") is False  # same bytes


def test_without_alloys_lock_the_copy_is_left_to_the_links_sync_and_nothing_raises(monkeypatch, held) -> None:
    jctx, files, writes = _fake_alloy(monkeypatch, b"old-value")
    with held("network", "app:loki"):  # Alloy installed after the job took its locks
        assert loki_login.before_up(jctx, "loki", "web_password", "new-value") is False
    assert writes == [] and files["loki-login.cred"] == b"old-value"


def test_the_rotation_job_declares_alloys_lock_for_lokis_login_only(monkeypatch, held) -> None:
    from types import SimpleNamespace

    from stackhull.lifecycle import records, rotate, shared_vpn

    monkeypatch.setattr(shared_vpn, "lock_names", lambda rt, apps: [])
    rt = SimpleNamespace(db=None)
    monkeypatch.setattr(records, "installed_apps", lambda db: {"loki", "alloy"})
    names = rotate._rotate_lock({"app": "loki", "secret": "web_password"}, rt)
    assert sorted(names) == sorted(ROTATION_LOCKS)
    with held(*names):  # taken in one canonical-order request: no LockOrderError
        pass
    assert rotate._rotate_lock({"app": "loki", "secret": "web_password_hash"}, rt) == ["network", "app:loki"]
    assert rotate._rotate_lock({"app": "prometheus", "secret": "web_password"}, rt) == ["network", "app:prometheus"]
    monkeypatch.setattr(records, "installed_apps", lambda db: {"loki"})
    assert rotate._rotate_lock({"app": "loki", "secret": "web_password"}, rt) == ["network", "app:loki"]


def test_only_the_loki_login_and_an_existing_alloy_copy_are_written(monkeypatch, held) -> None:
    jctx, files, writes = _fake_alloy(monkeypatch, None)
    with held(*ROTATION_LOCKS):
        assert loki_login.before_up(jctx, "loki", "web_password", "new-value") is False  # Alloy has no login copy
        assert loki_login.before_up(jctx, "prometheus", "web_password", "new-value") is False
        assert loki_login.before_up(jctx, "loki", "web_password_hash", "x") is False
    assert writes == [] and files == {}


def test_a_failure_leaves_alloy_to_the_links_sync_and_never_logs_the_value(monkeypatch, caplog, held) -> None:
    from stackhull.lifecycle import hookctx

    jctx, _files, _writes = _fake_alloy(monkeypatch, b"old-value")
    monkeypatch.setattr(hookctx, "build_context", lambda *a, **k: (_ for _ in ()).throw(OSError("boom")))
    with held(*ROTATION_LOCKS):
        assert loki_login.before_up(jctx, "loki", "web_password", "secret-new-value") is False
    assert "secret-new-value" not in caplog.text
