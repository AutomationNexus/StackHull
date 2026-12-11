"""The optional ``init`` container flag renders ``init: true`` only where a manifest asks for it (Seerr)."""

from __future__ import annotations

import sys
from pathlib import Path

import yaml
from test_manifest_part_b_fields import make

from stackhull.apps.manifest import parse_manifest

sys.path.insert(0, str(Path(__file__).parents[1] / "golden"))
import test_render_media as media  # noqa: E402


def services(app_id):
    return yaml.safe_load(media.render(app_id).compose_yaml)["services"]


def test_seerr_runs_under_the_init_process_its_upstream_requires():
    assert services("seerr")["seerr"]["init"] is True


def test_an_app_without_the_flag_renders_no_init_key():
    for app_id in ("jellyfin", "plex", "tautulli", "wizarr"):
        assert "init" not in services(app_id)[app_id]


def test_the_flag_is_optional_and_off_by_default():
    m = parse_manifest(yaml.safe_dump(make()), "demo/app.yml")
    assert m.containers.main.init is False
    data = make()
    data["containers"]["main"]["init"] = True
    assert parse_manifest(yaml.safe_dump(data), "demo/app.yml").containers.main.init is True
