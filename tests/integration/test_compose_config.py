"""Every golden compose file is accepted by ``docker compose config`` (in memory only)."""

import json
import subprocess
from pathlib import Path

import pytest

EXPECTED = Path(__file__).parents[1] / "golden" / "expected"
DUMMY = "dummy$HOME$$x"  # a '$' must come back unchanged from the .env file
# `compose config` re-escapes every literal '$' as '$$' in its output (Compose >= 2.2x), so the
# value may come back in that form. Either way $HOME was not interpolated.
DUMMY_FORMS = {DUMMY, DUMMY.replace("$", "$$")}

pytestmark = pytest.mark.docker


@pytest.mark.parametrize("case", ["heimdall", "heimdall-adopted", "goldenfix"])
def test_compose_config_accepts_golden(case, tmp_path):
    (tmp_path / "compose.yml").write_bytes((EXPECTED / case / "compose.yml").read_bytes())
    names = (EXPECTED / case / "env.vars").read_text().split()
    lines = "".join(f"{n.split('=')[0]}='{DUMMY}'\n" for n in names)
    (tmp_path / ".env").write_text(lines)
    (tmp_path / ".env").chmod(0o600)
    # stdout holds interpolated secrets: parse it here, never print or log it
    out = subprocess.run(
        ["docker", "compose", "--project-directory", str(tmp_path), "config", "--format", "json"],
        capture_output=True,
        check=True,
        timeout=60,
    ).stdout
    parsed = json.loads(out)
    assert parsed["name"] == f"hull-{case.removesuffix('-adopted')}"
    if names:
        env = parsed["services"][case.removesuffix("-adopted")]["environment"]
        assert DUMMY_FORMS & set(env.values())
