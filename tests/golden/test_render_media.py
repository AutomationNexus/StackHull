"""Golden tests for the media pack's rendered stacks (WP-27 part b): plex and tautulli."""

import difflib
import os
from pathlib import Path, PurePosixPath

import pytest
import yaml

from stackhull.apps.manifest import load_manifest
from stackhull.core.paths import StatePaths
from stackhull.core.settings import Settings
from stackhull.lifecycle.alloc import desired_binds
from stackhull.render.compose import RenderContext, render_app

HERE = Path(__file__).parent
BUNDLED = Path(__file__).parents[2] / "src" / "stackhull" / "apps"
STATE = StatePaths(PurePosixPath("/var/lib/stackhull"))  # type: ignore[arg-type]
DIGEST = "sha256:" + "a" * 64
NETWORK = {
    "v4_subnet": "172.30.0.0/24", "v4_gateway": "172.30.0.1",
    "v6_subnet": "2001:db8:30::/64", "v6_gateway": "2001:db8:30::1",
}  # fmt: skip
SETTINGS = {"network": NETWORK, "edge": {"domain": "example.com"}}
EXPOSURE = {"audiobookshelf": "domain", "plex": "lan", "tautulli": "domain", "seerr": "domain", "wizarr": "domain",
            "maintainerr": "domain", "cleanuparr": "domain", "jellyfin": "domain",
            "stash": "domain", "threadfin": "domain", "flaresolverr": "internal", "byparr": "internal",
            "trawl": "internal", "clyde": "internal", "mycelium": "internal", "crossseed": "internal", "autobrr": "domain",
             "qui": "internal"}


def render(app_id, settings=None, options=None):
    m = load_manifest(BUNDLED / app_id / "app.yml")
    settings = settings or Settings.model_validate(
        {**SETTINGS, "paths": {"virtual_root": "/mnt/virtual"}} if app_id in ("clyde", "mycelium") else SETTINGS)  # they need it
    ctx = RenderContext(
        settings=settings, state=STATE, digests={"main": DIGEST, "redis": DIGEST}, rev=1, options=options or {},
        binds=desired_binds(m, {}, EXPOSURE[app_id], settings), addresses={}, exposure=EXPOSURE[app_id],
        cert="default" if m.certs else None, app_names={"qbittorrent": "Qbittorrent"},
    )  # fmt: skip
    return render_app(m, ctx, {})


def golden(name, actual):
    target = HERE / name / "compose.yml"
    if os.environ.get("HULL_UPDATE_GOLDENS") == "1":
        assert not os.environ.get("CI"), "HULL_UPDATE_GOLDENS is refused when CI is set"
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(actual)
        return
    on_disk = target.read_bytes()
    if on_disk != actual:
        diff = difflib.unified_diff(on_disk.decode().splitlines(), actual.decode().splitlines(), name,
                                    "actual", lineterm="")
        pytest.fail("\n".join(diff))


@pytest.mark.parametrize("app_id", list(EXPOSURE))
def test_media_golden(app_id):
    golden(app_id, render(app_id).compose_yaml)


def test_plex_with_the_virtual_media_folder_golden():
    """Only the added mount (and the render hash) differs from ``plex/compose.yml``."""
    settings = Settings.model_validate({**SETTINGS, "paths": {"virtual_root": "/mnt/virtual"}})
    golden("plex-virtual", render("plex", settings=settings).compose_yaml)


def test_the_claim_is_only_a_placeholder_and_the_image_gets_no_service_port_variable():
    text = render("plex").compose_yaml.decode()
    assert "PLEX_CLAIM: ${HULL_SECRET__CLAIM:-}" in text
    assert "VERSION: docker" in text and "MAP_SERVICE_PORT" not in text
    assert "/transcode" in text and "/ssl" in text


def test_the_transcode_source_is_the_configured_config_root():
    """WP-63 A: `/transcode` is a sibling config mount of the library, both rooted at config_root."""
    cfg = "/srv/media/cfg"
    settings = Settings.model_validate({**SETTINGS, "paths": {"config_root": cfg, "data_root": "/srv/cs/data"}})
    r = render("plex", settings=settings)
    doc = yaml.safe_load(r.compose_yaml)
    sources = {b["target"]: b["source"] for b in doc["services"]["plex"]["volumes"] if b["type"] == "bind"}
    assert sources["/config"] == f"{cfg}/Plex/library"
    assert sources["/transcode"] == f"{cfg}/Plex/transcode"
    # the manager owns both: only an operator override would ever be excluded (WP-63 B)
    assert r.override_config_dirs == () and f"{cfg}/Plex/transcode" in r.managed_config_dirs


