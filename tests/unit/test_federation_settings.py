"""Federation settings: defaults, slugs, names, targets, uniqueness and the hub-only site list."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from stackhull.core.settings import (
    FEDERATION_SITES_MAX,
    FederationSettings,
    FederationSite,
    Settings,
    SiteSettings,
)

TARGET = "https://example.com"


def test_defaults():
    fed = Settings().federation
    assert fed.role == "off"
    assert fed.sites == [] and fed.scrape_interval_s == 60
    assert FederationSettings().role == "off"


@pytest.mark.parametrize("site_id", ["a", "node-b", "x1", "a" * 32])
def test_valid_ids(site_id):
    assert FederationSite(id=site_id, name="n", target=TARGET).id == site_id


def test_an_id_is_normalised_like_site_settings():
    for value in ("node-b", " x "):
        assert FederationSite(id=value, name="n", target=TARGET).id == SiteSettings(id=value).id


@pytest.mark.parametrize("site_id", ["", "-a", "a-", "a b", "a_b", "a" * 33])
def test_invalid_ids(site_id):
    with pytest.raises(ValidationError):
        FederationSite(id=site_id, name="n", target=TARGET)


@pytest.mark.parametrize("name", ["", " ", "a" * 65, "bad\x00name", "bad\x7fname"])
def test_invalid_names(name):
    with pytest.raises(ValidationError):
        FederationSite(id="a", name=name, target=TARGET)


def test_a_name_is_trimmed():
    assert FederationSite(id="a", name="  Home  ", target=TARGET).name == "Home"


@pytest.mark.parametrize("target", [
    "ftp://example.com", "example.com", "https://", "https://example.com/path",
    "https://example.com/?q=1", "https://example.com#frag", "https://user:pw@example.com",
    "https://example.com:abc", "https://example.com:70000",
    "https://example.com?", "https://example.com#", "https://example.com?#",
])  # fmt: skip
def test_invalid_targets(target):
    with pytest.raises(ValidationError):
        FederationSite(id="a", name="n", target=target)


@pytest.mark.parametrize("target", [
    "https://example.com", "http://10.0.0.5:8800", "https://[2001:db8::1]:443",
])  # fmt: skip
def test_valid_targets(target):
    assert FederationSite(id="a", name="n", target=target).target == target


def test_a_target_trailing_slash_is_trimmed():
    assert FederationSite(id="a", name="n", target=TARGET + "/").target == TARGET


def test_ids_must_be_unique():
    site = {"id": "a", "name": "A", "target": TARGET}
    with pytest.raises(ValidationError):
        FederationSettings(role="hub", sites=[site, site])


def test_sites_are_refused_off_a_hub():
    site = {"id": "a", "name": "A", "target": TARGET}
    for role in ("off", "spoke"):
        with pytest.raises(ValidationError):
            FederationSettings(role=role, sites=[site])
    assert len(FederationSettings(role="hub", sites=[site]).sites) == 1


def test_the_site_list_is_capped():
    sites = [{"id": f"s{i}", "name": "n", "target": TARGET} for i in range(FEDERATION_SITES_MAX + 1)]
    with pytest.raises(ValidationError):
        FederationSettings(role="hub", sites=sites)


def test_the_scrape_interval_is_bounded():
    for value in (14, 3601):
        with pytest.raises(ValidationError):
            FederationSettings(scrape_interval_s=value)
