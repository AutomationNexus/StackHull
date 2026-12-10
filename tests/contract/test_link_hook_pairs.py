"""Every bundled ``link_<cap>`` hook has a matching ``unlink_<cap>`` in the same module.

Without the pair the reconciler cannot remove what the link created: turning the link off would leave the
app-side entry behind while the panel says it will be deleted. The pairing is a contract of a bundled hooks module,
so it is checked for every app that ships one, not only for the app a change touches.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from stackhull.apps.manifest import load_manifest
from stackhull.lifecycle.hooks import hook_name_for

BUNDLED = Path(__file__).parents[2] / "src" / "stackhull" / "apps"


def functions_of(path: Path) -> set[str]:
    """The module-level function names a hooks file defines (no import: hooks are loaded by location)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}


def bundled_pairs() -> list[pytest.ParameterSet]:
    """One case per ``link_<cap>`` a bundled manifest's hooks define, and the ``unlink_<cap>`` it must pair with."""
    cases = []
    for app in sorted(p for p in BUNDLED.iterdir() if p.is_dir()):
        manifest, hooks = app / "app.yml", app / "hooks.py"
        if not manifest.is_file() or not hooks.is_file():
            continue
        defined = functions_of(hooks)
        for c in load_manifest(manifest).consumes:
            link = hook_name_for(str(c.capability), "link")
            if link in defined:
                cap = str(c.capability)
                cases.append(pytest.param(app.name, cap, hook_name_for(cap, "unlink"), id=f"{app.name}-{cap}"))
    return cases


@pytest.mark.parametrize("app,capability,unlink_hook", bundled_pairs())
def test_every_link_hook_has_a_matching_unlink_hook(app, capability, unlink_hook):
    assert unlink_hook in functions_of(BUNDLED / app / "hooks.py"), (
        f"{app} declares a link_{capability.replace(':', '_')} hook but ships no {unlink_hook}: turning the link "
        f"off would leave what it created in {app}"
    )


def test_the_pairing_check_finds_the_bundled_hooks():
    # a moved apps tree must fail loudly here, not pass with every case silently gone
    assert len(bundled_pairs()) >= 20
