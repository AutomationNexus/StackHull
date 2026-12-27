"""``data {read_only}`` renders ``:ro``; the default renders as before."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from stackhull.apps.manifest import DataMount, load_manifest
from stackhull.core.settings import Settings
from stackhull.lifecycle import options as options_
from stackhull.lifecycle.redeploy import mount_consumers
from stackhull.render.compose import app_folders

BUNDLED = Path(__file__).parents[2] / "src" / "stackhull" / "apps"
NETWORK = {
    "v4_subnet": "172.30.0.0/24", "v4_gateway": "172.30.0.1",
    "v6_subnet": "2001:db8:30::/64", "v6_gateway": "2001:db8:30::1",
}  # fmt: skip


def _data(app_id):
    m = load_manifest(BUNDLED / app_id / "app.yml")
    return [x for x in m.containers.main.mounts if x.kind == "data"]


def test_default_is_read_write_and_both_forms_validate():
    assert DataMount(kind="data", target="/d").read_only is False
    assert DataMount(kind="data", target="/d", read_only=True).read_only is True


def test_stash_mounts_data_read_only_and_sonarr_does_not():
    assert _data("stash")[0].read_only is True and _data("plex")[0].read_only is False


def _data_volume(app_id):
    import yaml

    doc = yaml.safe_load((Path(__file__).parents[1] / "golden" / app_id / "compose.yml").read_text(encoding="utf-8"))
    vols = next(iter(doc["services"].values()))["volumes"]
    return next(v for v in vols if v["target"] == "/homeserver/data")


def test_the_render_marks_only_the_asked_mount_read_only():
    assert _data_volume("stash")["read_only"] is True
    assert _data_volume("plex")["read_only"] is False


def test_an_optional_data_mount_cannot_be_declared_writable():
    with pytest.raises(ValidationError, match="must be read_only"):
        DataMount(kind="data", target="/d", optional=True)
    view = DataMount(kind="data", target="/d", read_only=True, optional=True)
    assert not view.is_mounted({}) and view.is_mounted({"data_access": True})
    for options in ({}, {"data_access": True, "data_read_only": False}):
        assert view.is_read_only(options)


def test_the_view_counts_as_a_use_of_the_data_folder_only_when_it_is_on():
    m = load_manifest(BUNDLED / "qui" / "app.yml")
    settings = Settings.model_validate({"network": NETWORK})
    declared = {"app:qui:main:/homeserver/data": None}
    for options in ({}, {"data_access": False}):
        assert "data_root" not in mount_consumers(m, options)
        assert "app:qui:main:/homeserver/data" not in mount_consumers(m, options, declared)
        assert [r for r in app_folders(m, settings, options) if r["kind"] == "data"] == []
    assert mount_consumers(m, {"data_access": True})["data_root"] == ("main",)
    (row,) = [r for r in app_folders(m, settings, {"data_access": True}) if r["kind"] == "data"]
    assert (row["target"], row["read_only"]) == ("/homeserver/data", True)


@pytest.mark.parametrize(("app_id", "value", "word"), [
    ("qui", "yes", "true or false"), ("plex", True, "no optional view"), ("qui", True, None), ("qui", False, None),
])  # fmt: skip
def test_the_data_access_option_is_checked(papi, app_id, value, word):
    errs = options_.validate(papi.rt, load_manifest(BUNDLED / app_id / "app.yml"), {"data_access": value})
    assert (word in errs["data_access"][0]) if word else errs == {}
