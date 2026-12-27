"""The explicit config-dir owner (``owner: UID:GID``) and the one owner rule every deploy site uses.

A fresh ``hull install stalwart`` (generation 1, image uid 2000) created ``/srv/.../Stalwart/g1/{etc,data}``
root-owned, so the 1.1.1 image could not open ``/var/lib/stalwart//LOG``. The manifest now names the owner.
"""

from __future__ import annotations

import json
import hashlib
import os
import stat
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from _custom_helpers import definition
from _lifecycle_helpers import StubCtx, make_runtime
from pydantic import ValidationError

from stackhull.apps import custom, generations
from stackhull.apps.manifest import ManifestError, parse_manifest
from stackhull.apps.registry import Registry
from stackhull.lifecycle import alloc, records, redeploy
from stackhull.lifecycle.ownership import config_owner, media_owned, owner_rule

_BASE = """
id: demo
name: Demo
group: manage
manifest_version: 1
containers:
  main:
    image: lscr.io/linuxserver/demo
    runs_as: lsio
    web_port: 80
exposure: { default: domain, allowed: [domain] }
health: { http: { container: main, port: 80, path: /, expect: [200] }, timeout: 120 }
"""


def _data(runs_as: str = "lsio", owner: str | None = None) -> dict:
    data = yaml.safe_load(textwrap.dedent(_BASE))
    data["containers"]["main"]["runs_as"] = runs_as
    if owner is not None:
        data["containers"]["main"]["owner"] = owner
    return data


def _manifest(runs_as: str = "lsio", owner: str | None = None):
    return parse_manifest(yaml.safe_dump(_data(runs_as, owner)))


# -- the one rule


@pytest.mark.parametrize(
    ("runs_as", "owner", "want"),
    [
        ("lsio", None, (911, 911)),  # media ids
        ("uid", None, (911, 911)),
        ("image", None, (0, 0)),  # the image runs as its own uid; StackHull keeps the dirs root-owned
        ("image", "2000:2000", (2000, 2000)),  # the image's own non-root user
        ("image", "0:0", (0, 0)),
    ],
)
def test_config_owner_rule(runs_as, owner, want):
    settings = SimpleNamespace(media=SimpleNamespace(puid=911, pgid=911))
    assert config_owner(_manifest(runs_as, owner), settings) == want


def test_owner_rule_defaults_to_the_media_ids():
    assert owner_rule("lsio", None, 1000, 1001) == (1000, 1001)
    assert owner_rule("image", None, 1000, 1001) == (0, 0)
    assert owner_rule("image", "2000:2000", 1000, 1001) == (2000, 2000)


# -- validation


@pytest.mark.parametrize(
    "owner",
    [
        "2000", "a:b", "-1:2", "2000:", ":2000", "1000:1000:1", "1.5:2", " 2000:2000",
        "2000:2000\n",  # fullmatch: a trailing newline is not a valid owner
        "4294967295:0", "0:4294967295",  # (uid_t)-1 means "leave unchanged" to chown(2)
        "99999999999999999999:2000",
    ],
)
def test_a_malformed_owner_is_refused(owner):
    with pytest.raises(ManifestError) as exc:
        parse_manifest(yaml.safe_dump(_data("image", owner)), "demo/app.yml")
    assert "containers.main.owner" in str(exc.value)


def test_the_largest_owner_id_is_accepted():
    media = SimpleNamespace(media=SimpleNamespace(puid=911, pgid=911))
    assert config_owner(_manifest("image", "4294967294:4294967294"), media) == (4294967294, 4294967294)


@pytest.mark.parametrize("runs_as", ["lsio", "uid"])
def test_owner_is_refused_unless_the_main_container_runs_as_image(runs_as):
    with pytest.raises(ManifestError) as exc:
        parse_manifest(yaml.safe_dump(_data(runs_as, "2000:2000")), "demo/app.yml")
    assert "containers.main" in str(exc.value)
    assert "runs_as: image" in str(exc.value)


@pytest.mark.parametrize("runs_as", ["image", "uid"])
def test_a_sidecar_refuses_owner(runs_as):
    data = _data()
    data["sidecars"] = {"db": {"image": "example/db", "runs_as": runs_as, "owner": "2000:2000"}}
    with pytest.raises(ManifestError) as exc:
        parse_manifest(yaml.safe_dump(data), "demo/app.yml")
    assert "sidecars.db" in str(exc.value)


