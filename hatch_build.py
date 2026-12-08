"""Hatchling build hook: bundle the React dashboard SPA into the wheel.

The dashboard source lives in ``frontend/`` (React/Vite); its built output is NOT committed
(VCS-ignored). This hook runs ``npm ci && npm run build`` at wheel-build time and force-includes
``frontend/dist`` as ``stackhull/web/static`` — so every wheel ships a working dashboard
(PyPI, ``pip install .`` from a clone, or ``python -m build``) without committing build artifacts.

Graceful by design — it never breaks a Node-less build:
- no ``frontend/`` dir (stripped tree) -> nothing to do; the committed placeholder
  ``web/static/index.html`` ships and the JSON API still serves.
- ``npm`` unavailable (e.g. the editable ``pip install -e .`` the pytest CI leg uses — no Node)
  -> skip the build; the placeholder ships. A dev builds the SPA once with
  ``npm --prefix frontend run build`` (the placeholder page says so).
- ``frontend/dist`` already built and ``CS_FORCE_SPA_BUILD`` unset -> reuse it (fast editable
  re-installs); set ``CS_FORCE_SPA_BUILD=1`` to force a rebuild.
"""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class CustomBuildHook(BuildHookInterface):
    """Hatchling build hook that bundles the built SPA (or a placeholder) into the wheel."""

    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict) -> None:
        """Build the SPA when possible and force-include it (or the placeholder) in the wheel.

        Parameters
        ----------
        version : str
            The target build version (unused).
        build_data : dict
            Hatchling build data; its ``force_include`` map is populated.
        """
        root = pathlib.Path(self.root)
        frontend = root / "frontend"
        dist = frontend / "dist"
        if not frontend.is_dir():
            return  # no SPA source in this tree → ship the committed placeholder

        npm = shutil.which("npm")
        if npm and (not dist.is_dir() or os.environ.get("CS_FORCE_SPA_BUILD")):
            print("hatch_build: building dashboard SPA (npm ci && npm run build)", file=sys.stderr)
            subprocess.run([npm, "ci"], cwd=str(frontend), check=True)
            subprocess.run([npm, "run", "build"], cwd=str(frontend), check=True)

        # web/static/index.html is excluded from default wheel selection (see pyproject) so the
        # hook is the SOLE provider — the built SPA when available, else the committed placeholder.
        force = build_data.setdefault("force_include", {})
        if dist.is_dir():
            force[str(dist)] = "stackhull/web/static"          # built index.html + hashed assets
        else:
            placeholder = root / "src" / "stackhull" / "web" / "static" / "index.html"
            if placeholder.is_file():
                force[str(placeholder)] = "stackhull/web/static/index.html"
            print("hatch_build: Node/npm not found and frontend/dist absent — shipping the placeholder "
                  "dashboard (run `npm --prefix frontend run build` for the full UI).", file=sys.stderr)
