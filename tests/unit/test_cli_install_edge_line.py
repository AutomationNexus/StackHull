"""``hull install`` prints the edge line from the preview's ``edge`` block, and only when the install needs the edge."""

from __future__ import annotations

import argparse

import pytest

from stackhull.cli.commands import apps


class Client:
    def __init__(self, edge):
        self.preview = {"missing_requires": [], "installed": False, "edge": edge}

    def post(self, path, body=None, **kw):
        return self.preview if path.split("?")[0].endswith("/preview") else {"id": 1}


def run(edge, capsys, monkeypatch, code=0):
    monkeypatch.setattr(apps, "_show_job", lambda *a, **k: 0)
    ns = argparse.Namespace(app="web", secret=[], yes=False, yes_risk=False, no_wait=False)
    assert apps.install(Client(edge), ns) == code
    return capsys.readouterr().out


@pytest.mark.parametrize(("edge", "expected", "code"), [
    ({"needed": True, "state": "running", "action": "none", "reason": None}, "edge (Traefik): running", 0),
    ({"needed": True, "state": "absent", "action": "install", "reason": "Traefik is not installed"},
     "edge (Traefik): will be installed and started first", 0),
    ({"needed": True, "state": "stopped", "action": "start", "reason": "Traefik is stopped"},
     "edge (Traefik): will be installed and started first", 0),
    ({"needed": True, "state": "unhealthy", "action": "repair", "reason": "the edge ports are taken: 80"},
     "edge (Traefik): not running: the edge ports are taken: 80; run `hull edge repair` or install with --exposure lan",
     2),
])
def test_the_edge_line_follows_the_preview(edge, expected, code, capsys, monkeypatch):
    assert expected in run(edge, capsys, monkeypatch, code)


def test_nothing_is_printed_when_the_edge_is_not_needed(capsys, monkeypatch):
    out = run({"needed": False, "state": "not_needed", "action": "none", "reason": None}, capsys, monkeypatch)
    assert "edge (Traefik)" not in out


class Recording(Client):
    def __init__(self):
        super().__init__({"needed": False, "state": "not_needed", "action": "none", "reason": None})
        self.calls = []

    def post(self, path, body=None, **kw):
        self.calls.append((path, body))
        return super().post(path, body)


def test_exposure_goes_to_the_preview_query_and_the_install_body(monkeypatch):
    monkeypatch.setattr(apps, "_show_job", lambda *a, **k: 0)
    c = Recording()
    ns = argparse.Namespace(app="web", secret=[], yes=False, yes_risk=False, no_wait=False, exposure="lan")
    assert apps.install(c, ns) == 0
    assert c.calls[0][0] == "/api/apps/web/install/preview?exposure=lan"
    assert c.calls[1][1]["exposure"] == "lan"


def test_without_the_flag_nothing_is_sent(monkeypatch):
    monkeypatch.setattr(apps, "_show_job", lambda *a, **k: 0)
    c = Recording()
    ns = argparse.Namespace(app="web", secret=[], yes=False, yes_risk=False, no_wait=False, exposure=None)
    assert apps.install(c, ns) == 0
    assert c.calls[0][0] == "/api/apps/web/install/preview" and "exposure" not in c.calls[1][1]


def test_the_parser_takes_the_flag_and_refuses_other_values():
    from stackhull.cli.parser import build_parser
    assert build_parser().parse_args(["install", "web", "--exposure", "domain"]).exposure == "domain"
    with pytest.raises(SystemExit):
        build_parser().parse_args(["install", "web", "--exposure", "public"])


def test_a_repair_edge_stops_before_the_install_request(capsys, monkeypatch):
    monkeypatch.setattr(apps, "_show_job", lambda *a, **k: 0)
    c = Recording()
    c.preview["edge"] = {"needed": True, "state": "unhealthy", "action": "repair",
                         "reason": "Traefik is running but its health check does not answer"}  # fmt: skip
    ns = argparse.Namespace(app="web", secret=[], yes=False, yes_risk=False, no_wait=False, exposure=None)
    assert apps.install(c, ns) == 2
    out = capsys.readouterr().out
    assert "Traefik is running but its health check does not answer" in out
    assert "`hull edge repair`" in out and "--exposure lan" in out
    assert [path for path, _ in c.calls] == ["/api/apps/web/install/preview"]  # never the install POST


def test_exposure_lan_bypasses_a_repair_and_proceeds(capsys, monkeypatch):
    monkeypatch.setattr(apps, "_show_job", lambda *a, **k: 0)

    class PerExposure(Recording):
        def post(self, path, body=None, **kw):
            self.calls.append((path, body))
            if path.endswith("?exposure=lan"):
                return {"missing_requires": [], "installed": False,
                        "edge": {"needed": False, "state": "not_needed", "action": "none", "reason": None}}
            return Client.post(self, path, body, **kw)

    c = PerExposure()
    c.preview["edge"] = {"needed": True, "state": "unhealthy", "action": "repair",
                         "reason": "Traefik is running but its health check does not answer"}  # fmt: skip
    ns = argparse.Namespace(app="web", secret=[], yes=False, yes_risk=False, no_wait=False, exposure="lan")
    assert apps.install(c, ns) == 0
    assert [path for path, _ in c.calls] == ["/api/apps/web/install/preview?exposure=lan", "/api/apps/web/install"]
    assert c.calls[1][1]["exposure"] == "lan"


def test_the_edge_line_does_not_suggest_lan_when_the_app_forbids_it(capsys, monkeypatch):
    monkeypatch.setattr(apps, "_show_job", lambda *a, **k: 0)
    c = Recording()
    c.preview["exposure"] = {"allowed": ["domain"]}
    c.preview["edge"] = {"needed": True, "state": "unhealthy", "action": "repair", "reason": "port 80 is taken"}
    ns = argparse.Namespace(app="web", secret=[], yes=False, yes_risk=False, no_wait=False, exposure=None)
    assert apps.install(c, ns) == 2
    out = capsys.readouterr().out
    assert "`hull edge repair`" in out and "--exposure lan" not in out


def test_a_disallowed_exposure_is_refused_before_the_install_request(capsys, monkeypatch):
    monkeypatch.setattr(apps, "_show_job", lambda *a, **k: 0)
    c = Recording()
    c.preview["exposure"] = {"allowed": ["domain"]}
    ns = argparse.Namespace(app="web", secret=[], yes=False, yes_risk=False, no_wait=False, exposure="lan")
    assert apps.install(c, ns) == 2
    assert [path for path, _ in c.calls] == ["/api/apps/web/install/preview?exposure=lan"]
    assert "cannot be installed as lan" in capsys.readouterr().err
