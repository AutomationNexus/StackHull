"""The federation doctor checks: the mode, this site's token and a hub's per-site tokens."""

from __future__ import annotations

from stackhull.core import federation_checks as checks

TARGET = "https://example.com"


def _site(site_id: str) -> dict[str, str]:
    return {"id": site_id, "name": site_id, "target": TARGET}


def test_the_token_check_is_silent_off_and_warns_without_a_token(cli):
    rt = cli.build()
    assert checks.check_token(rt.check_context) is None

    rt.store.update("federation", {"role": "spoke"}, actor="operator")
    warn = checks.check_token(rt.check_context)
    assert (warn.id, warn.status) == (checks.TOKEN_CHECK, "warn")
    assert "no federation token" in warn.summary

    rt.secrets.generate(checks.FEDERATION_SECRET, kind="api_key")
    assert checks.check_token(rt.check_context).status == "ok"


def test_the_sites_check_is_silent_off_a_hub(cli):
    rt = cli.build()
    assert checks.check_sites(rt.check_context) is None
    rt.store.update("federation", {"role": "spoke"}, actor="operator")
    assert checks.check_sites(rt.check_context) is None
