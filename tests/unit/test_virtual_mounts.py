"""The ``virtual`` mount kind: a streaming filesystem's parent folder, shared by its provider, read-only for the rest."""

from __future__ import annotations

import os
from pathlib import PurePosixPath
from types import SimpleNamespace

import pytest
import yaml
from pydantic import ValidationError
from _lifecycle_helpers import StubCtx, make_runtime
from test_manifest import bad, main_with, make

from stackhull.apps import registry
from stackhull.apps.manifest import parse_manifest
from stackhull.apps.registry import Registry, RegistryError
from stackhull.core.paths import StatePaths
from stackhull.core.settings import PathsSettings, Settings
from stackhull.lifecycle import alloc, records, redeploy
from stackhull.lifecycle.redeploy import LifecycleError, mount_consumers
from stackhull.links import crossseed_dirs
from stackhull.render import compose
from stackhull.render.compose import RenderContext, RenderError, app_folders, render_app, virtual_root_problems
from stackhull.storage import layout
from stackhull.storage.layout import ensure_virtual_root, virtual_root_path_problem
from stackhull.storage.ownership import PathEscapeError

ROOT = "/mnt/virtual"
NETWORK = {
    "v4_subnet": "172.30.0.0/24", "v4_gateway": "172.30.0.1",
    "v6_subnet": "2001:db8:30::/64", "v6_gateway": "2001:db8:30::1",
}  # fmt: skip


@pytest.fixture(autouse=True)
def _tmp_belongs_to_root(monkeypatch):
    monkeypatch.setattr(layout, "_only_root_writes", lambda st: True)


def manifest(role: str, **mount):
    data = make(id="demo", containers=main_with(mounts=[{"kind": "virtual", "role": role, "target": "/virtual", **mount}]))
    return parse_manifest(yaml.safe_dump(data), "demo/app.yml")


def settings(virtual_root: str | None = ROOT) -> Settings:
    return Settings.model_validate({"network": NETWORK, "paths": {"virtual_root": virtual_root}})


def bind(m, virtual_root: str | None = ROOT, state: str = "/var/lib/stackhull"):
    ctx = RenderContext(settings=settings(virtual_root), state=StatePaths(PurePosixPath(state)),  # type: ignore[arg-type]
                        digests={"main": "sha256:" + "a" * 64}, rev=1, options={})  # fmt: skip
    volumes = next(iter(yaml.safe_load(render_app(m, ctx, {}).compose_yaml)["services"].values()))["volumes"]
    return next((v for v in volumes if v["target"] == "/virtual"), None)


def test_the_provider_gets_the_folder_read_write_and_shared():
    assert bind(manifest("provider")) == {
        "type": "bind", "source": ROOT, "target": "/virtual", "read_only": False,
        "bind": {"create_host_path": False, "propagation": "rshared"}}  # fmt: skip


def test_a_consumer_gets_it_read_only_and_follows_the_hosts_mounts():
    got = bind(manifest("consumer"))
    assert got is not None and got["read_only"] is True and got["bind"]["propagation"] == "rslave"


def test_a_consumer_cannot_ask_for_write_access():
    data = make(containers=main_with(
        mounts=[{"kind": "virtual", "role": "consumer", "target": "/virtual", "read_only": False}]))  # fmt: skip
    bad(data, "read_only")


def test_without_a_virtual_root_a_consumer_has_no_mount_and_a_provider_is_refused():
    assert bind(manifest("consumer"), None) is None
    with pytest.raises(RenderError, match=r"paths\.virtual_root"):
        bind(manifest("provider"), None)


def test_a_state_root_inside_the_virtual_root_is_refused():
    with pytest.raises(RenderError, match="overlaps the state root"):
        bind(manifest("consumer"), state=f"{ROOT}/state")


def test_a_symlink_cannot_hide_an_overlap(monkeypatch):
    own = {"state_root": "/var/lib/stackhull", "install_root": "/opt/stackhull"}
    monkeypatch.setattr(compose, "_real", lambda p: "/srv/stackhull/data/x" if p == ROOT else p)
    assert virtual_root_problems(settings().paths, **own) == [f"virtual_root {ROOT} overlaps data_root /srv/stackhull/data"]
    # a link on the other side is only followed when the setting is saved
    monkeypatch.setattr(compose, "_real", lambda p: f"{ROOT}/x" if p == "/srv/stackhull/data" else p)
    assert virtual_root_problems(settings().paths, **own) == []
    assert virtual_root_problems(settings().paths, **own, resolve=True) == [
        f"virtual_root {ROOT} overlaps data_root /srv/stackhull/data"]


def test_a_render_never_touches_the_other_roots(monkeypatch):
    """A hung network mount behind ``data_root`` would block the job."""
    seen = []
    monkeypatch.setattr(compose, "_real", lambda p: seen.append(p) or p)
    assert bind(manifest("consumer")) is not None
    assert set(seen) == {ROOT}


