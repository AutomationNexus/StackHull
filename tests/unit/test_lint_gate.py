"""WP-342 lint gate: keep ruff and pyright clean inside the existing pytest CI job.

This is a gate, not a workflow edit: it skips cleanly when the tools are not
installed (so a plain ``pip install -e .`` without the dev extra still passes) and
fails on any finding when they are. ``ruff`` and ``pyright`` are pinned in the dev
extra; ``test_ruff_pin_matches_installed`` guards that the pin equals what is run.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = ROOT / "pyproject.toml"


def _installed(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def _run(*args: str, timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *args], cwd=ROOT, capture_output=True, text=True, timeout=timeout
    )


def _pinned_ruff() -> str:
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    specs = [s for s in data["project"]["optional-dependencies"]["dev"] if s.split("=")[0].strip().lower() == "ruff"]
    assert len(specs) == 1, f"expected exactly one ruff pin in the dev extra, got {specs}"
    match = re.fullmatch(r"ruff==(.+)", specs[0].strip())
    assert match, f"ruff must be pinned exactly with ==, got {specs[0]!r}"
    return match.group(1)


@pytest.mark.skipif(not _installed("ruff"), reason="ruff is not installed (dev extra missing)")
def test_ruff_check_is_clean() -> None:
    result = _run("-m", "ruff", "check", "src", "tests", timeout=300)
    assert result.returncode == 0, f"ruff reported findings:\n{result.stdout}{result.stderr}"


@pytest.mark.skipif(not _installed("pyright"), reason="pyright is not installed (dev extra missing)")
def test_pyright_is_clean() -> None:
    result = _run("-m", "pyright", timeout=900)
    assert result.returncode == 0, f"pyright reported errors:\n{result.stdout}{result.stderr}"


@pytest.mark.skipif(not _installed("ruff"), reason="ruff is not installed (dev extra missing)")
def test_ruff_pin_matches_installed() -> None:
    pinned = _pinned_ruff()
    result = _run("-m", "ruff", "--version", timeout=120)
    assert result.returncode == 0, result.stderr
    installed = result.stdout.split()[1]
    assert pinned == installed, (
        f"pyproject pins ruff=={pinned} but the installed ruff is {installed}; the pin must track "
        "the shared CI workflow's ruff-version default (see WP-342)"
    )
