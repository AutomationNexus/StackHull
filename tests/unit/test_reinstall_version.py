"""A removed app that ran a newer version than the catalog's pin comes back with that version, not a downgrade."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from _lifecycle_helpers import StubCtx, make_runtime, serve, write_app

from stackhull.docker.controller import ComposeResult
from stackhull.docker.registry_client import RegistryError
from stackhull.lifecycle import preview, records
from stackhull.lifecycle.install import install_app
from stackhull.lifecycle.redeploy import LifecycleError
from stackhull.lifecycle.remove import remove_app

UPDATE = '    update: { scheme: semver, series: "^1\\\\.\\\\d+\\\\.\\\\d+$" }\n'
NOTE = "Web ran 1.5.0 before; that version is installed again."


@pytest.fixture
def rt(life, state_dir, tmp_path, monkeypatch):
    """``web`` pinned at 1.4.0, installed, with a config folder that has files in it."""
    server, port = serve()
    root = tmp_path / "apps"
    write_app(root, "web", port=port, mounts=[{"kind": "config", "target": "/config"}])
    doc = root / "web" / "app.yml"
    doc.write_text(doc.read_text(encoding="utf-8").replace('    tag: "1"\n', '    tag: "1.4.0"\n' + UPDATE), encoding="utf-8")
    rt = make_runtime(state_dir, root)
    life.runtimes.append(rt)
    rt.settings = rt.settings.model_copy(
        update={"paths": rt.settings.paths.model_copy(update={"config_root": (tmp_path / "config").as_posix()})})
    install_app(StubCtx(rt), "web")
    config = tmp_path / "config" / "Web"
    config.mkdir(parents=True)
    (config / "app.db").write_text("written by the version that ran", encoding="utf-8")
    yield rt
    server.shutdown()


def ran(rt, tag):
    """Record that ``web`` was updated (or moved) to ``tag``, then remove it."""
    digest = rt.images.resolve("example.com/web", tag).digest
    records.activate(rt.db, records.insert_deployment(
        rt.db, "web", image_refs={"main": {"repo": "example.com/web", "tag": tag, "digest": digest}}, render_hash="x"))
    remove_app(StubCtx(rt), "web")
    return digest


def installed_ref(rt):
    return records.active_deployment(rt.db, "web").image_refs["main"]


def shown(rt):
    return preview.install_sections(rt, rt.registry.get("web"))["install_note"]


def test_a_reinstall_keeps_the_newer_version_that_wrote_the_config(rt):
    digest = ran(rt, "1.5.0")
    assert shown(rt) == NOTE
    ctx = StubCtx(rt)
    install_app(ctx, "web")
    assert (installed_ref(rt)["tag"], installed_ref(rt)["digest"]) == ("1.5.0", digest)
    assert digest in (rt.paths.stacks / "web" / "compose.yml").read_text(encoding="utf-8")
    assert NOTE in ctx.text
    assert shown(rt) is None  # it is deployed again: nothing to announce


@pytest.mark.parametrize("emptied", [False, True])
def test_with_the_config_gone_the_reinstall_starts_fresh_on_the_catalog_version(rt, emptied):
    ran(rt, "1.5.0")
    config = Path(rt.settings.paths.config_root) / "Web"
    shutil.rmtree(config)
    if emptied:
        config.mkdir()
    assert shown(rt) is None
    install_app(StubCtx(rt), "web")
    assert installed_ref(rt)["tag"] == "1.4.0"


def test_a_version_below_the_catalog_moves_up_to_it(rt):
    ran(rt, "1.3.0")
    assert shown(rt) is None
    install_app(StubCtx(rt), "web")
    assert installed_ref(rt)["tag"] == "1.4.0"


@pytest.mark.parametrize("error", [None, "network", "not_found"])
def test_when_the_kept_version_cannot_be_downloaded_the_install_stops_and_says_why(rt, monkeypatch, error):
    """The way out is named only when the registry says the kept image is gone, not for another failed pull."""
    digest = ran(rt, "1.5.0")
    before = len(rt.docker.calls)
    asked, real = [], rt.images.resolve

    def resolve(image, tag):
        if tag != digest:
            return real(image, tag)
        asked.append((image, tag))
        if error:
            raise RegistryError(error, "no answer")

    monkeypatch.setattr(rt.images, "resolve", resolve)
    monkeypatch.setattr(rt.docker, "compose_pull", lambda *a, **k: ComposeResult(False, 1, ("manifest unknown",), 0.0))
    with pytest.raises(LifecycleError, match=r"last used by main 1\.5\.0.*nothing was installed") as info:
        install_app(StubCtx(rt), "web")
    gone, text = error == "not_found", str(info.value)
    assert asked == [("example.com/web", digest)]
    assert ("The registry no longer has main 1.5.0." in text) is gone
    assert (f"move {Path(rt.settings.paths.config_root).as_posix()}/Web to another place" in text) is gone
    assert ("Try again when the image can be downloaded." in text) is not gone
    assert not records.get_app(rt.db, "web").installed
    assert "compose_up" not in [c.method for c in rt.docker.calls[before:]]
