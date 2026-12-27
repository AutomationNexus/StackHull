"""A per-app data source: one app's data mount bound to an operator path instead of ``data_root``.

Fixtures are synthetic ``/srv``- and ``/mnt``-style paths with an ``example.com`` domain: no real
host, no block device and no network.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest
import yaml
from pydantic import ValidationError

from stackhull.apps.manifest import load_manifest
from stackhull.core.paths import StatePaths
from stackhull.core.settings import Settings
from stackhull.lifecycle.alloc import desired_binds
from stackhull.lifecycle.redeploy import LifecycleError, app_declared_mounts, mount_consumers
from stackhull.render.compose import RenderContext, RenderError, app_folders, data_dir, render_app
from stackhull.render.files import load_templates

BUNDLED = Path(__file__).parents[2] / "src" / "stackhull" / "apps"
IMMICH_DATA = "app:immich:main:/homeserver/data"
LOCAL_VOLUME = "/mnt/immich-data"
NAS_ROOT = "/mnt/homeserver/data"
VIRTUAL_ROOT = "/mnt/virtual"


def settings(mounts: dict | None = None) -> Settings:
    return Settings.model_validate({
        "paths": {"config_root": "/srv/stackhull/config", "data_root": NAS_ROOT, "virtual_root": VIRTUAL_ROOT,
                  "mounts": mounts or {}},  # fmt: skip
        "network": {"v4_subnet": "172.30.0.0/24", "v4_gateway": "172.30.0.1",
                    "v6_subnet": "2001:db8:30::/64", "v6_gateway": "2001:db8:30::1"},  # fmt: skip
        "edge": {"domain": "example.com"},
    })


def render(app: str = "immich", mounts: dict | None = None):
    s = settings(mounts)
    m = load_manifest(BUNDLED / app / "app.yml")
    ctx = RenderContext(
        settings=s, state=StatePaths(PurePosixPath("/var/lib/stackhull")),
        digests={k: "sha256:" + "ab" * 32 for k in m.all_containers}, rev=1,
        options={}, exposure="lan", binds=desired_binds(m, {}, "lan", s),
        app_names={mf.app: mf.app for c in m.all_containers.values() for mf in c.mounts_from},
    )  # fmt: skip
    return m, yaml.safe_load(render_app(m, ctx, load_templates(app)).compose_yaml)


def data_bind(compose: dict, service: str) -> dict:
    return next(v for v in compose["services"][service]["volumes"] if v["target"] == "/homeserver/data")


def requirement(**extra) -> dict:
    base = {"policy": "required_external", "identity": {"fstype": "ext4"}}
    return {**base, **extra}


# ------------------------------------------------------------------ the render


def test_a_data_mount_without_a_declaration_binds_the_data_root():
    _m, compose = render()
    assert data_bind(compose, "immich")["source"] == NAS_ROOT
    assert all(s["restart"] == "unless-stopped" for s in compose["services"].values())


def test_an_app_key_path_replaces_the_data_root_for_that_app_only():
    _m, compose = render(mounts={IMMICH_DATA: requirement(path=LOCAL_VOLUME)})
    assert data_bind(compose, "immich")["source"] == LOCAL_VOLUME
    # the manager owns startup for the container bound to the declared mount, and only that one
    assert compose["services"]["immich"]["restart"] == "no"
    assert all(s["restart"] == "unless-stopped"
               for k, s in compose["services"].items() if k != "immich")  # fmt: skip


def test_another_app_keeps_the_data_root_and_its_restart_policy():
    _m, compose = render("qbittorrent", mounts={IMMICH_DATA: requirement(path=LOCAL_VOLUME)})
    assert data_bind(compose, "qbittorrent")["source"] == NAS_ROOT
    assert all(s["restart"] == "unless-stopped" for s in compose["services"].values())


def test_an_optional_app_key_keeps_dockers_restart_policy():
    """Optional means may be absent: the manager does not own that container's startup."""
    _m, compose = render(mounts={IMMICH_DATA: requirement(policy="optional_external", path=LOCAL_VOLUME)})
    assert data_bind(compose, "immich")["source"] == LOCAL_VOLUME
    assert all(s["restart"] == "unless-stopped" for s in compose["services"].values())


