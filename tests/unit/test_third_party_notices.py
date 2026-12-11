"""The third-party notices file exists, names every runtime npm dependency and is packaged."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_notices_name_every_runtime_dependency_and_licence():
    text = (ROOT / "NOTICES").read_text(encoding="utf-8")
    deps = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))["dependencies"]
    missing = [d for d in deps if d not in text]
    assert not missing, missing
    for needle in ("SIL Open Font License", "ISC License", "Apache License 2.0", "MIT License", "Lucide"):
        assert needle in text


def test_notices_travel_in_the_wheel_metadata_and_the_sdist():
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "NOTICES" in cfg["project"]["license-files"]
    assert "NOTICES" in cfg["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]
