"""Planning tags (``WP-n`` / ``ADR-n``) must not reach anything an operator can read or that is written to a host.

Comments and docstrings are out of scope here; executed string literals, the published docs and the install
script are in scope.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# the pinned helper-image table carries an internal owner column that no command prints; only those exact
# owner values are exempt, not every literal in the file
OWNER_FILE = "src/stackhull/docker/images.py"
OWNER_VALUE = re.compile(r"WP-\d{2,3}[a-z]?")
TAG = re.compile(r"\b(?:WP|ADR)-\d+")


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                ids.add(id(body[0].value))
    return ids


def test_no_executed_string_literal_in_src_carries_a_planning_tag():
    hits: list[str] = []
    for path in sorted((ROOT / "src" / "stackhull").rglob("*.py")):
        owner_file = path.relative_to(ROOT).as_posix() == OWNER_FILE
        tree = ast.parse(path.read_text(encoding="utf-8"))
        skip = _docstring_nodes(tree)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip
                    and TAG.search(node.value)):  # fmt: skip
                if owner_file and OWNER_VALUE.fullmatch(node.value):
                    continue
                hits.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not hits, "planning tags in string literals: " + ", ".join(hits)


def test_the_published_docs_and_installer_carry_no_planning_tag():
    hits: list[str] = []
    files = [*sorted((ROOT / "docs").rglob("*.md")), ROOT / "install.sh"]
    for path in files:
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if TAG.search(line):
                hits.append(f"{path.relative_to(ROOT)}:{n}")
    assert not hits, "planning tags in docs: " + ", ".join(hits)
