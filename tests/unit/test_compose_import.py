"""Phase 5: a docker-compose file read into custom-app drafts (and the route that serves it)."""

from __future__ import annotations

import pytest
from _api_helpers import make_api

from stackhull.apps.compose_import import ComposeError, drafts

BASIC = """
services:
  app:
    image: ghcr.io/example/app:1.2.3
    ports:
      - "8088:80"
    environment:
      - TZ=Europe/London
      - EMPTY
    volumes:
      - /srv/app:/data
    cap_add: [NET_ADMIN]
"""


def one(text: str) -> dict:
    got = drafts(text)
    assert len(got["services"]) == 1
    return got["services"][0]["draft"]


def test_a_plain_service_maps_every_field_the_form_has():
    d = one(BASIC)
    assert d["slug"] == "app" and d["image"] == "ghcr.io/example/app" and d["tag"] == "1.2.3"
    assert d["runs_as"] == "image" and d["web_port"] == 80 and d["network_mode"] is None
    assert d["ports"] == [{"container": 80, "host": 8088, "proto": "tcp"}]
    assert d["mounts"] == [{"kind": "host", "source": "/srv/app", "target": "/data", "read_only": False}]
    assert d["env"] == [{"name": "TZ", "secret": False, "value": "Europe/London"},
                        {"name": "EMPTY", "secret": False, "value": ""}]
    assert d["cap_add"] == ["NET_ADMIN"]


def test_the_long_syntax_reads_the_same_as_the_short_one():
    d = one("""
services:
  app:
    image: linuxserver/sonarr
    environment:
      TZ: Europe/London
    volumes:
      - type: bind
        source: /srv/config
        target: /config
        read_only: true
    ports:
      - target: 8989
        published: 9000
        protocol: tcp
""")
    assert d["tag"] == "latest" and d["runs_as"] == "lsio"
    assert d["env"] == [{"name": "TZ", "secret": False, "value": "Europe/London"}]
    assert d["mounts"][0]["read_only"] is True
    assert d["ports"] == [{"container": 8989, "host": 9000, "proto": "tcp"}]


def test_a_named_volume_is_dropped_and_said_so():
    got = drafts("""
services:
  app: {image: example/app, volumes: ["config:/config"]}
""")
    assert got["services"][0]["draft"]["mounts"] == []
    assert "config" in got["services"][0]["warnings"][0]


def test_a_variable_value_is_left_empty_for_the_operator():
    got = drafts("""
services:
  app: {image: example/app, environment: ["TOKEN=${TOKEN}"]}
""")
    assert got["services"][0]["draft"]["env"][0]["value"] == ""
    assert "TOKEN" in got["services"][0]["warnings"][0]


def test_a_digest_is_not_carried_and_a_range_or_random_port_is_dropped():
    got = drafts("""
services:
  app:
    image: example/app@sha256:0123456789abcdef0123456789abcdef
    ports: ["8000-8005:8000-8005", "8080", "53:53/udp"]
""")
    d = got["services"][0]["draft"]
    assert d["image"] == "example/app"
    assert d["ports"] == [{"container": 8080, "host": None, "proto": "tcp"},
                          {"container": 53, "host": 53, "proto": "udp"}]
    assert any("digest" in w for w in got["services"][0]["warnings"])
    assert any("range" in w for w in got["services"][0]["warnings"])


def test_host_networking_drops_the_published_ports():
    got = drafts("""
services:
  app: {image: example/app, network_mode: host, ports: ["8080:80"]}
""")
    assert got["services"][0]["draft"]["network_mode"] == "host"
    assert got["services"][0]["draft"]["ports"] == []


def test_a_build_only_service_and_a_second_service_are_each_explained():
    got = drafts("""
services:
  built: {build: .}
  app: {image: example/app}
""")
    assert [s["service"] for s in got["services"]] == ["app"]
    assert any("built" in w for w in got["warnings"])
    assert any("2 services" in w for w in got["warnings"])


@pytest.mark.parametrize("text", ["", "not: [a compose file", "services: []", "services: {}"])
def test_text_that_is_not_a_compose_file_is_a_clear_error(text):
    with pytest.raises(ComposeError):
        drafts(text)


def test_too_many_services_is_refused():
    many = "services:\n" + "".join(f"  s{i}: {{image: example/app{i}}}\n" for i in range(51))
    with pytest.raises(ComposeError, match="51 services"):
        drafts(many)


def test_the_route_answers_drafts_and_a_422_for_garbage(cli):
    api = make_api(cli)
    ok = api.client().post("/api/custom-apps/import", json={"compose": BASIC})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["services"][0]["service"] == "app"
    assert body["services"][0]["draft"]["image"] == "ghcr.io/example/app"
    bad = api.client().post("/api/custom-apps/import", json={"compose": "not: [yaml"})
    assert bad.status_code == 422 and bad.json()["code"] == "validation_error"
