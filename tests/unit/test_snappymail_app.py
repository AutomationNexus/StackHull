"""SnappyMail sets a secure-only session cookie, so a plain-http LAN port cannot keep a login."""

from __future__ import annotations

from _render_helpers import SETTINGS, settings

from stackhull.apps.registry import Registry
from stackhull.core.settings import Settings
from stackhull.lifecycle import exposure_default as ed

M = Registry.load().get("snappymail")
NO_DOMAIN = Settings.model_validate({**SETTINGS, "edge": {}})


def test_it_is_a_needs_https_app_with_a_domain_default():
    assert M.exposure.default == "domain" and M.exposure.needs_https is True
    # lan stays choosable (an installed host may already hold it): the choice carries the plain-http warning
    assert set(M.exposure.allowed) == {"internal", "lan", "domain"}
    assert ed.NEEDS_HTTPS in ed.exposure_risks(M, "lan")
    assert ed.exposure_risks(M, "domain") == ()


def test_a_first_install_with_no_domain_does_not_fall_back_to_a_lan_port():
    assert ed.install_exposure(M, NO_DOMAIN) is None
    assert ed.needs_domain(M, NO_DOMAIN)
    assert ed.install_exposure(M, settings()) == "domain"  # the shared test settings carry a domain


def test_the_cookie_flag_is_left_at_the_image_default():
    # a SECURE_COOKIES=false value would also open the cookie on the domain exposure, where it belongs
    assert "SECURE_COOKIES" not in M.containers.main.env
