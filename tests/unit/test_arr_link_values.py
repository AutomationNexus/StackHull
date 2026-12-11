"""The values the Prowlarr and Sonarr link hooks write follow the app's own port and category, not literals."""

from __future__ import annotations

from types import SimpleNamespace

from stackhull.apps.prowlarr import hooks as prowlarr
from stackhull.apps.sonarr import hooks as sonarr


class _Secret:
    def __init__(self, value):
        self.value = value

    def reveal(self):
        return self.value


def _ctx(app_id, port):
    return SimpleNamespace(
        app=SimpleNamespace(id=app_id, http_port=port), http=SimpleNamespace(headers={}),
        secrets={"api_key": _Secret("own-key")}, remember=lambda *_a: None,
        link=SimpleNamespace(managed_refs=()))


class _Secrets(dict):
    def get(self, name):
        return self[name]


def _provider():
    secrets = {"api_key": _Secret("p-key"), "webui_username": _Secret("u"), "webui_password": _Secret("p")}
    return SimpleNamespace(id="sonarr", alias="sonarr", port=8989, secret=lambda n: secrets[n])


def test_prowlarr_writes_its_own_url_from_the_port_it_runs_on(monkeypatch):
    seen = {}
    monkeypatch.setattr(prowlarr, "ensure_application", lambda ctx, api, **kw: seen.update(kw) or [])
    ctx = _ctx("prowlarr", 19696)
    ctx.secrets = _Secrets(ctx.secrets)
    prowlarr.link_arr_tv(ctx, _provider())
    assert seen["values"]["prowlarrUrl"] == "http://prowlarr:19696"
    assert seen["values"]["baseUrl"] == "http://sonarr:8989"


def test_sonarr_uses_one_category_for_both_download_clients(monkeypatch):
    seen = {}
    monkeypatch.setattr(sonarr, "CATEGORY", "tv-custom")
    monkeypatch.setattr(sonarr, "ensure_download_client", lambda ctx, api, **kw: seen.update(kw) or [])
    monkeypatch.setattr(sonarr, "link_sab", lambda ctx, provider, api, category: seen.update(sab=category) or [])
    ctx = _ctx("sonarr", 8989)
    ctx.secrets = _Secrets(ctx.secrets)
    sonarr.link_torrent_client(ctx, _provider())
    sonarr.link_usenet_client(ctx, _provider())
    assert seen["values"]["tvCategory"] == "tv-custom" and seen["sab"] == "tv-custom"