def test_tautulli_pre_creates_the_jbops_mountpoint_stub():
    """WP-74: /config/JBOPS sits inside /config, so its stub in the config source is a managed dir."""
    cfg = "/srv/media/cfg"
    settings = Settings.model_validate({**SETTINGS, "paths": {"config_root": cfg, "data_root": "/srv/cs/data"}})
    r = render("tautulli", settings=settings)
    assert r.managed_config_dirs == (f"{cfg}/Tautulli/JBOPS", f"{cfg}/Tautulli/config", f"{cfg}/Tautulli/config/JBOPS")
    assert render("plex", settings=settings).managed_config_dirs == (f"{cfg}/Plex/library", f"{cfg}/Plex/transcode")


def test_plex_config_mounts_come_first_for_the_library():
    m = load_manifest(BUNDLED / "plex" / "app.yml")
    assert m.containers.main.mounts[0].subpath == "library"


def test_trawl_golden_has_the_redis_sidecar_and_publishes_nothing():
    text = render("trawl").compose_yaml.decode()
    assert "trawl-redis" in text and "MITM_HOST: 127.0.0.1" in text
    assert "ports:" not in text and "depends_on:" in text
    assert "- redis-server" in text and "shm_size: 2gb" in text


def test_byparr_sets_only_the_env_it_reads_and_mounts_nothing_of_its_own():
    text = render("byparr").compose_yaml.decode()
    assert "LOG_LEVEL: info" in text and "shm_size: 2gb" in text
    assert "LOG_HTML" not in text and "CAPTCHA_SOLVER" not in text
    assert "/app/screenshots" not in text and "config/Byparr" not in text


def test_crossseed_mounts_the_bt_backup_read_only_and_runs_the_daemon():
    """WP-28c, ADR-047: ``/torrents`` is qbittorrent's BT_backup, read-only; no key in the stack."""
    text = render("crossseed").compose_yaml.decode()
    assert "/config/Qbittorrent/config/qBittorrent/BT_backup" in text and "target: /torrents" in text
    assert "read_only: true" in text and "command:" in text and "- daemon" in text
    assert text.index("target: /config") < text.index("target: /cross-seeds") < text.index("target: /homeserver/data")
    assert "ports:" not in text and "CS_SECRET" not in text


def test_autobrr_has_a_config_mount_only_and_no_vpn_wiring():
    """WP-28c: no data mount (APPS 3.2) and, with VPN off, nothing gluetun-shaped."""
    text = render("autobrr").compose_yaml.decode()
    assert "target: /config" in text and "/homeserver/data" not in text
    assert "gluetun" not in text and "network_mode" not in text and "CS_SECRET" not in text


def test_qui_golden_with_the_data_view():
    golden("qui-data-access", render("qui", options={"data_access": True}).compose_yaml)


def test_the_qui_data_view_is_one_read_only_mount_and_off_changes_nothing():
    off, on = render("qui").compose_yaml, render("qui", options={"data_access": True}).compose_yaml
    assert render("qui", options={"data_access": False, "data_read_only": False}).compose_yaml == off
    assert render("qui", options={"data_access": True, "data_read_only": False}).compose_yaml == on  # nothing opens it
    volumes = lambda text: yaml.safe_load(text)["services"]["qui"]["volumes"]  # noqa: E731
    (added,) = [v for v in volumes(on) if v not in volumes(off)]
    qbit = yaml.safe_load((HERE / "qbittorrent-vpn-off" / "compose.yml").read_text(encoding="utf-8"))
    (theirs,) = [v for v in qbit["services"]["qbittorrent"]["volumes"] if v["target"] == added["target"]]
    assert added == {**theirs, "read_only": True}  # the same folder at the same path as qBittorrent's


def test_qui_has_a_config_mount_only_by_default_and_never_a_lan_port():
    """The data folder is only there with the option data_access, and then read-only."""
    text = render("qui").compose_yaml.decode()
    assert "target: /config" in text and "/homeserver/data" not in text and "docker.sock" not in text
    assert "ports:" not in text and "user: 911:911" in text and "network_mode" not in text


def test_cleanuparr_has_a_config_mount_only_and_never_a_lan_port():
    """WP-266: one config mount (no data mount: it talks to the clients over their APIs), no published port."""
    text = render("cleanuparr").compose_yaml.decode()
    assert "target: /config" in text and "/homeserver/data" not in text and "CS_SECRET" not in text
    assert "ports:" not in text and "user: 911:911" in text and "network_mode" not in text
