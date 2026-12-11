"""Every ``cs ...`` command a doctor hint names exists in the CLI parser."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import pytest

import stackhull
from stackhull.cli.parser import build_parser

SRC = Path(stackhull.__file__).parent
HINT_FILES = ("dns/doctor.py", "lifecycle/switch_checks.py", "net/preflight.py")
CMD = re.compile(r"\bcs ((?:[a-z][a-z0-9-]*)(?: [a-z][a-z0-9-]*)*)")


def _subparsers(parser: argparse.ArgumentParser) -> argparse._SubParsersAction | None:
    return next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)


def _resolves(words: list[str]) -> bool:
    parser = build_parser()
    for i, word in enumerate(words):
        sub = _subparsers(parser)
        if sub is None:
            return True  # the rest are arguments of a leaf command
        if word not in sub.choices:
            return i > 0 and not sub.required  # an argument word after a command whose action is optional
        parser = sub.choices[word]
    sub = _subparsers(parser)
    return sub is None or not sub.required


def _hints() -> list[tuple[str, str]]:
    found = []
    for rel in HINT_FILES:
        text = (SRC / rel).read_text(encoding="utf-8")
        for line in text.splitlines():
            if line.lstrip().startswith(("#", '"""')) or "cs " not in line:
                continue
            for m in CMD.finditer(line):
                found.append((rel, m.group(1)))
    return found


@pytest.mark.parametrize(("rel", "words"), sorted(set(_hints())))
def test_hint_command_exists(rel, words):
    tokens = words.split()
    # the prose after a command ("cs redeploy the app") is not part of it: try the longest prefix that resolves
    assert any(_resolves(tokens[:n]) for n in range(len(tokens), 0, -1)), f"{rel}: `cs {words}` is not a command"
