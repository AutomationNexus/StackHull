"""docs/cli.md names the verbs that work with the service stopped; each one must really run without it."""

from __future__ import annotations

import re
from pathlib import Path

from stackhull.cli import commands

DOC = Path(__file__).resolve().parents[2] / "docs" / "cli.md"
# the verbs whose service-free path is one mode only: main() runs that mode in-process, the rest through the API
IN_PROCESS_MODES = {"migrate": "--dry-run", "backup": "--manager"}


def _host_side_sentence() -> str:
    text = " ".join(DOC.read_text(encoding="utf-8").split())
    return text.split("so they need the service running;", 1)[1].split("work on the host directly", 1)[0]


def test_every_verb_the_docs_call_host_side_runs_without_the_service():
    named = re.findall(r"`hull ([^`]+)`", _host_side_sentence())
    assert named, "the host-side sentence of docs/cli.md was not found"
    for text in named:
        verb = text.split()[0]
        if verb in commands.CLIENT_HANDLERS:  # through the API, unless the named mode is special-cased
            assert IN_PROCESS_MODES.get(verb, "\0") in text, f"`cs {text}` needs the running service"


def test_self_update_is_not_listed_as_host_side():
    assert "self-update" in commands.CLIENT_HANDLERS
    assert "self-update" not in _host_side_sentence()
