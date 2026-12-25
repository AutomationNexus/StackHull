"""The login-policy checks are registered wherever the runtime is imported, the CLI doctor included.

The checks register on import of ``stackhull.lifecycle.login_policy``. The panel's doctor imported it through the
API lifespan while the CLI process did not, so ``hull doctor`` silently omitted two documented checks. The import is
asserted in a fresh interpreter: inside a shared pytest process another test's import would register the checks and
hide the gap.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"

IDS = ("auth.login_policy", "edge.lan_without_login", "apps.plain_secrets")


def test_importing_the_runtime_registers_the_login_policy_checks():
    probe = (
        "import stackhull.core.runtime\n"
        "from stackhull.core import checks\n"
        f"print(*(cid in checks._REGISTRY for cid in {IDS!r}))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        cwd=str(SRC.parent),
        env={**os.environ, "PYTHONPATH": str(SRC)},
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["True"] * len(IDS), done.stderr
