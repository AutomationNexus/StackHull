"""Operator-facing text names the product StackHull and the predecessor by its package line only.

The predecessor is the ``cognitivesystems`` package's 1.x line, so display text never applies this
product's name and a version to it ("Stackhull v1 ..."), and the retired two-letter tag never stands
for the product in text a person reads.

Only display surfaces are scanned:

* bundled manifest strings (parsed YAML values: checklist titles, notes, reasons) - a YAML comment is
  not part of a scalar, so comments can never match;
* Python string literals that are not docstrings (docstrings and comments are excluded);
* doc prose and the packaged release notes, outside fenced code blocks;
* panel sources, outside ``//`` and ``/* ... */`` comments (only the two generated API files are
  excluded: they are derived from the backend strings this scan already reads; the other ``api``
  modules are hand-written and scanned).

Exact-match marker strings that must keep the tag (the managed-entry ``(CS)`` suffix and the
crossseed block sentinel) are listed with a reason each: every one is a parsed ownership marker,
not prose. Allow-listed substrings are removed before the check, so a new prose tag on the same line
still fails.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "src" / "stackhull"
APPS = PKG / "apps"
DOCS = ROOT / "docs"
PANEL = ROOT / "frontend" / "src"
NOTES = PKG / "updates" / "release_notes.md"

TAG = re.compile(r"(?<![A-Za-z0-9_\-./])CS(?![A-Za-z0-9_\-])")
OLD_NAME = re.compile(r"Stack[hH]ull v1")

# (path relative to the repo, substring on the line or in the literal) -> why the tag may stay.
ALLOWED: dict[tuple[str, str], str] = {
    ("README.md", "<Provider> (CS)"): "the managed-entry name suffix shown in servarr UIs; a parsed marker",
    ("docs/apps.md", "`Lidarr (CS)`"): "the same managed-entry name",
    ("docs/apps.md", "`SABnzbd (CS)`"): "the same managed-entry name",
    ("docs/apps.md", "<App> (CS)"): "the same managed-entry name",
    ("docs/capabilities.md", "<Provider> (CS)"): "the same managed-entry name",
    ("src/stackhull/apps/profilarr/hooks.py", "(CS)"): "the managed-entry suffix; an exact-match parse",
    ("src/stackhull/apps/profilarr/pcd.py", "(CS)"): "the managed-entry suffix; an exact-match parse",
    ("src/stackhull/apps/prowlarr/hooks.py", "(CS)"): "the managed-entry suffix; an exact-match parse",
    ("src/stackhull/apps/sonarr/hooks.py", "(CS)"): "the managed-entry suffix; an exact-match parse",
    ("src/stackhull/links/crossseed.py", "CS MANAGED"): "the config.js block sentinel the splitter parses",
    ("src/stackhull/links/servarr.py", "(CS)"): "the managed-entry suffix; an exact-match parse",
    ("src/stackhull/migrate/v1_probes.py", "(CS)"): "the managed-entry suffix; an exact-match parse",
}

Hit = tuple[str, str, str]  # (path, location, text)


def _allowed(rel: str) -> tuple[str, ...]:
    return tuple(sub for (path, sub) in ALLOWED if path == rel)


def _check(rel: str, where: str, text: str) -> list[Hit]:
    rest = text
    for sub in _allowed(rel):
        rest = rest.replace(sub, "")
    if TAG.search(rest) or OLD_NAME.search(rest):
        return [(rel, where, " ".join(text.split())[:160])]
    return []


def _scalars(value: object, trail: str) -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield trail, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _scalars(item, f"{trail}.{key}" if trail else str(key))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _scalars(item, f"{trail}[{i}]")


def manifest_rows() -> list[Hit]:
    rows: list[Hit] = []
    for path in sorted(APPS.glob("*/app*.yml")):
        rel = path.relative_to(ROOT).as_posix()
        for key, value in _scalars(yaml.safe_load(path.read_text(encoding="utf-8")), ""):
            rows += _check(rel, key, value)
    return rows


def _docstrings(tree: ast.Module) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                ids.add(id(body[0].value))
    return ids


def _python_literals() -> Iterator[tuple[str, int, str]]:
    """Yield ``(module path, line, literal)`` for every string constant that is not a docstring."""
    for path in sorted(PKG.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        docs = _docstrings(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
                yield rel, node.lineno, node.value


def python_rows() -> list[Hit]:
    rows: list[Hit] = []
    for rel, line, literal in _python_literals():
        match = TAG.search(literal) or OLD_NAME.search(literal)
        where = str(line + literal[: match.start()].count("\n")) if match else str(line)
        rows += _check(rel, where, literal)
    return rows


def _prose_lines(text: str) -> Iterator[tuple[int, str]]:
    """Yield ``(line number, line)`` outside Markdown fenced code blocks."""
    fenced = False
    for number, line in enumerate(text.splitlines(), 1):
        if line.strip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if not fenced:
            yield number, line


def markdown_rows() -> list[Hit]:
    rows: list[Hit] = []
    files = [ROOT / "README.md", NOTES, *sorted(DOCS.rglob("*.md"))]
    for path in files:
        rel = path.relative_to(ROOT).as_posix()
        for number, line in _prose_lines(path.read_text(encoding="utf-8")):
            rows += _check(rel, str(number), line)
    return rows


def _strip_js_comments(text: str) -> Iterator[tuple[int, str]]:
    in_block = False
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw
        if in_block:
            end = line.find("*/")
            if end == -1:
                continue
            line, in_block = line[end + 2:], False
        while True:
            start = line.find("/*")
            if start == -1:
                break
            end = line.find("*/", start + 2)
            if end == -1:
                line, in_block = line[:start], True
                break
            line = line[:start] + line[end + 2:]
        if line.lstrip().startswith("//"):
            continue
        yield number, re.sub(r"(?<=\s)//.*$", "", line)


GENERATED_API_FILES = frozenset({"api/types.ts", "api/schema.json"})  # derived from the backend schema


def _panel_source(path: Path) -> bool:
    """Return True for a panel source the display scan reads: not a test, not one of the generated API files."""
    if path.suffix not in {".ts", ".tsx"} or ".test." in path.name or path.name.endswith(".d.ts"):
        return False
    return path.relative_to(PANEL).as_posix() not in GENERATED_API_FILES


def panel_rows() -> list[Hit]:
    rows: list[Hit] = []
    for path in sorted(PANEL.rglob("*")):
        if not _panel_source(path):
            continue
        rel = path.relative_to(ROOT).as_posix()
        for number, line in _strip_js_comments(path.read_text(encoding="utf-8")):
            rows += _check(rel, str(number), line)
    return rows


def scan() -> list[Hit]:
    return [*manifest_rows(), *python_rows(), *markdown_rows(), *panel_rows()]


def test_no_displayed_text_uses_the_retired_tag_or_the_old_product_name():
    bad = [f"{path}:{where} {text}" for path, where, text in scan()]
    assert not bad, "display text must say StackHull and name the predecessor by its package:\n" + "\n".join(bad)


def test_the_scan_reads_every_display_surface():
    """Guard against a vacuous pass: each surface is really parsed, and a known marker is reached."""
    titles = " ".join(value for _key, value in _scalars(
        yaml.safe_load((APPS / "uptime-kuma" / "app.yml").read_text(encoding="utf-8")), ""))
    assert "Installed page" in titles  # the manifest surface parses its checklist titles
    assert any("(CS)" in literal for _rel, _line, literal in _python_literals())  # the AST surface
    assert any("<Provider> (CS)" in line for _n, line in _prose_lines(
        (ROOT / "README.md").read_text(encoding="utf-8")))  # the doc surface
    assert any("The predecessor (cognitivesystems" in line for _n, line in _strip_js_comments(
        (PANEL / "pages" / "setup" / "Wizard.tsx").read_text(encoding="utf-8")))  # the panel surface
    scanned = {p.relative_to(PANEL).as_posix() for p in PANEL.rglob("*") if _panel_source(p)}
    assert "api/client.ts" in scanned and "api/types.ts" not in scanned  # only the generated files are skipped


def test_the_allow_list_has_reasons_and_still_matches():
    for (rel, sub), why in ALLOWED.items():
        assert why.strip(), (rel, sub)
        assert TAG.search(sub), (rel, sub)
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert sub in text, f"allow-list entry no longer on the page: {rel}: {sub!r}"
