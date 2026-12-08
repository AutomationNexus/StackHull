"""WP-323a: a template reads a host port that may not be published, so the port map says so instead of guessing.

``PortMap`` is the ``ports`` a template sees. ``ports.get(key)`` is the read for a port that an exposure may leave
unpublished (it answers ``None``); ``ports[key]`` on such a port is a render error that names the app, the port and
the exposure. Plex is the one bundled app that names its own host port: it falls back to its container port.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
import yaml
from _render_helpers import ctx, digest

from stackhull.apps.registry import Registry
from stackhull.lifecycle.alloc import desired_binds
from stackhull.render.compose import render_app
from stackhull.render.files import PortMap, RenderError, load_templates, render_env_value

KEY = "32400/tcp"
READ = "{{ ports.get('32400/tcp') or '32400' }}"
REFUSED = "plex: template reads port 32400/tcp, which is not published at exposure internal"


def context(ports):
    return {"app": {"id": "plex"}, "ports": ports}


def test_a_port_map_is_a_dict_whose_get_never_raises():
    empty = PortMap(app="plex", exposure="internal")
    assert isinstance(empty, dict) and empty == {} and KEY not in empty
    assert empty.get(KEY) is None and empty.get(KEY, 1) == 1
    full = PortMap({KEY: 64209}, app="plex", exposure="lan")
    assert full[KEY] == 64209 and full.get(KEY) == 64209 and dict(full) == {KEY: 64209}


def test_indexing_a_port_that_is_not_published_names_the_app_the_port_and_the_exposure():
    with pytest.raises(RenderError) as err:
        PortMap(app="plex", exposure="internal")[KEY]
    assert str(err.value) == REFUSED
    with pytest.raises(RenderError, match="^web: template reads port 9000/udp, which is not published at exposure lan$"):
        PortMap({KEY: 64209}, app="web", exposure="lan")["9000/udp"]


def test_a_template_that_asks_gets_its_fallback_and_one_that_indexes_is_refused():
    assert render_env_value(READ, context(PortMap(app="plex", exposure="internal"))) == "32400"
    assert render_env_value(READ, context(PortMap({KEY: 64209}, app="plex", exposure="lan"))) == "64209"
    assert render_env_value("{{ ports['32400/tcp'] }}", context(PortMap({KEY: 64209}, app="plex", exposure="lan"))) == "64209"
    with pytest.raises(RenderError, match="template reads port 32400/tcp, which is not published at exposure internal"):
        render_env_value("{{ ports['32400/tcp'] }}", context(PortMap(app="plex", exposure="internal")))


@pytest.mark.parametrize(
    ("exposure", "legacy", "port"),
    [("internal", False, "32400"), ("internal", True, "64209"), ("lan", False, "64209"), ("domain", False, "64209")],
)
def test_plex_names_its_container_port_only_when_its_host_port_is_not_published(exposure, legacy, port):
    m = Registry.load().get("plex")
    c = ctx(exposure=exposure, options={}, digests={k: digest(k) for k in m.all_containers})
    binds = desired_binds(m, {}, exposure, c.settings, publish_legacy=legacy)
    doc = yaml.safe_load(render_app(m, replace(c, binds=binds), load_templates(m.id)).compose_yaml)
    assert str(doc["services"]["plex"]["environment"]["MAP_SERVICE_PORT"]) == port
    published = [str(p) for p in doc["services"]["plex"].get("ports", [])]
    assert any("64209" in p for p in published) is (port == "64209")
