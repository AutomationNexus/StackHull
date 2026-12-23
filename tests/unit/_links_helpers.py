"""Builders for the link tests: the three ``link*`` fixture apps in a real runtime."""

from __future__ import annotations

import shutil
from contextlib import contextmanager
from pathlib import Path

from _lifecycle_helpers import StubCtx, make_runtime

from stackhull.core.mountinfo import MountRequirement, app_mount_key
from stackhull.lifecycle import records
from stackhull.lifecycle.health import ProbeResult

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "apps"


class LinkCtx(StubCtx):
    """A ``StubCtx`` with the job-context bits the reconciler uses."""

    job_id = 1

    def __init__(self, runtime):
        super().__init__(runtime)
        self.emitted: set[str] = set()
        self.locks: list[tuple[str, ...]] = []

    @contextmanager
    def locked(self, *names):
        """Record the lock names a unit of work asked for."""
        self.locks.append(names)
        yield


def link_runtime(state_dir, tmp_path, *apps, installed=None):
    """A runtime whose registry holds the named fixture apps; ``installed`` (default all) are installed."""
    root = tmp_path / "linkapps"
    for app in apps:
        shutil.copytree(FIXTURES / app, root / app, dirs_exist_ok=True)
    rt = make_runtime(state_dir, root)
    reload(rt, root)
    for app in installed if installed is not None else apps:
        install(rt, app)
    return rt


def reload(rt, root):
    """Re-read the apps under ``root`` and let their ``hooks.py`` load from there (not the package)."""
    from stackhull.lifecycle import hookctx
    from stackhull.lifecycle.hooks import HookLoader

    rt.registry = type(rt.registry).load(root)
    hookctx._LOADERS[rt.registry] = HookLoader(rt.registry, root=root.resolve())


def install(rt, app_id):
    """Mark ``app_id`` installed (no deploy) and seed its declared secrets."""
    records.upsert_app(rt.db, app_id, options={}, exposure="lan", auth_mode="sso")
    records.mark_installed(rt.db, app_id, 1)
    for spec in rt.registry.get(app_id).secrets:
        rt.secrets.set(f"{app_id}.{spec.name}", f"{app_id}-{spec.name}-value", kind=spec.kind, owner_app=app_id)


def healthy(monkeypatch, reconcile, bad=()):
    """Every probe answers ok, except for the apps in ``bad``."""
    monkeypatch.setattr(
        reconcile, "probe_once",
        lambda m, rt, *a: ProbeResult(m.id not in bad, "down" if m.id in bad else "ok", "main"),
    )


def rows(rt):
    return [dict(r) for r in rt.db.connection().execute("SELECT * FROM links ORDER BY id")]


def own_data_source(env, app, path):
    """Declare ``path`` as ``app``'s own data source (copied in, so a Windows test path skips the POSIX check)."""
    need = MountRequirement(policy="optional_external").model_copy(update={"path": str(path)})
    mounts = {app_mount_key(app, "main", "/homeserver/data"): need}
    paths = env.rt.settings.paths.model_copy(update={"mounts": mounts})
    env.rt.settings = env.rt.settings.model_copy(update={"paths": paths})
