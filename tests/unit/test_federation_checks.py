"""The federation doctor checks: the mode, this site's token and a hub's per-site tokens."""

from __future__ import annotations

from stackhull.core import federation_checks as checks

TARGET = "https://example.com"


def _site(site_id: str) -> dict[str, str]:
    return {"id": site_id, "name": site_id, "target": TARGET}


def test_the_mode_reflects_the_role(cli):
    rt = cli.build()
    assert checks.check_mode(rt.check_context).status == "ok"
    assert "off" in checks.check_mode(rt.check_context).summary

    rt.store.update("federation", {"role": "spoke"}, actor="operator")
    assert "spoke" in checks.check_mode(rt.check_context).summary

    rt.store.update("federation", {"role": "hub", "sites": [_site("a")]}, actor="operator")
    hub = checks.check_mode(rt.check_context)
    assert hub.status == "ok" and hub.data["sites"] == 1


def test_the_token_check_is_silent_off_and_warns_without_a_token(cli):
    rt = cli.build()
    assert checks.check_token(rt.check_context) is None

    rt.store.update("federation", {"role": "spoke"}, actor="operator")
    warn = checks.check_token(rt.check_context)
    assert (warn.id, warn.status) == (checks.TOKEN_CHECK, "warn")
    assert "no federation token" in warn.summary

    rt.secrets.generate(checks.FEDERATION_SECRET, kind="api_key")
    assert checks.check_token(rt.check_context).status == "ok"


def test_the_sites_check_names_the_missing_tokens(cli):
    rt = cli.build()
    rt.store.update("federation", {"role": "hub", "sites": [_site("a"), _site("b")]}, actor="operator")
    rt.secrets.generate("federation-a", kind="api_key")
    res = checks.check_sites(rt.check_context)
    assert res.status == "warn" and res.data["missing"] == ["b"]
    assert "b" in res.summary

    rt.secrets.generate("federation-b", kind="api_key")
    assert checks.check_sites(rt.check_context).status == "ok"


def test_a_disabled_site_without_a_token_is_not_a_warning(cli):
    rt = cli.build()
    on = {**_site("a"), "enabled": True}
    off = {**_site("b"), "enabled": False}
    rt.store.update("federation", {"role": "hub", "sites": [on, off]}, actor="operator")
    rt.secrets.generate("federation-a", kind="api_key")
    assert checks.check_sites(rt.check_context).status == "ok"


def test_the_sites_check_is_silent_off_a_hub(cli):
    rt = cli.build()
    assert checks.check_sites(rt.check_context) is None
    rt.store.update("federation", {"role": "spoke"}, actor="operator")
    assert checks.check_sites(rt.check_context) is None
