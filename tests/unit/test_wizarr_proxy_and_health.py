"""Wizarr's proxy trust follows its exposure, its health probe asks the image's own endpoint, and it mounts one volume.

* ``TRUST_PROXY_HEADERS`` is ``true`` only at ``domain``, where Traefik is the only way in and sets the forwarded
  headers; at ``lan`` the web port is published to the host, so a client could forge them, and at ``internal`` nothing
  proxies at all.
* The install health gate runs before the first admin exists. Until then Wizarr's onboarding redirect answers every
  path but ``/setup`` with a 302 to ``/setup/``, ``/health`` included, so the probe must accept a redirect as well as
  the 200 it gives afterwards.
* ``/data/wizard_steps`` is read by nothing in the image, so it is not mounted (the setup wizard's own state lives in
  the database volume).
"""

from __future__ import annotations

from dataclasses import replace

import pytest
import yaml
from _render_helpers import ctx, digest

from stackhull.apps.registry import Registry
from stackhull.lifecycle.alloc import desired_binds
from stackhull.render.compose import render_app
from stackhull.render.files import load_templates


def rendered(exposure: str) -> dict:
    m = Registry.load().get("wizarr")
    c = ctx(exposure=exposure, options={}, digests={k: digest(k) for k in m.all_containers})
    binds = desired_binds(m, {}, exposure, c.settings, publish_legacy=False)
    return yaml.safe_load(render_app(m, replace(c, binds=binds), load_templates(m.id)).compose_yaml)["services"]["wizarr"]


@pytest.mark.parametrize(("exposure", "trusted"), [("domain", "true"), ("lan", "false"), ("internal", "false")])
def test_wizarr_trusts_forwarded_headers_only_behind_the_proxy(exposure, trusted):
    env = rendered(exposure)["environment"]
    assert str(env["TRUST_PROXY_HEADERS"]) == trusted
    assert env["HOME"] == "/tmp"  # the uv cache directory the image needs stays


def test_wizarr_mounts_only_its_database_volume():
    volumes = rendered("domain")["volumes"]
    targets = sorted(v["target"] if isinstance(v, dict) else v.split(":")[1] for v in volumes)
    assert [t for t in targets if t.startswith("/data")] == ["/data/database"]


def test_the_health_probe_asks_the_image_endpoint_and_accepts_its_pre_onboarding_redirect():
    http = Registry.load().get("wizarr").health.http
    assert http.path == "/health"
    assert 200 in http.expect and "3xx" in http.expect  # 302 -> /setup/ until the first admin exists


def test_the_signed_in_setup_probe_is_untouched():
    m = Registry.load().get("wizarr")
    assert m.install_auth == "sso" and m.first_visitor_admin is True
    assert (m.setup_check.path, list(m.setup_check.expect), m.setup_check.location) == ("/setup/", ["3xx"], "/settings/")