def test_a_redirected_mount_is_never_counted_as_a_data_root_consumer():
    """A required data_root must not force ``restart: "no"`` on a container bound elsewhere."""
    _m, compose = render(mounts={
        "data_root": requirement(),
        IMMICH_DATA: requirement(policy="optional_external", path=LOCAL_VOLUME),
    })  # fmt: skip
    assert data_bind(compose, "immich")["source"] == LOCAL_VOLUME
    assert compose["services"]["immich"]["restart"] == "unless-stopped"
    # and the required app key still turns it off when the bind is required
    _m, compose = render(mounts={"data_root": requirement(), IMMICH_DATA: requirement(path=LOCAL_VOLUME)})
    assert compose["services"]["immich"]["restart"] == "no"


def test_an_app_key_without_a_path_is_refused_at_render():
    with pytest.raises(RenderError):
        render(mounts={IMMICH_DATA: requirement()})


def test_an_app_key_that_names_no_data_mount_is_refused():
    """An inert key must fail loudly: it would otherwise fall back to ``data_root`` silently."""
    with pytest.raises(RenderError, match="names no data mount"):
        render(mounts={"app:immich:main:/nope": requirement(path=LOCAL_VOLUME)})
    with pytest.raises(RenderError, match="names no data mount"):
        render(mounts={"app:immich:nosuch:/homeserver/data": requirement(path=LOCAL_VOLUME)})


def test_a_path_on_a_config_bind_is_refused_at_render():
    with pytest.raises(RenderError):
        render("qbittorrent", mounts={"app:qbittorrent:main:/config": requirement(path=LOCAL_VOLUME)})


# ------------------------------------------------------------------ gating and consumers


def test_consumers_map_the_data_bind_to_the_app_key_not_the_root():
    m = load_manifest(BUNDLED / "immich" / "app.yml")
    consumers = mount_consumers(m, None, [IMMICH_DATA])
    assert consumers[IMMICH_DATA] == ("main",)
    assert "data_root" not in consumers


def test_app_declared_mounts_resolves_the_operator_source():
    m = load_manifest(BUNDLED / "immich" / "app.yml")
    paths = settings({IMMICH_DATA: requirement(path=LOCAL_VOLUME, sentinel="immich")}).paths
    (declared,) = app_declared_mounts(m, None, paths)
    assert (declared.key, declared.path) == (IMMICH_DATA, LOCAL_VOLUME)
    assert declared.requirement.sentinel == "immich"


def test_an_app_key_without_a_path_fails_the_gate_with_the_app_named():
    m = load_manifest(BUNDLED / "immich" / "app.yml")
    paths = settings({IMMICH_DATA: requirement()}).paths
    with pytest.raises(LifecycleError, match="immich"):
        app_declared_mounts(m, None, paths)


# ------------------------------------------------------------------ the model


@pytest.mark.parametrize("bad", ["relative/path", "/a/../b", "/a//b", "/", "x" * 1025, "/mnt/a\nb", "/mnt/\x00a"])
def test_a_bad_source_path_is_refused(bad):
    with pytest.raises(ValidationError):
        settings({IMMICH_DATA: requirement(path=bad)})


def test_a_trailing_slash_is_normalised():
    s = settings({IMMICH_DATA: requirement(path="/mnt/immich-data/")})
    assert s.paths.mounts[IMMICH_DATA].path == "/mnt/immich-data"


def test_a_managed_row_takes_no_path():
    with pytest.raises(ValidationError):
        settings({IMMICH_DATA: {"policy": "managed", "path": LOCAL_VOLUME}})


def test_a_root_declaration_takes_no_path():
    with pytest.raises(ValidationError):
        settings({"data_root": requirement(path=LOCAL_VOLUME)})


# ------------------------------------------------------------------ the settings lock


def test_the_mounts_patch_lock_allows_only_not_installed_apps(monkeypatch):
    from stackhull.api.routers import settings as S
    from stackhull.core.mountinfo import MountRequirement

    monkeypatch.setattr(S.records, "installed_apps", lambda _db: ["immich"])
    now = {IMMICH_DATA: MountRequirement.model_validate(requirement(path=LOCAL_VOLUME))}
    rt = SimpleNamespace(settings=SimpleNamespace(paths=SimpleNamespace(mounts=now)), db=object())
    fresh = {"app:qbittorrent:main:/data/cross-seeds": requirement(path=LOCAL_VOLUME)}
    # writing an installed app's declaration back unchanged is not a change
    assert S._mounts_patch_is_safe(rt, {"mounts": {IMMICH_DATA: requirement(path=LOCAL_VOLUME), **fresh}}) is True
    # re-pointing an installed app's live bind is one
    assert S._mounts_patch_is_safe(rt, {"mounts": {IMMICH_DATA: requirement(path="/mnt/other")}}) is False
    # adding a root declaration is never an app-bind change
    assert S._mounts_patch_is_safe(rt, {"mounts": {"data_root": requirement(path=LOCAL_VOLUME)}}) is False


