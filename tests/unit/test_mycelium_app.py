"""The Mycelium bundled app: closed to the network, no key in the render, and the language choice as Mycelium reads it."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from _render_helpers import ctx, settings

from stackhull.apps.registry import Registry
from stackhull.apps.stacks import STACKS
from stackhull.render.compose import RenderError, render_app
from stackhull.render.files import load_templates
from stackhull.updates import versions

ROOT = Path(__file__).resolve().parents[2]
IMAGE_DIR = ROOT / "images" / "mycelium"
LANGUAGES = {  # the choice in StackHull -> what Mycelium prefers, what it avoids
    "English": ("en", "ru,nl"),
    "Dutch": ("nl", "ru"),
    "Dutch, then English": ("nl,en", "ru"),
    "Russian": ("ru", "nl"),
    "No preference": ("", ""),
}


@pytest.fixture(scope="module")
def manifest():
    return Registry.load().get("mycelium")


def rendered(manifest, virtual_root="/mnt/virtual", **options):
    s = settings()
    s = s.model_copy(update={"paths": s.paths.model_copy(update={"virtual_root": virtual_root})})
    made = render_app(manifest, ctx(settings=s, digests={"main": "sha256:" + "c" * 64}, options=options), load_templates("mycelium"))
    return made.compose_yaml.decode("utf-8")


def service(manifest, *args, **options):
    return yaml.safe_load(rendered(manifest, *args, **options))["services"]["mycelium"]


def test_it_is_pinned_never_updates_by_itself_and_is_no_part_of_a_one_click_stack(manifest):
    main = manifest.containers.main
    assert (main.image, main.tag) == ("ghcr.io/automationnexus/stackhull-mycelium", "0.6.3.4")
    assert manifest.auto_update.default is False and "mycelium" not in STACKS["media"].core


def test_the_image_is_the_one_this_repository_builds(manifest):
    main, dockerfile = manifest.containers.main, (IMAGE_DIR / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^ARG IMAGE_VERSION=(.+)$", dockerfile, re.M)[1] == main.tag
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "mycelium-image.yml").read_text(encoding="utf-8"))
    assert workflow["env"]["IMAGE"] == main.image
    assert "git apply" in dockerfile and "cargo test --release --locked" in dockerfile
    assert all(dockerfile.count(p.name) == 2 for p in IMAGE_DIR.glob("*.patch"))  # copied and applied
    sources = re.findall(r"^FROM (\S+)", dockerfile, re.M)
    assert len(sources) == 3 and all(s == "scratch" or re.search(r"@sha256:[0-9a-f]{64}$", s) for s in sources)


def test_a_pull_request_never_publishes_the_image():
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "mycelium-image.yml").read_text(encoding="utf-8"))
    assert set(workflow[True]) == {"pull_request", "workflow_dispatch"}  # YAML reads the key "on" as true
    assert workflow["permissions"] == {"contents": "read"}
    build, publish = workflow["jobs"]["build"], workflow["jobs"]["publish"]
    assert "permissions" not in build and publish["if"].startswith("github.event_name == 'workflow_dispatch' &&")


def test_the_patch_gives_every_file_the_same_valid_date():
    """Time 0 is the year 1601, and Plex then answers 404 to direct play."""
    lines = (IMAGE_DIR / "fixed-date.patch").read_text(encoding="utf-8").splitlines()
    added = "\n".join(line[1:] for line in lines if line.startswith("+") and not line.startswith("+++"))
    fields = dict(re.findall(r"^\s+(\w+_time): (\w+),$", added, re.M))
    assert fields == dict.fromkeys(("creation_time", "last_access_time", "last_write_time", "change_time"), "FIXED_TIME")
    ticks = int(re.search(r"const FIXED_TIME: u64 = ([\d_]+);", added)[1])  # 100 ns since 1601
    assert datetime(1601, 1, 1, tzinfo=UTC) + timedelta(microseconds=ticks // 10) == datetime(2024, 1, 1, tzinfo=UTC)


def test_the_corrected_image_counts_as_newer_than_its_base_and_older_than_the_next_release(manifest):
    """So a redeploy never sees the pin as a downgrade, and a later upstream release is an update again."""
    main = manifest.containers.main

    def key(tag):
        return versions.parse(tag, main.update.scheme, main.update.series).key

    assert key("0.6.3") < key(main.tag) < key("0.6.4")
    # the tags the workflow makes on the way are no releases
    assert all(versions.parse(f"{main.tag}-{s}", main.update.scheme, main.update.series) is None
               for s in ("amd64", "arm64", "candidate"))


def test_it_is_never_on_a_lan_port_and_always_behind_the_stackhull_sign_in_on_a_domain(manifest):
    assert (manifest.exposure.default, manifest.exposure.allowed) == ("internal", ("internal", "domain"))
    # its stream list answers without its own login, so its own login alone is not enough
    assert manifest.auth_allowed == ("sso",) and manifest.own_login and manifest.login_check == "hook"
    assert manifest.private_config  # its database holds the keys


def test_the_container_publishes_nothing_and_has_no_extra_right(manifest):
    svc = service(manifest)
    assert not {"ports", "cap_add", "devices", "privileged", "network_mode"} & set(svc)
    assert {v["target"] for v in svc["volumes"]} == {"/data", "/etc/localtime"}  # the host mounts the share, not the container


def test_it_is_refused_without_the_virtual_media_folder(manifest):
    with pytest.raises(RenderError, match=r"paths\.virtual_root"):
        rendered(manifest, None)


def test_no_key_is_left_in_the_environment(manifest):
    env = service(manifest)["environment"]
    # the two inputs are empty again once the install is done; Mycelium's own names for the keys are never set
    assert env["HULL_TORBOX_INPUT"] == "${HULL_SECRET__TORBOX_INPUT:-}" and env["HULL_TMDB_INPUT"] == "${HULL_SECRET__TMDB_INPUT:-}"
    assert not {"TORBOX_API_KEY", "TMDB_API_KEY", "AUTH_PASSWORD", "AUTH_SESSION_SECRET"} & set(env)
    specs = {s.name: s for s in manifest.secrets}
    assert all(specs[n].one_shot for n in ("torbox_input", "tmdb_input"))
    assert not any(specs[n].env or specs[n].one_shot for n in ("torbox_key", "tmdb_key", "admin_password"))
    assert specs["tmdb_input"].label == "TMDB API key"


def test_it_takes_seerrs_requests_and_no_download_client_calls_it(manifest):
    (sink,) = manifest.provides
    assert (str(sink.capability), sink.port, sink.path) == ("request-sink", 8088, None)
    assert (sink.auth.header, sink.auth.secret) == ("X-Webhook-Secret", "webhook_secret")
    assert "WEBHOOK_SECRET" not in service(manifest)["environment"]


def test_nothing_fills_the_torbox_account_by_itself(manifest):
    env = service(manifest)["environment"]
    off = ("CATBOX_PRELOAD", "AUTO_UPGRADE_ENABLED", "SEASON_PACK_CONSOLIDATION_ENABLED", "PROWLARR_ENABLED", "SPORE_NFS_ENABLED")
    assert {env[k] for k in off} == {"false"} and {env[k] for k in ("TRENDING_PRECACHE_COUNT", "TRENDING_TV_COUNT")} == {"0"}
    assert env["CATBOX_MODE"] == env["CATBOX_LAZY_ADD"] == env["SPORE_SMB_ENABLED"] == env["AUTH_ENABLED"] == "true"


def test_the_setting_offers_exactly_these_languages(manifest):
    spec = next(s for s in manifest.settings if s.key == "audio_language")
    assert (spec.label, spec.type, spec.default) == ("Audio language", "enum", "English")
    assert spec.choices == tuple(LANGUAGES)


def test_the_daily_list_sync_is_off_and_renders_nothing_until_it_is_set(manifest):
    spec = next(s for s in manifest.settings if s.key == "list_sync")
    assert (spec.type, spec.default, spec.env) == ("bool", None, "HULL_LIST_SYNC")
    assert all(text in spec.help for text in ("Off by default", "MDBList key", "up to 10 new titles", "season 1"))
    assert spec.env not in service(manifest)["environment"]


def test_the_newest_season_is_off_and_renders_nothing_until_it_is_set(manifest):
    spec = next(s for s in manifest.settings if s.key == "list_newest_season")
    assert (spec.type, spec.default, spec.env) == ("bool", None, "HULL_LIST_NEWEST_SEASON")
    assert all(text in spec.help for text in ("Off by default", "newest season that has started", "at most 40 titles or episodes an hour", "Keep it on"))
    assert spec.env not in service(manifest)["environment"]


@pytest.mark.parametrize("choice", list(LANGUAGES))
def test_each_language_choice_reaches_mycelium(manifest, choice):
    env = service(manifest, settings={"audio_language": choice})["environment"]
    assert (env["AUDIO_LANGUAGE_PREFERENCE"], env["EXCLUDE_LANGUAGES"]) == LANGUAGES[choice]


@pytest.mark.parametrize("options", [{}, {"settings": {}}, {"settings": {"audio_language": "Klingon"}}])
def test_no_or_an_unknown_choice_is_english(manifest, options):
    env = service(manifest, **options)["environment"]
    assert (env["AUDIO_LANGUAGE_PREFERENCE"], env["EXCLUDE_LANGUAGES"]) == LANGUAGES["English"]


def test_an_automatic_update_is_off_and_the_database_is_saved_as_one(manifest):
    assert manifest.snapshot.sqlite == ("data/requests.db",) or list(manifest.snapshot.sqlite) == ["data/requests.db"]
    assert "data/backups/**" in manifest.snapshot.exclude  # copies of the database, keys included


def test_the_share_server_is_started_again_and_stays_below_the_memory_limit(manifest):
    svc = service(manifest)
    shell, flag, script = svc["command"]
    assert (shell, flag, svc["mem_limit"]) == ("sh", "-c", "2g")
    script = script.replace("$$", "$")  # Compose's escape
    assert "$$" not in script and "${held:-0}" in script and "pid=$!" in script
    cap = int(re.search(r"ulimit -v (\d+)", script)[1])  # KB
    fresh = int(re.search(r'"\$\{held:-0\}" -gt (\d+)', script)[1])  # MB
    assert fresh * 1024 < cap < 2 * 1024 * 1024
    assert script.index("ulimit -c 0") < script.index("spore-smb &")  # no crash file as large as the memory
    lines = [line.strip() for line in script.splitlines()]
    # the loop runs beside the web app, and each server it starts gets its own watcher
    assert "share &" in lines and "while :; do" in lines and "wait $pid" in lines
    assert lines.index("spore-smb & pid=$!") < lines.index("fresh $pid &") < lines.index("wait $pid")
    # longer quiet than the 45 seconds Mycelium waits for TorBox on a play
    every, times = int(re.search(r"while sleep (\d+);", script)[1]), int(re.search(r"\$quiet -ge (\d+) \]; then kill \$1; fi", script)[1])
    assert every * (times - 1) > 45 and "s += $1 + $9" in script
    # the web app is the container's main process, as in the image, on the port the health check asks
    assert script.rstrip().splitlines()[-1].startswith(f"exec gunicorn --bind 0.0.0.0:{manifest.containers.main.web_port} --workers 1 ")
    # the command replaces the image's own, which reads these two switches
    assert svc["environment"]["SPORE_NFS_ENABLED"] == "false" and "spore-nfs" not in script
