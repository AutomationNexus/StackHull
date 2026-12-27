"""The Clyde bundled app: the rights only it has, its shared mount, its start values and the refused deploy."""

from __future__ import annotations

import json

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


def test_it_offers_no_webhook_sink_so_no_download_client_calls_it(manifest):
    assert [str(p.capability) for p in manifest.provides] == ["request-sink"]
    assert [c.capability for c in manifest.consumes] == ["media-server"]
