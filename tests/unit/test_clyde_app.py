"""The Clyde bundled app: the rights only it has, its shared mount, its start values and the refused deploy."""

from __future__ import annotations

import json
import re

import pytest
import yaml
from _render_helpers import ctx, settings

from stackhull.apps.registry import Registry
from stackhull.apps.stacks import STACKS
from stackhull.render.compose import RenderError, render_app
from stackhull.render.files import load_templates


@pytest.fixture(scope="module")
def manifest():
    return Registry.load().get("clyde")


def service(manifest, virtual_root="/mnt/virtual"):
    s = settings()
    s = s.model_copy(update={"paths": s.paths.model_copy(update={"virtual_root": virtual_root})})
    text = render_app(manifest, ctx(settings=s, digests={"main": "sha256:" + "c" * 64}), load_templates("clyde")).compose_yaml
    return yaml.safe_load(text.decode("utf-8"))["services"]["clyde"]


def test_it_is_pinned_never_updates_by_itself_and_is_no_part_of_a_one_click_stack(manifest):
    main = manifest.containers.main
    assert (main.image, main.tag, main.update) == ("godver3/clyde", "dev-1.0.13", None)
    assert manifest.auto_update.default is False and "clyde" not in STACKS["media"].core


def test_it_is_internal_with_its_own_login_and_never_on_a_lan_port(manifest):
    assert (manifest.exposure.default, manifest.exposure.allowed) == ("internal", ("internal", "domain"))
    assert manifest.own_login and manifest.auth.default == "app"
    assert manifest.private_config  # its config.json holds the keys


def test_the_container_has_the_mount_rights_and_nothing_of_the_physical_disk(manifest):
    svc = service(manifest)
    assert svc["cap_add"] == ["SYS_ADMIN"] and "privileged" not in svc
    assert any("/dev/fuse" in str(d) for d in svc["devices"])
    assert svc["security_opt"] == ["apparmor:unconfined"] and svc["stop_grace_period"] == "40s"
    volumes = {v["target"]: v for v in svc["volumes"]}
    assert set(volumes) == {"/user/config", "/user/db_content", "/user/logs", "/user/cache", "/mnt/virtual",
                            "/etc/localtime"}  # fmt: skip
    assert volumes["/mnt/virtual"]["bind"]["propagation"] == "rshared" and not volumes["/mnt/virtual"]["read_only"]


def test_it_is_refused_without_the_virtual_media_folder(manifest):
    with pytest.raises(RenderError, match=r"paths\.virtual_root"):
        service(manifest, None)


def test_the_start_values_are_torbox_only_cached_only_and_hold_no_secret(manifest):
    conf = json.loads(manifest.containers.main.env["CLI_DEBRID_CONFIG_JSON"])
    assert conf["Debrid Provider"] == {"provider": "Torbox"}
    assert conf["Scraping"]["uncached_content_handling"] == "None"
    assert conf["Built-in Mount"]["mount_path"] == "/mnt/virtual/clyde" and conf["Built-in Mount"]["cache_size_gb"] == 30
    assert conf["Plex"]["mounted_file_location"] == conf["File Management"]["original_files_path"] == "/mnt/virtual/clyde/__all__"
    text = json.dumps(conf).lower()
    assert not any(word in text for word in ("api_key", "token", "prowlarr", "jackett", "http"))
    # Clyde drops webhook requests without an enabled Overseerr source; no address and no key, so it cannot delete requests
    (source,) = conf["Content Sources"].items()
    assert source[0].startswith("Overseerr") and source[1]["enabled"] and "url" not in source[1]


def test_the_metadata_keys_are_optional_and_never_left_in_the_environment(manifest):
    env = service(manifest)["environment"]
    specs = {s.name: s for s in manifest.secrets}
    for name in ("tvdb", "tmdb"):
        asked = specs[f"{name}_input"]
        assert asked.one_shot and asked.optional and asked.unless_secret == f"{name}_key"
        assert env[f"HULL_{name.upper()}_INPUT"] == f"${{HULL_SECRET__{name.upper()}_INPUT:-}}"
        assert specs[f"{name}_key"].env is None
    assert not specs["torbox_input"].optional
    (step,) = [c for c in manifest.checklist if c.id == "metadata"]
    assert step.unless_secret == "tvdb_key" and "Trakt" in step.title  # TMDB alone is not enough


