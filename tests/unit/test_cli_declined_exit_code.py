"""A confirmation answered no exits 2 and sends nothing, the same for every verb."""

from __future__ import annotations

import pytest
from test_cli_client import Fake, run_with

from stackhull.cli import commands

ASKED_FIRST = [  # verbs that ask before any call
    ("notify", "channels", "rm", "ops"),
    ("custom", "rm", "myapp"),
    ("cert", "rm", "lan"),
    ("auth", "totp", "disable"),
    ("credentials", "rotate", "alpha", "api_key"),
]


@pytest.mark.parametrize("argv", ASKED_FIRST, ids=[" ".join(a[:2]) for a in ASKED_FIRST])
def test_answering_no_exits_2_and_sends_nothing(cli, monkeypatch, capsys, argv):
    monkeypatch.setattr(commands._common, "interactive", lambda: True)
    asked = []
    monkeypatch.setattr("builtins.input", lambda prompt="": asked.append(prompt) or "n")
    fake = Fake({})
    assert run_with(cli, fake, *argv) == 2
    assert len(asked) == 1 and fake.calls == []


@pytest.mark.parametrize("argv", ASKED_FIRST, ids=[" ".join(a[:2]) for a in ASKED_FIRST])
def test_off_a_terminal_without_yes_exits_2_and_sends_nothing(cli, argv):
    fake = Fake({})
    assert run_with(cli, fake, *argv) == 2
    assert fake.calls == []


def test_declined_is_the_usage_exit_code():
    assert commands._common.DECLINED == 2
