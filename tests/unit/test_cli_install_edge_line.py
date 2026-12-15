"""``hull install`` prints the edge line from the preview's ``edge`` block, and only when the install needs the edge."""

from __future__ import annotations

import argparse

import pytest

from stackhull.cli.commands import apps


class Client:
    def __init__(self, edge):
        self.preview = {"missing_requires": [], "installed": False, "edge": edge}

    def post(self, path, body=None, **kw):
        return self.preview if path.endswith("/preview") else {"id": 1}


def run(edge, capsys, monkeypatch):
    monkeypatch.setattr(apps, "_show_job", lambda *a, **k: 0)
    ns = argparse.Namespace(app="web", secret=[], yes=False, yes_risk=False, no_wait=False)
    assert apps.install(Client(edge), ns) == 0
    return capsys.readouterr().out


@pytest.mark.parametrize(("edge", "expected"), [
    ({"needed": True, "state": "running", "action": "none", "reason": None}, "edge (Traefik): running"),
    ({"needed": True, "state": "absent", "action": "install", "reason": "Traefik is not installed"},
     "edge (Traefik): will be installed and started first"),
    ({"needed": True, "state": "stopped", "action": "start", "reason": "Traefik is stopped"},
     "edge (Traefik): will be installed and started first"),
    ({"needed": True, "state": "unhealthy", "action": "repair", "reason": "the edge ports are taken: 80"},
     "edge (Traefik): not running: the edge ports are taken: 80; run `hull edge repair` or install with --exposure lan"),
])
def test_the_edge_line_follows_the_preview(edge, expected, capsys, monkeypatch):
    assert expected in run(edge, capsys, monkeypatch)


def test_nothing_is_printed_when_the_edge_is_not_needed(capsys, monkeypatch):
    out = run({"needed": False, "state": "not_needed", "action": "none", "reason": None}, capsys, monkeypatch)
    assert "edge (Traefik)" not in out
