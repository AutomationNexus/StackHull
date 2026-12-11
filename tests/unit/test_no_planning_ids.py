"""Planning tags (``WP-n`` / ``ADR-n``) stay out of the messages people read in code, docs and the installer.

What is scanned, exactly:

* string literals in the ``.py`` files under ``src/stackhull``, docstrings excluded (Python comments are not
  string literals, so they are not scanned either);
* every line of ``docs/**/*.md`` and of ``install.sh``.

Only the ``WP-<digits>`` and ``ADR-<digits>`` shapes are matched.

What is left out, and why: text StackHull writes onto a host. That is the rendered stack files, the ``.j2``
templates and other files under ``src/stackhull/apps/*/files``, generated scripts, compose labels and anything
else that feeds a render hash. Changing one character of it changes the files on every installed host, so an
upgrade would mark those apps for redeploy or recreate their containers (the shared VPN's port-filter and
port-forward files recreate the tunnel for every member). That text keeps its wording until a release changes it
on purpose. Templates are therefore not scanned, and the few Python literals that are written onto hosts verbatim
are listed in ``HOST_WRITTEN`` by file and the start of the literal.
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
# (file, start of the literal) for literals written onto hosts as they are: changing them redeploys hosts
HOST_WRITTEN = {
    ("src/stackhull/apps/vpn.py", "#!/bin/sh\n# stackhull: gluetun's VPN_PORT_FORWARDING_UP_COMMAND"):
        "the port-forward script mounted into the shared VPN container",
    ("src/stackhull/render/port_filter.py", "# Stackhull port filter"):
        "the port-filter file header, part of the shared VPN's render hash",
}


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                ids.add(id(body[0].value))
    return ids


def _host_written(rel: str, value: str) -> tuple[str, str] | None:
    """Return the ``HOST_WRITTEN`` key this literal falls under, or None."""
    return next(((f, start) for f, start in HOST_WRITTEN if f == rel and value.startswith(start)), None)


def _literal_hits() -> list[tuple[str, int, tuple[str, str] | None]]:
    """Return ``(path, line, host-written key)`` for each non-docstring literal under ``src/stackhull`` with a tag."""
    hits: list[tuple[str, int, tuple[str, str] | None]] = []
    for path in sorted((ROOT / "src" / "stackhull").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        skip = _docstring_nodes(tree)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip
                    and TAG.search(node.value)):  # fmt: skip
                if rel == OWNER_FILE and OWNER_VALUE.fullmatch(node.value):
                    continue
                hits.append((rel, node.lineno, _host_written(rel, node.value)))
    return hits


def test_no_executed_string_literal_in_src_carries_a_planning_tag():
    hits = [f"{rel}:{line}" for rel, line, host in _literal_hits() if host is None]
    assert not hits, "planning tags in string literals: " + ", ".join(hits)


def test_every_host_written_exemption_still_matches_a_tagged_literal():
    found = {host for _rel, _line, host in _literal_hits() if host is not None}
    assert set(HOST_WRITTEN) == found, sorted(set(HOST_WRITTEN) - found)


def test_the_published_docs_and_installer_carry_no_planning_tag():
    hits: list[str] = []
    files = [*sorted((ROOT / "docs").rglob("*.md")), ROOT / "install.sh"]
    for path in files:
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if TAG.search(line):
                hits.append(f"{path.relative_to(ROOT)}:{n}")
    assert not hits, "planning tags in docs: " + ", ".join(hits)
