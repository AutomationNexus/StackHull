"""Plex with the virtual media folder: its mounts, the read-only library option and the doctor's word on it."""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest
import yaml

from stackhull.apps.manifest import DataMount, load_manifest
from stackhull.core import activity, checks, runtime  # noqa: F401  # runtime registers the checks
from stackhull.core.paths import StatePaths
from stackhull.core.settings import Settings
from stackhull.lifecycle import options, records
from stackhull.lifecycle.plex_library_check import check_plex_library
from stackhull.render.compose import RenderContext, app_folders, render_app

BUNDLED = Path(__file__).parents[2] / "src" / "stackhull" / "apps"
DATA, VIRTUAL = "/homeserver/data", "/mnt/virtual"
NETWORK = {
    "v4_subnet": "172.30.0.0/24", "v4_gateway": "172.30.0.1",
    "v6_subnet": "2001:db8:30::/64", "v6_gateway": "2001:db8:30::1",
}  # fmt: skip


def settings(**paths):
    return Settings.model_validate({"network": NETWORK, "paths": paths})


def volumes(opts=None, **paths):
    ctx = RenderContext(
        settings=settings(**paths), state=StatePaths(PurePosixPath("/var/lib/stackhull")),  # type: ignore[arg-type]
        digests={"main": "sha256:" + "a" * 64}, rev=1, options=opts or {},
    )  # fmt: skip
    doc = yaml.safe_load(render_app(load_manifest(BUNDLED / "plex" / "app.yml"), ctx, {}).compose_yaml)
    return {v["target"]: v for v in next(iter(doc["services"].values()))["volumes"]}


def test_plex_gets_the_virtual_folder_only_with_the_setting():
    assert VIRTUAL not in volumes()
    got = volumes(virtual_root="/mnt/streams")[VIRTUAL]
    assert (got["source"], got["read_only"], got["bind"]["propagation"]) == ("/mnt/streams", True, "rslave")


def test_the_option_makes_only_the_data_mount_read_only():
    assert volumes()[DATA]["read_only"] is False and volumes(opts={"data_read_only": False})[DATA]["read_only"] is False
    before, after = volumes(), volumes(opts={"data_read_only": True})
    assert after[DATA]["read_only"] is True
    assert {k: v for k, v in after.items() if k != DATA} == {k: v for k, v in before.items() if k != DATA}


def test_an_app_that_did_not_opt_in_keeps_its_write_access():
    (row,) = [r for r in app_folders(load_manifest(BUNDLED / "sonarr" / "app.yml"), settings(), {"data_read_only": True})
              if r["kind"] == "data"]  # fmt: skip
    assert row["read_only"] is False
    mount = DataMount(kind="data", target="/d")
    assert mount.is_read_only({"data_read_only": True}) is False


def test_the_folders_view_follows_the_option():
    m = load_manifest(BUNDLED / "plex" / "app.yml")
    rows = lambda opts: {r["target"]: r["read_only"] for r in app_folders(m, settings(), opts)}  # noqa: E731
    assert rows({})[DATA] is False and rows({"data_read_only": True})[DATA] is True
    assert rows({"data_read_only": True})["/config"] is False


@pytest.mark.parametrize(("app_id", "value", "word"), [
    ("plex", "yes", "true or false"), ("plex", 1, "true or false"), ("sonarr", True, "no data folder"),
    ("plex", True, None), ("plex", False, None),
])  # fmt: skip
def test_the_option_is_checked(papi, app_id, value, word):
    m = load_manifest(BUNDLED / app_id / "app.yml")
    errs = options.validate(papi.rt, m, {"data_read_only": value})
    assert (word in errs["data_read_only"][0]) if word else errs == {}


def test_the_doctor_shows_a_protection_that_was_not_set(papi):
    db = papi.rt.db
    ctx = SimpleNamespace(db=db)
    assert check_plex_library(ctx) is None
    records.upsert_app(db, "plex", options={}, exposure="lan", auth_mode="none")
    records.mark_installed(db, "plex", 1)
    assert check_plex_library(ctx) is None  # it never had the folder: nothing to say
    activity.record(db, actor="system", action="hook.plex.library_protection", target="plex",
                    detail={"ok": False, "error": "PUT /:/prefs answered 500"})  # fmt: skip
    res = check_plex_library(ctx)
    assert res.status == "warn" and "PUT /:/prefs answered 500" in res.summary and "by hand" in res.hint
    activity.record(db, actor="system", action="hook.plex.library_protection", target="plex", detail={"ok": True})
    assert check_plex_library(ctx).status == "ok"
    records.mark_removed(db, "plex")
    assert check_plex_library(ctx) is None


def test_the_doctor_check_never_blocks_an_install():
    assert checks._REGISTRY["apps.plex_library"].phases == {"doctor"}
