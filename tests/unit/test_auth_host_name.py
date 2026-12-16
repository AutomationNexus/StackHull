"""The public setup probe carries one extra string: the host name the panel puts in the browser tab title."""

from __future__ import annotations

import socket
from types import SimpleNamespace

from _api_helpers import make_api
from _auth_helpers import Browser

from stackhull.api.routers.auth import host_name


def _rt(name):
    return SimpleNamespace(settings=SimpleNamespace(site=SimpleNamespace(name=name)))


def test_the_operator_site_name_wins():
    assert host_name(_rt("node-a")) == "node-a"


def test_the_machine_hostname_is_the_fallback(monkeypatch):
    monkeypatch.setattr(socket, "gethostname", lambda: "box-1")
    assert host_name(_rt(None)) == "box-1"


def test_control_characters_are_stripped_and_the_length_capped():
    assert host_name(_rt("no\x00de\n-a\x7f")) == "node-a"
    assert host_name(_rt("x" * 200)) == "x" * 63


def test_an_unusable_name_is_none(monkeypatch):
    monkeypatch.setattr(socket, "gethostname", lambda: "\x01 ")
    assert host_name(_rt(None)) is None


def test_the_probe_answers_without_a_session(cli, monkeypatch):
    monkeypatch.setattr(socket, "gethostname", lambda: "node-a")
    api = make_api(cli)
    body = Browser(api).client.get("/api/auth/setup").json()
    assert body == {"setup_required": True, "host_name": "node-a"}