# ------------------------------------------------------------------ the folders the panel shows


def folders(app: str = "immich", mounts: dict | None = None, options: dict | None = None):
    return app_folders(load_manifest(BUNDLED / app / "app.yml"), settings(mounts), options)


@pytest.mark.parametrize("app", sorted(p.parent.name for p in BUNDLED.glob("*/app.yml")))
def test_the_folders_are_the_binds_the_render_makes(app):
    m, compose = render(app)
    got = {(f["target"], f["source"], f["read_only"]) for f in folders(app)}
    bound = {(v["target"], v["source"], bool(v.get("read_only")))
             for s in compose["services"].values() for v in s.get("volumes", []) if v["type"] == "bind"}  # fmt: skip
    assert got <= bound
    # and none of the operator's folders is left out, but for a read-only part of another app's config
    borrowed = {mf.target for spec in m.all_containers.values() for mf in spec.mounts_from}
    roots = ("/srv/stackhull/config", NAS_ROOT, VIRTUAL_ROOT)
    assert {b for b in bound if b[1].startswith(roots) and b[0] not in borrowed} == got


@pytest.mark.parametrize("own", [False, True])
@pytest.mark.parametrize("app", sorted(p.parent.name for p in BUNDLED.glob("*/app.yml")))
def test_a_hooks_data_dir_is_the_bind_the_render_makes(app, own):
    m = load_manifest(BUNDLED / app / "app.yml")
    data = [mo.target for mo in m.containers.main.mounts if mo.kind == "data"]
    mounts = {f"app:{app}:main:{t}": requirement(path=LOCAL_VOLUME) for t in data} if own else None
    _m, compose = render(app, mounts)
    bound = [v["source"] for v in compose["services"][app].get("volumes", []) if v["target"] in data]
    assert data_dir(m, settings(mounts).paths) == (bound[0] if bound else None)


def test_a_hooks_data_dir_never_falls_back_when_the_declaration_names_no_path():
    m = load_manifest(BUNDLED / "immich" / "app.yml")
    assert data_dir(m, settings({IMMICH_DATA: requirement()}).paths) is None


def test_a_declared_source_is_the_folder_shown_and_marked():
    rows = [f for f in folders(mounts={IMMICH_DATA: requirement(path=LOCAL_VOLUME)}) if f["kind"] == "data"]
    assert [(f["source"], f["origin"]) for f in rows] == [(LOCAL_VOLUME, "declared")]
    assert [(f["source"], f["origin"]) for f in folders() if f["kind"] == "data"] == [(NAS_ROOT, "default")]


def test_a_declaration_without_a_path_shows_no_folder_and_never_raises():
    rows = [f for f in folders(mounts={IMMICH_DATA: requirement()}) if f["kind"] == "data"]
    assert [(f["source"], f["origin"]) for f in rows] == [(None, "declared")]


def test_a_migrated_config_folder_is_the_override():
    key = "main:/usr/src/paperless/media"
    rows = {f["target"]: f for f in folders("paperless", options={"mount_sources": {key: "/srv/old/media"}})}
    assert (rows["/usr/src/paperless/media"]["source"], rows["/usr/src/paperless/media"]["origin"]) == ("/srv/old/media", "migrated")
    assert rows["/usr/src/paperless/data"]["origin"] == "default"


def test_the_whole_config_root_is_listed_only_while_its_option_is_on():
    def kinds(options):
        return [f["source"] for f in folders("code-server", options=options) if f["kind"] == "config_root"]

    assert kinds({}) == [] and kinds({"workspace_configs": True}) == ["/srv/stackhull/config"]


def test_a_custom_apps_host_mount_is_its_own_source():
    mount = SimpleNamespace(kind="host", source="/mnt/media", target="/media", read_only=True)
    m = SimpleNamespace(id="custom-x", name="X", all_containers={"main": SimpleNamespace(mounts=[mount])})
    assert app_folders(m, settings()) == [{"container": "main", "target": "/media", "source": "/mnt/media",
                                           "kind": "host", "read_only": True, "origin": "default"}]  # fmt: skip