# the keys of a version in dev-1.0.13 (utilities/settings_schema/queue_scraping.py); compare them again with a new build
VERSION_KEYS = set("""
    max_resolution resolution_wanted resolution_weight enable_hdr hdr_weight min_size_gb max_size_gb size_weight
    min_bitrate_mbps max_bitrate_mbps bitrate_weight similarity_weight similarity_threshold similarity_threshold_anime
    year_match_weight language_code foreign_language_penalty audio_description_penalty wake_count fallback_version
    fallback_at_scrape_time fallback_after_attempts anime_filter_mode filter_in filter_out preferred_filter_in
    preferred_filter_out require_physical_release enable_scraper_priorities scraper_priorities
    enable_spanish_episode_parsing use_alternative_titles
""".split())


@pytest.fixture(scope="module")
def scraping(manifest):
    return json.loads(manifest.containers.main.env["CLI_DEBRID_CONFIG_JSON"])["Scraping"]


def test_the_version_its_source_asks_for_exists_and_is_complete(manifest, scraping):
    conf = json.loads(manifest.containers.main.env["CLI_DEBRID_CONFIG_JSON"])
    wanted = {name for source in conf["Content Sources"].values() for name in source["versions"]}
    assert wanted == set(scraping["versions"]) == {"Default"}
    assert set(scraping["versions"]["Default"]) == VERSION_KEYS


def test_the_version_takes_at_most_1080p_and_prefers_the_higher_resolution(scraping):
    version = scraping["versions"]["Default"]
    assert (version["max_resolution"], version["resolution_wanted"]) == ("1080p", "<=")
    # Clyde gives 50 points for a step in resolution and at most 20 each for size and bitrate
    assert 50 * version["resolution_weight"] > 20 * (version["size_weight"] + version["bitrate_weight"])
    assert version["max_size_gb"] is None and version["max_bitrate_mbps"] is None  # JSON has no infinity
    assert "enable_upgrading" not in scraping  # Clyde's default is off


def refused(scraping, name):
    # as Clyde's smart_search does it
    return any(re.search(p, name, re.IGNORECASE) for p in scraping["versions"]["Default"]["filter_out"])


@pytest.mark.parametrize("name", [
    "Some.Film.2026.CAM.x264-GRP", "Some Film (2026) [TS] [1080p]", "Some.Film.2026.1080p.TS.x264-GRP",
    "Some Film 2026 1080p TS", "Some.Film.2026.HDCAM.x264", "Some.Film.2026.HD-TS.x264", "Some.Film.2026.HQ.CAM.mkv",
    "Some.Film.2026.CAMRip.x264", "Some.Film.2026.TELESYNC.x264", "Some.Film.2026.HDTC.x264", "Some.Film.2026.TC.mkv",
    "some.film.2026.telecine.x264", "Some.Film.2026.PreDVDRip.x264",
])  # fmt: skip
def test_cinema_recordings_are_refused(scraping, name):
    assert scraping["filter_trash_releases"] is True and refused(scraping, name)


@pytest.mark.parametrize("name", [
    "Cam.2018.1080p.WEB-DL.x264-GRP.mkv", "Cam.2018.1080p.WEB.mkv Cam WEB-DL GRP", "Some.Film.2020.1080p.ts",
    "Some.Film.2020.1080p.ts Some Film BluRay GRP", "Some.Film.2020.HD.ts", "Some.Show.S01E03.Helmet.Cam.1080p.WEB.x264",
    "Some.Film.2026.1080p.BluRay.DTS.x264-GRP", "Camp.Film.2024.720p.WEB.x264", "Some.Film.2026.1080p.WEB.x264-TSG",
])  # fmt: skip
def test_ordinary_releases_pass_the_filter(scraping, name):
    assert not refused(scraping, name)


def test_it_offers_no_webhook_sink_so_no_download_client_calls_it(manifest):
    assert [str(p.capability) for p in manifest.provides] == ["request-sink"]
    assert [c.capability for c in manifest.consumes] == ["media-server"]
