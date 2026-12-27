"""The session hook that watches requests StackHull waits for in other projects."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[2] / ".claude" / "hooks"

if not (HOOKS / "upstream_waits.py").is_file():
    pytest.skip(".claude/hooks absent (stripped on main)", allow_module_level=True)

_spec = importlib.util.spec_from_file_location("upstream_waits", HOOKS / "upstream_waits.py")
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)

WAIT = {"repo": "a/b", "issue": 5, "release": "v1", "waiting_for": "X.", "then": "Y."}


def _get(state="open", comments=0, tag="v1"):
    def get(path):
        if path.endswith("/issues/5"):
            return {"state": state, "comments": comments, "state_reason": "completed"}
        return {"tag_name": tag}

    return get


def test_silent_while_nothing_moved():
    assert hook.check([WAIT], _get()) == []


@pytest.mark.parametrize(
    ("kwargs", "text"),
    [
        ({"state": "closed"}, "closed (completed)"),
        ({"comments": 2}, "2 comment(s)"),
        ({"tag": "v2"}, "release v2 is out"),
    ],
)
def test_reports_what_moved(kwargs, text):
    (line,) = hook.check([WAIT], _get(**kwargs))
    assert text in line and "Then: Y." in line


def test_a_failed_request_is_not_nothing_new():
    def get(path):
        raise OSError("offline")

    (line,) = hook.check([WAIT], get)
    assert "not checked" in line


def test_end_saves_and_start_shows_it(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(hook, "saved_path", lambda: tmp_path / "saved.json")
    monkeypatch.setattr(hook, "check", lambda waits: ["a/b#5: news"])
    assert hook.main("end") == 0
    assert capsys.readouterr().out == ""
    monkeypatch.setattr(hook, "check", lambda waits: pytest.fail("start must use the saved answer"))
    assert hook.main("start") == 0
    assert "a/b#5: news" in capsys.readouterr().out


def test_the_list_and_the_settings_are_complete():
    waits = json.loads((HOOKS / "upstream-waits.json").read_text(encoding="utf-8"))
    assert all(set(w) == set(WAIT) for w in waits)
    hooks = json.loads((HOOKS.parent / "settings.json").read_text(encoding="utf-8"))["hooks"]
    for event, mode in (("SessionEnd", "end"), ("SessionStart", "start")):
        (command,) = [h["command"] for group in hooks[event] for h in group["hooks"]]
        assert command.endswith(f'upstream_waits.py" {mode}')
