"""The qui bundled app (manifest, pin, compose, the safety defaults of a tool that can delete torrents)."""

from __future__ import annotations

import re

import pytest
import yaml
from _render_helpers import ctx

from stackhull.apps.registry import Registry
from stackhull.apps.stacks import STACKS
from stackhull.render.compose import render_app
from stackhull.render.files import load_templates


@pytest.fixture(scope="module")
def manifest():
    return Registry.load().get("qui")


@pytest.fixture(scope="module")
def compose(manifest):
    rendered = render_app(manifest, ctx(digests={"main": "sha256:" + "c" * 64}), load_templates("qui"))
    return yaml.safe_load(rendered.compose_yaml.decode("utf-8"))["services"]["qui"]


def test_the_manifest_is_an_optional_downloads_app_on_the_pinned_image(manifest):
    main = manifest.containers.main
    assert (manifest.id, manifest.group) == ("qui", "downloads")
    assert (main.image, main.tag, main.runs_as, main.web_port) == ("ghcr.io/autobrr/qui", "v1.40.0", "uid", 7476)
    assert not manifest.provides and manifest.id not in STACKS["downloads"].core  # a one-click install leaves it out


def test_it_never_updates_by_itself_neither_from_stackhull_nor_from_its_own_ui(manifest, compose):
    assert manifest.auto_update.default is False
    assert manifest.containers.main.env["QUI__DISABLE_SELF_UPDATE"] == "true"
    assert "QUI__DISABLE_SELF_UPDATE" in str(compose["environment"])


def test_the_tag_fits_its_update_series_and_the_release_notes(manifest):
    update = manifest.containers.main.update
    assert update.scheme == "semver" and re.fullmatch(update.series, "v1.40.0") and not re.fullmatch(update.series, "v1.41.0-rc.1")
    assert update.release_notes.replace("{tag}", "v1.40.0") == "https://github.com/autobrr/qui/releases/tag/v1.40.0"


def test_it_is_internal_by_default_never_on_a_lan_port_and_has_its_own_login(manifest):
    assert (manifest.exposure.default, manifest.exposure.allowed) == ("internal", ("internal", "domain"))
    assert manifest.auth.default == "app" and manifest.own_login and manifest.login_policy
    assert manifest.login_check == "hook" and not manifest.auth.bypass_paths


def test_it_only_consumes_the_torrent_client(manifest):
    assert [(c.capability, c.need, c.cardinality) for c in manifest.consumes] == [("torrent-client", "optional", "many")]


def test_the_checklist_warns_about_rules_the_orphan_scan_and_a_second_cross_seeder(manifest):
    by = {i.id: i for i in manifest.checklist}
    assert list(by) == ["api-key", "rules"] and by["api-key"].unless_secret == "api_key" and by["rules"].unless_secret is None
    for words in ("Run now", "disabled", "hardlinked library files", "CrossSeed app"):
        assert words in by["rules"].title


def test_the_snapshot_copies_the_database_online_and_keeps_the_file_with_its_key(manifest):
    assert manifest.snapshot.sqlite == ("config/qui.db",)
    assert not any("config.toml" in p for p in manifest.snapshot.exclude)


def test_the_compose_has_the_config_mount_only_no_port_and_no_privileges(compose):
    assert compose["user"] == "911:911" and "ports" not in compose
    (mount,) = [v for v in compose["volumes"] if v["target"] != "/etc/localtime"]  # every app gets the time zone file
    assert mount["target"] == "/config" and mount["source"].endswith("/config/qui/config")
    assert not any(k in compose for k in ("privileged", "cap_add", "devices", "network_mode"))
