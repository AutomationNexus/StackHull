"""A redeploy repairs a stored ``app`` mode once its manifest no longer declares a login (CrossSeed)."""

from __future__ import annotations

import pytest
from _lifecycle_helpers import StubCtx, serve

from stackhull.lifecycle import records
from stackhull.lifecycle.install import install_app
from stackhull.lifecycle.redeploy import redeploy_app


@pytest.fixture
def server():
    srv, port = serve()
    srv.port = port
    yield srv
    srv.shutdown()


def _installed(life, server):
    """Install a fixture app with no own login, like CrossSeed after its login was removed from the manifest."""
    rt = life.build(web=dict(own_login=False, port=server.port))
    install_app(StubCtx(rt), "web", acknowledged=["web"])  # a lan page with no login is the acknowledged risk
    return rt


def test_redeploy_moves_a_stored_app_mode_to_the_manifest_default(life, server):
    rt = _installed(life, server)
    records.upsert_app(rt.db, "web", options={}, exposure="lan", auth_mode="app")  # the row an older manifest wrote
    ctx = StubCtx(rt)
    redeploy_app(ctx, "web")
    assert records.get_app(rt.db, "web").auth_mode == "sso"
    assert any("no longer declares a login" in line for line in ctx.lines)


def test_redeploy_leaves_a_stored_mode_the_manifest_allows(life, server):
    rt = _installed(life, server)
    records.upsert_app(rt.db, "web", options={}, exposure="lan", auth_mode="sso")
    ctx = StubCtx(rt)
    redeploy_app(ctx, "web")
    assert records.get_app(rt.db, "web").auth_mode == "sso"
    assert not any("no longer declares a login" in line for line in ctx.lines)