def test_an_app_folder_inside_the_virtual_root_is_refused():
    paths = settings().paths
    assert virtual_root_problems(paths, state_root="/a", install_root="/b", sources=[f"{ROOT}/x"]) == [
        f"virtual_root {ROOT} overlaps the app folder {ROOT}/x"]


@pytest.mark.parametrize("other", ["/virtual/clyde", "/"])
def test_no_other_mount_may_be_inside_or_around_it(other):
    bad(make(containers=main_with(mounts=[
        {"kind": "virtual", "role": "consumer", "target": "/virtual"},
        {"kind": "config", "target": other}])), "nothing may be inside or around")  # fmt: skip


def test_a_wrong_field_is_named_at_its_place():
    bad(make(containers=main_with(mounts=[{"kind": "virtual", "role": "both", "target": "/virtual"}])),
        "containers.main.mounts[0].role")  # fmt: skip


@pytest.mark.parametrize("path", [
    "/", "/mnt", "mnt/virtual", "/mnt/virtual/", "/mnt/../etc/x", "//mnt/virtual", "/etc/virtual", "/run/virtual",
    "/var/lib/docker/volumes", "/srv/stackhull", "/srv/stackhull/config/x", "/srv/stackhull/data", "/srv/backup/x",
    "/mnt/immich", "/home/me/virtual", "/opt/virtual", "/data/virtual",
])  # fmt: skip
def test_a_folder_that_is_not_its_own_is_refused(path):
    mounts = {"app:immich:main:/homeserver/data": {"policy": "optional_external", "path": "/mnt/immich/data"}}
    with pytest.raises(ValidationError):
        PathsSettings(virtual_root=path, backup_target="/srv/backup", mounts=mounts)  # type: ignore[arg-type]


def test_a_folder_beside_the_roots_is_accepted():
    assert PathsSettings().virtual_root is None
    assert PathsSettings(virtual_root="/srv/stackhull/data-virtual").virtual_root == "/srv/stackhull/data-virtual"


def test_only_an_allowlisted_app_may_have_one(tmp_path, monkeypatch):
    d = tmp_path / "demo"
    d.mkdir()

    def load(role):
        data = make(id="demo", containers=main_with(mounts=[{"kind": "virtual", "role": role, "target": "/virtual"}]))
        (d / "app.yml").write_text(yaml.safe_dump(data), encoding="utf-8")
        return Registry.load(tmp_path)

    for role in ("provider", "consumer"):
        with pytest.raises(RegistryError, match=f"virtual {role} is not allowed"):
            load(role)
        monkeypatch.setattr(registry, f"VIRTUAL_{role.upper()}_ALLOWED", frozenset({("demo", "main")}))
        load(role)


@pytest.mark.parametrize("role", ["provider", "consumer"])
def test_a_virtual_mount_never_holds_an_app(role):
    assert mount_consumers(manifest(role), {}, {}) == {}


def test_the_folders_view_always_shows_it():
    (row,) = app_folders(manifest("consumer"), settings(None))
    assert (row["kind"], row["source"], row["read_only"]) == ("virtual", None, True)
    (row,) = app_folders(manifest("consumer"), settings())
    assert (row["kind"], row["source"], row["read_only"]) == ("virtual", ROOT, True)
    (row,) = app_folders(manifest("provider"), settings(None))
    assert (row["source"], row["read_only"]) == (None, False)


def test_cross_seed_never_sees_a_virtual_mount():
    ctx = SimpleNamespace(settings=settings(), registry=None)
    assert crossseed_dirs._binds(ctx, manifest("consumer"), {}) == []  # type: ignore[arg-type]


def test_the_folder_is_created_once_and_an_existing_one_is_left_alone(tmp_path):
    root = tmp_path / "a" / "virtual"
    assert ensure_virtual_root(str(root)) is True and root.is_dir()
    before = os.stat(root).st_mode
    assert ensure_virtual_root(str(root)) is False and os.stat(root).st_mode == before
    (tmp_path / "file").write_text("x", encoding="utf-8")
    with pytest.raises(PathEscapeError, match="a link or a file"):
        ensure_virtual_root(str(tmp_path / "file"))


