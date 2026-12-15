"""Every ``hull ...`` command a doctor check's hint names exists in the CLI parser.

The modules scanned are the ones the runtime registers doctor checks from, so a new check that ships a
stale command is covered without editing a list here. A hint resolves only when each word after ``hull``
is a real subcommand (a command that has subparsers must be followed by one), a required positional is
followed by an argument, and a one-or-more positional is shown as a ``<placeholder>``.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path

import pytest

import stackhull
import stackhull.core.runtime  # noqa: F401  (registers every product check)
from stackhull.cli.parser import build_parser
from stackhull.core import checks

SRC = Path(stackhull.__file__).parent
TOKEN = r"(?:[a-z][a-z0-9-]*|<[^<>]+>|\{[^{}]+\})"
CMD = re.compile(rf"\bhull ({TOKEN}(?: {TOKEN})*)")
PLACEHOLDER = re.compile(r"^(?:<[^<>]+>|\{[^{}]+\})$")


def _subparsers(parser: argparse.ArgumentParser) -> argparse._SubParsersAction | None:
    return next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)


def _positionals(parser: argparse.ArgumentParser) -> list[argparse.Action]:
    """The positionals a hint must supply: ``?``/``*`` are optional, the rest are required."""
    return [a for a in parser._actions
            if not a.option_strings and not isinstance(a, argparse._SubParsersAction)
            and a.dest != "help" and a.nargs not in ("?", "*")]


def _resolves(words: list[str]) -> bool:
    """True when ``words`` names a real command path and carries its required arguments."""
    parser = build_parser()
    i = 0
    while i < len(words):
        sub = _subparsers(parser)
        if sub is None:
            break
        if words[i] not in sub.choices:
            return False  # an unknown word where a subcommand must be
        parser = sub.choices[words[i]]
        i += 1
    if _subparsers(parser) is not None:
        return False  # a command with subparsers, named without one
    rest = words[i:]
    plain = sum(1 for a in _positionals(parser) if a.nargs != "+")
    one_or_more = sum(1 for a in _positionals(parser) if a.nargs == "+")
    # a plain positional takes any word a hint supplies (a name or a placeholder); a `+` positional needs
    # an explicit placeholder, since one prose word cannot stand for a list of targets
    return len(rest) >= plain and sum(1 for w in rest if PLACEHOLDER.match(w)) >= one_or_more


def _docstrings(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                ids.add(id(body[0].value))
    return ids


def _strings(path: Path) -> list[str]:
    """Every string literal in the module, f-strings rewritten with ``{expression}`` values, docstrings skipped."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skip = _docstrings(tree)
    out: list[str] = []

    def visit(node: ast.AST) -> None:
        if isinstance(node, ast.JoinedStr):
            out.append("".join(
                v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else "{" + ast.unparse(v.value) + "}"
                for v in node.values))
            return
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in skip:
                out.append(node.value)
            return
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(tree)
    return out


def _hint_files() -> list[Path]:
    """The file behind every module the runtime registers a doctor check from."""
    files = set()
    for reg in checks._REGISTRY.values():
        if "doctor" not in reg.phases:
            continue
        path = getattr(sys.modules[reg.fn.__module__], "__file__", None)
        if path:
            files.add(Path(path).resolve())
    return sorted(files)


def _hints() -> list[tuple[str, str]]:
    found = []
    for path in _hint_files():
        rel = str(path.relative_to(SRC.resolve()))
        for text in _strings(path):
            for m in CMD.finditer(text):
                found.append((rel, m.group(1)))
    return found


def test_the_scan_covers_the_registered_doctor_checks() -> None:
    assert _hint_files(), "no doctor-check modules were discovered from the registry"
    assert any("doctor" in r.phases for r in checks._REGISTRY.values())


@pytest.mark.parametrize(("rel", "words"), sorted(set(_hints())))
def test_hint_command_exists(rel: str, words: str) -> None:
    tokens = words.split()
    # the prose after a command ("hull redeploy the app") is not part of it: try the longest prefix that resolves
    assert any(_resolves(tokens[:n]) for n in range(len(tokens), 0, -1)), f"{rel}: `hull {words}` is not a command"
