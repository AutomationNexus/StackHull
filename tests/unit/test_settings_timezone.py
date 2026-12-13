"""The general settings group: the system time zone every container inherits."""

import yaml
import pytest
from pydantic import ValidationError

from stackhull.apps.manifest import parse_manifest
from stackhull.core.settings import GeneralSettings, host_timezone
from stackhull.render.compose import RenderError, render_app

from _render_helpers import ctx, manifest, manifest_text, settings, templates


def test_the_default_names_a_zone_the_tz_database_knows():
    zone = GeneralSettings().timezone
    assert zone
    assert GeneralSettings(timezone=zone).timezone == zone  # the validator accepts the host's own zone


def test_a_localtime_link_names_the_host_zone(tmp_path):
    zone_dir = tmp_path / "zoneinfo" / "Europe"
    zone_dir.mkdir(parents=True)
    zone = zone_dir / "Berlin"
    zone.write_text("")
    link = tmp_path / "localtime"
    try:
        link.symlink_to(zone)
    except OSError:
        pytest.skip("creating a symlink needs a privilege this host does not give the test")
    assert host_timezone(link, tmp_path / "absent") == "Europe/Berlin"


def test_a_copied_localtime_falls_back_to_the_zone_file(tmp_path):
    localtime = tmp_path / "localtime"
    localtime.write_text("")
    zone_file = tmp_path / "timezone"
    zone_file.write_text("America/New_York\n")
    assert host_timezone(localtime, zone_file) == "America/New_York"


def test_no_zone_anywhere_means_utc(tmp_path):
    assert host_timezone(tmp_path / "absent", tmp_path / "absent") == "Etc/UTC"


def test_an_unknown_zone_is_refused():
    with pytest.raises(ValidationError, match="IANA time zone"):
        GeneralSettings(timezone="Mars/Olympus")


def test_a_zone_file_path_is_refused():
    with pytest.raises(ValidationError, match="IANA time zone"):
        GeneralSettings(timezone="/etc/localtime")


def test_a_valid_zone_is_kept():
    assert GeneralSettings(timezone="Europe/Berlin").timezone == "Europe/Berlin"


def test_every_container_gets_the_system_time_zone():
    doc = yaml.safe_load(
        render_app(
            manifest(),
            ctx(settings=settings(general={"timezone": "Europe/Berlin"})),
            templates(),
        ).compose_yaml
    )
    for name, service in doc["services"].items():
        assert service["environment"]["TZ"] == "Europe/Berlin", name


def test_a_declared_tz_is_refused():
    """TZ is StackHull's: a manifest that declares one is a render error, not a silent override."""
    text = manifest_text().replace('      GREETING:', '      TZ: "Europe/Berlin"\n      GREETING:')
    m = parse_manifest(text)
    with pytest.raises(RenderError, match="env TZ collides with the system time zone"):
        render_app(m, ctx(), templates())