# -- custom apps carry no owner, so an existing definition's hash is unchanged


def test_a_custom_app_has_no_owner_and_its_hash_is_unchanged():
    d = definition(privileged=True)
    assert "owner" not in custom.dump(d)
    # literal hashes computed on a82f62cc (before the change): acknowledged() compares the stored hash to this
    assert custom.definition_hash(d) == "a363c61651ac8b81f47af959afb21dffee75a96b6a5175d82261c16b6aa6445b"
    plain = definition()
    assert custom.definition_hash(plain) == "b5c856595d42113ec891eaddc13e5c789908dcf200052b94281ef81c2b062eda"
    with pytest.raises(ValidationError):  # extra="forbid" refuses the field outright
        definition(owner="2000:2000")


def test_a_data_mounts_hash_is_the_one_from_before_2_7_0_and_the_2_7_0_one_still_counts():
    mount = {"kind": "data", "target": "/data"}
    d = definition(mounts=[mount])
    # literals computed on the trees before 2.7.0 (no read_only_option) and on 2.7.0 (read_only_option: false)
    before = "38bd2d271448c7bf97fc53d5b2d8ea244d76670df0c86475f01c49eb4f72aeaa"
    in_2_7_0 = "508df460b7b4d39059649b7e46bab706b5c8b75beb3dd3118dd488553cadb79d"
    assert custom.definition_hash(d) == before and "optional" not in custom.dump(d) and "read_only_option" not in custom.dump(d)

    def row(value):
        return {"acknowledged_json": json.dumps({"ids": ["lan"], "definition_hash": value})}

    for stored in (before, in_2_7_0):
        assert custom.acknowledged(row(stored), d) == {"lan"}
        for changed in ({"mounts": [{**mount, "target": "/other"}]}, {"mounts": [{**mount, "read_only": True}]},
                        {"mounts": [{**mount, "read_only_option": True}]}, {"mounts": [mount], "privileged": True}):
            assert custom.acknowledged(row(stored), definition(**changed)) == set(), changed


# -- the real Stalwart manifests


def test_stalwart_g1_names_2000_and_g0_is_unchanged():
    reg = Registry.load()
    assert reg.get_generation("stalwart", 1).containers.main.owner == "2000:2000"
    assert reg.get("stalwart").containers.main.owner is None  # generation 0 (uid) keeps the media rule


def test_only_registry_main_containers_with_runs_as_image_name_an_owner():
    reg = Registry.load()
    for base in reg.all():
        for gen in reg.generations_of(base.id):
            m = reg.get_generation(base.id, gen)
            if m.containers.main.owner is not None:
                assert m.containers.main.runs_as == "image", m.id
                assert not media_owned(m), m.id
            assert all(sc.owner is None for sc in m.sidecars.values()), m.id


# -- the install/redeploy path


def digest(image, tag):
    return "sha256:" + hashlib.sha256(f"{image}:{tag}".encode()).hexdigest()


@pytest.fixture
def rt(state_dir, tmp_path):
    (tmp_path / "apps").mkdir()
    rt = make_runtime(state_dir, tmp_path / "apps")
    rt.registry = Registry.load()
    rt.images = SimpleNamespace(resolve=lambda image, tag: SimpleNamespace(digest=digest(image, tag)))
    for k, v in (("config_root", str(tmp_path / "cfg")), ("data_root", str(tmp_path / "data"))):
        object.__setattr__(rt.settings.paths, k, v)  # native paths are not POSIX on Windows
    rt.secrets.generate("stalwart.admin_password", kind="password", owner_app="stalwart")
    records.upsert_app(rt.db, "stalwart", options={}, exposure="domain", auth_mode="app")
    yield rt
    rt.db.close()


def test_fresh_g1_deploy_creates_the_store_owned_by_the_image_user(rt, monkeypatch):
    """A fresh install pins generation 1; ``_prepare`` must create the store dirs as 2000:2000."""
    seen: list[tuple] = []
    monkeypatch.setattr(redeploy, "ensure_app_config_dirs", lambda *a, **k: seen.append((a, k)) or [])
    monkeypatch.setattr(redeploy, "write_docker_config", lambda *a: None)
    assert generations.fresh_generation(rt.registry, "stalwart") == 1
    generations.set_generation(rt.db, "stalwart", 1)  # what pin_fresh_generation writes for a fresh install
    m = generations.manifest_for(rt, "stalwart")
    assert m.generation == 1
    app = records.get_app(rt.db, "stalwart")
    redeploy._prepare(StubCtx(rt), m, app, None, alloc.allocate_app(rt, m, app.options, app.exposure))
    assert seen, "ensure_app_config_dirs was never called"
    _args, _kwargs = seen[-1]
    assert _args[1:3] == (2000, 2000)  # (dirs, uid, gid, ...)


