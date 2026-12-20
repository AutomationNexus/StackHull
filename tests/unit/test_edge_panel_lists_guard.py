"""Changing the panel's trusted proxies or extra host names needs a recent sign-in; a host name is one line."""

from __future__ import annotations

import pytest
from _api_helpers import Api
from _auth_helpers import PASSWORD, Browser, freeze, setup_admin
from _cli_helpers import build_runtime
from pydantic import ValidationError

from stackhull.core.settings import EdgeSettings


@pytest.fixture
def api(state_dir, tmp_path, cheap_hash):
    rt = build_runtime(state_dir, tmp_path)
    yield Api(rt)
    rt.db.close()


@pytest.mark.parametrize("patch", [{"panel_proxies": ["192.168.1.100"]}, {"panel_hosts": ["panel.example.net"]}])
def test_a_panel_list_change_needs_a_recent_reauth(api, monkeypatch, patch):
    clock = freeze(monkeypatch)
    setup_admin(api)
    b = Browser(api)
    assert b.login().status_code == 200
    clock.advance(seconds=400)  # past the re-auth window
    r = b.request("PUT", "/api/settings/edge", json=patch)
    assert (r.status_code, r.json()["code"]) == (403, "reauth_required")
    assert b.request("PUT", "/api/settings/edge", json={key: [] for key in patch}).status_code == 200  # no change
    assert b.post("/api/auth/reauth", {"password": PASSWORD}).status_code == 200
    assert b.request("PUT", "/api/settings/edge", json=patch).status_code == 200


def test_the_local_token_needs_no_reauth(api):
    r = api.client().put("/api/settings/edge", json={"panel_proxies": ["192.168.1.100"]})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("bad", ["panel.example.net\n", "panel.example.net\nx"])
def test_a_panel_host_with_a_newline_is_refused(bad):
    with pytest.raises(ValidationError):
        EdgeSettings(panel_hosts=[bad])
