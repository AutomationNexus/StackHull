"""Builders for the hook tests: a tmp apps dir with a manifest and a ``hooks.py``."""

from __future__ import annotations

import shutil
import textwrap
from pathlib import Path
from types import SimpleNamespace

from stackhull.apps.manifest import parse_manifest
from stackhull.apps.registry import Registry
from stackhull.lifecycle.hookctx import AppView, HookContext, PathsView, SettingsView
from stackhull.lifecycle.hooks import HookLoader

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "apps"


def make_app(root: Path, app_id: str, hooks: str | None, **manifest) -> HookLoader:
    """Copy ``hookdemo`` to ``root/<app_id>`` under a new id; replace or drop its ``hooks.py``."""
    dest = root / app_id
    shutil.copytree(FIXTURES / "hookdemo", dest)
    text = (dest / "app.yml").read_text(encoding="utf-8").replace("id: hookdemo", f"id: {app_id}")
    for key, value in manifest.items():
        text = text.replace(key, value)
    (dest / "app.yml").write_text(text, encoding="utf-8")
    if hooks is None:
        (dest / "hooks.py").unlink()
    else:
        (dest / "hooks.py").write_text(textwrap.dedent(hooks), encoding="utf-8")
    m = parse_manifest(text, f"{app_id}/app.yml")
    return HookLoader(Registry([m]), root=root)


class Spy:
    """Collects audit rows and log lines for a context."""

    def __init__(self):
        self.rows, self.lines = [], []


def make_ctx(app_id="hookdemo", *, mode="install", stage=None, spy=None):
    """A bare ``HookContext`` with recording sinks (no accessors attached)."""
    spy = spy or Spy()
    app = AppView(app_id, app_id, {}, "lan", 8080)
    settings = SettingsView("example.com", "/c", "/d", 1000, 1000, "002", "stackhull")
    ctx = HookContext(
        app, settings, PathsView(Path("/s"), None), mode=mode, stage=stage, dry_run=False, link=None,
        log=spy.lines.append, record=lambda a, d: spy.rows.append((a, d)),
    )
    return ctx, spy


def fake_store(**values):
    """A minimal secret store: ``get`` returns ``Secret``-like objects, ``set`` records."""
    from stackhull.core.secrets import Secret, SecretNotFound

    box = SimpleNamespace(values=dict(values), sets=[], marks=[])

    def get(name):
        if name not in box.values:
            raise SecretNotFound(name)
        return Secret(name, box.values[name])

    box.get = get
    box.set = lambda name, value, **kw: (box.values.__setitem__(name, value), box.sets.append((name, kw)))
    box.mark = lambda name, in_use, **kw: (box.marks.append((name, in_use)), True)[1]
    return box