def test_a_link_or_a_folder_others_can_change_is_refused(tmp_path, monkeypatch):
    (tmp_path / "real").mkdir()
    try:
        (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    except OSError:
        pass  # Windows without the right to create links
    else:
        with pytest.raises(PathEscapeError, match="a link or a file"):
            ensure_virtual_root(str(tmp_path / "link" / "virtual"))
        assert not (tmp_path / "real" / "virtual").exists()
    monkeypatch.setattr(layout, "_only_root_writes", lambda st: False)
    with pytest.raises(PathEscapeError, match="must belong to root"):
        ensure_virtual_root(str(tmp_path / "real" / "virtual"))


@pytest.mark.skipif(os.name != "posix", reason="POSIX owners")
@pytest.mark.parametrize(("uid", "mode", "ok"), [(0, 0o755, True), (0, 0o775, False), (0, 0o757, False), (1000, 0o755, False)])
def test_only_root_may_write(uid, mode, ok, monkeypatch):
    monkeypatch.undo()
    assert layout._only_root_writes(SimpleNamespace(st_uid=uid, st_mode=0o040000 | mode)) is ok  # type: ignore[arg-type]


def test_a_folder_with_other_files_is_refused_when_it_is_set(tmp_path):
    assert virtual_root_path_problem(str(tmp_path / "absent"), owned=()) is None
    (tmp_path / "demo").mkdir()
    assert virtual_root_path_problem(str(tmp_path), owned={"demo"}) is None
    (tmp_path / "photos").mkdir()
    assert "'photos'" in (virtual_root_path_problem(str(tmp_path), owned={"demo"}) or "")
    assert virtual_root_path_problem(str(tmp_path)) is None  # a deploy doesn't look inside


def test_an_unreadable_folder_is_reported_when_it_is_set(tmp_path, monkeypatch):
    def refuse(path):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(layout.os, "listdir", refuse)
    assert "can't be read (Permission denied)" in (virtual_root_path_problem(str(tmp_path), owned=()) or "")


@pytest.fixture
def rt(state_dir, tmp_path, monkeypatch):
    (tmp_path / "apps").mkdir()
    rt = make_runtime(state_dir, tmp_path / "apps")
    rt.images = SimpleNamespace(resolve=lambda image, tag: SimpleNamespace(digest="sha256:" + "a" * 64))
    for k, v in (("config_root", tmp_path / "cfg"), ("data_root", tmp_path / "data"), ("virtual_root", tmp_path / "v")):
        object.__setattr__(rt.settings.paths, k, str(v))  # native paths are not POSIX on Windows
    records.upsert_app(rt.db, "demo", options={}, exposure="internal", auth_mode="none")
    monkeypatch.setattr(redeploy, "ensure_app_config_dirs", lambda *a, **k: [])
    monkeypatch.setattr(redeploy, "write_docker_config", lambda *a: None)
    monkeypatch.setattr(redeploy, "render_app", lambda *a, **k: SimpleNamespace(
        render_hash="x", override_config_dirs=[], managed_config_dirs=[]))  # fmt: skip
    monkeypatch.setattr(redeploy, "write_stack", lambda *a, **k: (_ for _ in ()).throw(FoldersReady))
    yield rt
    rt.db.close()


class FoldersReady(Exception):
    """The deploy got past the folders."""


def prepare(rt, m):
    app = records.get_app(rt.db, "demo")
    redeploy._prepare(StubCtx(rt), m, app, None, alloc.allocate_app(rt, m, app.options, app.exposure))


def test_a_deploy_creates_the_folder_only_for_an_app_that_uses_it(rt, tmp_path):
    root = tmp_path / "v"
    with pytest.raises(FoldersReady):
        prepare(rt, parse_manifest(yaml.safe_dump(make(id="demo")), "demo/app.yml"))
    assert not root.exists()
    object.__setattr__(rt.settings.paths, "virtual_root", None)
    with pytest.raises(FoldersReady):
        prepare(rt, manifest("consumer"))
    assert not root.exists()
    object.__setattr__(rt.settings.paths, "virtual_root", str(root))
    with pytest.raises(FoldersReady):
        prepare(rt, manifest("consumer"))
    assert root.is_dir()


def test_a_provider_is_refused_while_the_folder_holds_something_else(rt, tmp_path):
    root = tmp_path / "v"
    (root / "demo").mkdir(parents=True)
    with pytest.raises(FoldersReady):
        prepare(rt, manifest("provider"))  # its own folder is fine
    (root / "library").mkdir()
    with pytest.raises(FoldersReady):
        prepare(rt, manifest("provider"))  # and the virtual library beside it
    (root / "photos").mkdir()
    with pytest.raises(LifecycleError, match="demo: the virtual media folder: .*'photos'"):
        prepare(rt, manifest("provider"))
    with pytest.raises(FoldersReady):
        prepare(rt, manifest("consumer"))  # it only reads


def test_a_deploy_says_why_the_folder_cannot_be_used(rt, monkeypatch):
    monkeypatch.setattr(layout, "_only_root_writes", lambda st: False)
    with pytest.raises(LifecycleError, match="demo: the virtual media folder: .* must belong to root"):
        prepare(rt, manifest("consumer"))


@pytest.mark.parametrize(("role", "allow"), [("provider", "VIRTUAL_PROVIDER_ALLOWED"), ("consumer", "VIRTUAL_CONSUMER_ALLOWED")])
def test_the_folder_of_the_virtual_library_is_no_app_id(monkeypatch, role, allow):
    monkeypatch.setattr(registry, allow, frozenset({("demo", "main"), ("library", "main")}))
    named = manifest(role).model_copy(update={"id": "library"})
    assert list(registry._privilege_problems(manifest(role))) == []
    assert list(registry._privilege_problems(named)) == [f"library: containers.main.mounts virtual {role} is not allowed"]