def test_a_deploy_closes_the_folder_that_holds_the_keys_of_clyde(rt, monkeypatch, tmp_path):
    """The folder has the app's name, not its id: closing ``<config_root>/clyde`` would close nothing."""
    made: list[str] = []

    def create(dirs, *_a, **_k):
        for d in dirs:
            Path(d).mkdir(parents=True, exist_ok=True)
        (tmp_path / "cfg" / "Clyde").chmod(0o775)
        made.extend(dirs)
        return made

    closed: list[Path] = []
    real = redeploy.close_app_config
    monkeypatch.setattr(redeploy, "ensure_app_config_dirs", create)
    monkeypatch.setattr(redeploy, "ensure_virtual_root", lambda *a: None)
    monkeypatch.setattr(redeploy, "virtual_root_path_problem", lambda *a, **k: None)
    monkeypatch.setattr(redeploy, "write_docker_config", lambda *a: None)
    monkeypatch.setattr(redeploy, "close_app_config", lambda root, name: closed.append(Path(root, name)) or real(root, name))
    object.__setattr__(rt.settings.paths, "virtual_root", "/mnt/virtual-media")
    m = rt.registry.get("clyde")
    records.upsert_app(rt.db, "clyde", options={}, exposure="internal", auth_mode="app")
    app = records.get_app(rt.db, "clyde")
    for name, kind in (("admin_password", "password"), ("webhook_token", "token"), ("torbox_key", "api_key")):
        rt.secrets.set(f"clyde.{name}", "synthetic-value-0123456789", kind=kind)
    redeploy._prepare(StubCtx(rt), m, app, None, alloc.allocate_app(rt, m, app.options, app.exposure))
    assert made and closed == [tmp_path / "cfg" / "Clyde"]
    assert all(closed[0].name in Path(d).parts for d in made)  # every config bind of the app is below it
    if os.name == "posix":
        assert stat.S_IMODE(closed[0].stat().st_mode) == 0o770


# -- the ownership scan (records.app_config_dirs) follows the same rule


def test_the_ownership_scan_skips_the_g1_store_and_walks_g0(rt):
    """The scan chowns its dirs to puid:pgid, so it must never list an explicitly owned store."""
    records.mark_installed(rt.db, "stalwart", 1)
    generations.set_generation(rt.db, "stalwart", 0)
    name = rt.registry.get("stalwart").name
    assert name in records.app_config_dirs(rt.db, rt.registry)  # g0 runs as uid: media-owned
    generations.set_generation(rt.db, "stalwart", 1)
    assert name not in records.app_config_dirs(rt.db, rt.registry)  # g1: owned 2000:2000, never walked


def test_the_ownership_scan_skips_an_image_sidecars_config_subpath(rt):
    """Immich's Postgres sidecar runs as the image user and owns ``postgres/`` itself (999:999)."""
    records.upsert_app(rt.db, "immich", options={}, exposure="domain", auth_mode="app")
    records.mark_installed(rt.db, "immich", 0)
    assert "Immich" in records.app_config_dirs(rt.db, rt.registry)  # main runs uid: media-owned
    excl = records.app_config_excludes(rt.db, rt.registry)
    # only the database sidecar; the ml sidecar runs uid, so ml-cache stays walked
    assert excl == {"Immich": ["postgres"]}
    assert records.app_config_excludes(rt.db, rt.registry) == excl
    assert records.app_config_dirs(rt.db, rt.registry) == sorted(records.app_config_dirs(rt.db, rt.registry))


def test_media_owned_matches_the_owner_rule():
    settings = SimpleNamespace(media=SimpleNamespace(puid=911, pgid=911))
    for runs_as, owner in (("lsio", None), ("uid", None), ("image", None), ("image", "2000:2000"), ("image", "911:911")):
        m = _manifest(runs_as, owner)
        falls_through = owner is None and runs_as != "image"
        assert media_owned(m) is falls_through
        if falls_through:
            assert config_owner(m, settings) == (911, 911)
