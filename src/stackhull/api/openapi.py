"""Export the OpenAPI schema the SPA's TypeScript types are generated from.

``python -m stackhull.api.openapi --write`` refreshes ``frontend/src/api/schema.json``;
``--check`` exits 1 when the committed file is stale (CI runs it through the tests).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from stackhull.api.app import create_app

SCHEMA_PATH = Path(__file__).resolve().parents[3] / "frontend" / "src" / "api" / "schema.json"
FIX = "python -m stackhull.api.openapi --write && (cd frontend && npm run gen:api)"
# The committed file must not depend on the package version: "Promote dev to main" bumps
# pyproject.toml on the promote branch, which would otherwise make schema.json stale there.
SCHEMA_VERSION = "0.0.0"


def render() -> str:
    """Return the live schema as the committed file's exact text (version pinned)."""
    schema = create_app().openapi()
    schema["info"]["version"] = SCHEMA_VERSION
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """Write or check the schema file; returns the exit code."""
    parser = argparse.ArgumentParser(prog="python -m stackhull.api.openapi")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="rewrite schema.json")
    mode.add_argument("--check", action="store_true", help="exit 1 when schema.json is stale")
    args = parser.parse_args(argv)
    text = render()
    if args.write:
        SCHEMA_PATH.parent.mkdir(parents=True, exist_ok=True)
        SCHEMA_PATH.write_bytes(text.encode("utf-8"))  # LF on every platform
        return 0
    current = SCHEMA_PATH.read_text(encoding="utf-8") if SCHEMA_PATH.is_file() else None
    if current == text:
        return 0
    print(f"{SCHEMA_PATH} is out of date; run: {FIX}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
