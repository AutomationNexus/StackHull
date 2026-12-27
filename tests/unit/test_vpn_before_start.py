"""``before_start`` on the shared VPN: the tunnel is replaced first, so the hook's own start is refused."""

from __future__ import annotations

from pathlib import Path

import pytest
from _lifecycle_helpers import StubCtx
from test_shared_vpn import SHARED, joined, srt, tunnel_id  # noqa: F401 - ``srt`` is a fixture

from stackhull.lifecycle import hookctx, records, redeploy, shared_vpn
from stackhull.lifecycle.hooks import HookLoader

HOOK = """\
from stackhull.links.formats import edit_config


def before_start(ctx):
    if ctx.app.exposure == "lan":
        edit_config(ctx, "app.ini", lambda text: text.replace("1", "0"), up_next=True)
"""


@pytest.fixture
def life(life, tmp_path, monkeypatch):
    """The apps of ``srt`` may join the VPN, and ``a`` has a hook that stops it around an edit."""
    build = life.build

    def with_vpn(**apps):
        (tmp_path / "apps" / "a").mkdir(parents=True)
        (tmp_path / "apps" / "a" / "hooks.py").write_text(HOOK, encoding="utf-8")
        apps["a"]["mounts"] = [{"kind": "config", "target": "/config"}]
        rt = build(**{k: {**v, "capabilities": ["vpn"]} for k, v in apps.items()})
        monkeypatch.setitem(hookctx._LOADERS, rt.registry, HookLoader(rt.registry, root=tmp_path / "apps"))
        return rt

    life.build = with_vpn
    return life


def test_a_port_that_opens_finds_the_edit_done_and_the_app_on_the_new_tunnel(srt, tmp_path, monkeypatch):  # noqa: F811
    # the default root is a system folder, which a test never writes to
    paths = srt.settings.paths.model_copy(update={"config_root": str(tmp_path / "config")})
    srt.settings = srt.settings.model_copy(update={"paths": paths})
    for mod in (redeploy, shared_vpn):
        monkeypatch.setattr(mod, "health_gate", lambda *a, **k: None)
    monkeypatch.setattr(redeploy.vpn_listeners, "verify", lambda *a, **k: None)
    records.upsert_app(srt.db, "a", options={"vpn": dict(SHARED)}, exposure="internal", auth_mode="none")
    redeploy.redeploy_app(StubCtx(srt), "a", installing=True)
    old = tunnel_id(srt)
    assert joined(srt, "a") == f"container:{old}"
    ini = Path(srt.settings.paths.config_root) / srt.registry.get("a").name / "app.ini"
    ini.parent.mkdir(parents=True, exist_ok=True)
    ini.write_text("flag = 1\n", encoding="utf-8")

    records.upsert_app(srt.db, "a", options={"vpn": dict(SHARED)}, exposure="lan", auth_mode="none")
    ctx = StubCtx(srt)
    redeploy.redeploy_app(ctx, "a")

    assert ini.read_text(encoding="utf-8") == "flag = 0\n"
    assert tunnel_id(srt) != old and joined(srt, "a") == f"container:{tunnel_id(srt)}"
    assert srt.docker.inspect_container("hull-a")["State"]["Running"]
    assert any("was not started again after the edit of app.ini" in line for line in ctx.lines)
