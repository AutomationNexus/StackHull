"""Doctor checks for federation: the mode, this site's token, and a hub's per-site tokens.

Notes
-----
A spoke with federation on but no token answers every hub request with 401, so that state is a
warning rather than silence. A hub's warning names only the sites whose token file is absent; no
token value is ever read here.
"""

from __future__ import annotations

from stackhull.core.checks import CheckContext, CheckResult, register_check

# Must match ``stackhull.api.deps.FEDERATION_SECRET``; a core module cannot import the API layer.
FEDERATION_SECRET = "federation-token"
MODE_CHECK = "federation.mode"
TOKEN_CHECK = "federation.token"
SITES_CHECK = "federation.sites"
LOGS_CHECK = "federation.logs"


def _site_secret(site_id: str) -> str:
    """Return the SecretStore name of one site's token."""
    return f"federation-{site_id}"


def check_mode(ctx: CheckContext) -> CheckResult | None:
    """Say which federation role this site plays; always ok (the role itself is the answer)."""
    fed = getattr(ctx.settings, "federation", None)
    role = getattr(fed, "role", "off")
    if role == "hub":
        count = len(getattr(fed, "sites", ()))
        return CheckResult(MODE_CHECK, "ok", f"federation hub with {count} site(s)",
                           data={"role": role, "sites": count})  # fmt: skip
    if role == "spoke":
        return CheckResult(MODE_CHECK, "ok", "federation spoke", data={"role": role})
    return CheckResult(MODE_CHECK, "ok", "federation is off", data={"role": "off"})


def check_token(ctx: CheckContext) -> CheckResult | None:
    """Warn when federation is on but this site has no token for a hub to present."""
    role = getattr(getattr(ctx.settings, "federation", None), "role", "off")
    if role == "off" or ctx.secrets is None:
        return None
    if ctx.secrets.exists(FEDERATION_SECRET):
        return CheckResult(TOKEN_CHECK, "ok", "a federation token is present", data={"present": True})
    return CheckResult(
        TOKEN_CHECK, "warn", "no federation token: the hub cannot read this site",
        "mint one with `hull federation token mint` (or POST /api/federation/token from an admin session)",
        {"present": False},
    )  # fmt: skip


def check_sites(ctx: CheckContext) -> CheckResult | None:
    """Warn on a hub about sites whose ``federation-<id>`` token file is missing."""
    fed = getattr(ctx.settings, "federation", None)
    if getattr(fed, "role", "off") != "hub" or ctx.secrets is None:
        return None
    sites = list(getattr(fed, "sites", ()))
    # A disabled site is deliberately not polled, so a missing token for it is not a warning.
    missing = [site.id for site in sites
               if site.enabled and not ctx.secrets.exists(_site_secret(site.id))]  # fmt: skip
    if missing:
        return CheckResult(
            SITES_CHECK, "warn",
            f"{len(missing)} federation site token(s) missing: {', '.join(missing)}",
            "store each site's token with `hull federation site token <site id> --stdin` (mint it on the site with `hull federation token mint`)",
            {"missing": missing},
        )  # fmt: skip
    return CheckResult(SITES_CHECK, "ok", f"every federation site has a token ({len(sites)})",
                       data={"sites": len(sites), "missing": []})  # fmt: skip


def check_logs(ctx: CheckContext) -> CheckResult | None:
    """Report whether this host collects site logs: only a hub needs Loki, and only a hub may lack it."""
    fed = getattr(ctx.settings, "federation", None)
    role = getattr(fed, "role", "off")
    if role != "hub":
        return CheckResult(LOGS_CHECK, "ok", "no site logs are collected (not a hub)", data={"role": role})
    if ctx.db is None:
        return None
    from stackhull.lifecycle import records  # lazy: keep the core package's import graph as it is

    if "loki" in records.installed_apps(ctx.db):
        return CheckResult(LOGS_CHECK, "ok", "the hub collects site logs into Loki", data={"role": role, "loki": True})
    return CheckResult(
        LOGS_CHECK, "warn", "the hub has no log store; site logs are not collected",
        "install Loki on the hub, or site logs stay on each spoke",
        {"role": role, "loki": False},
    )  # fmt: skip


register_check(MODE_CHECK, check_mode, order=84, phases=["doctor"])
register_check(TOKEN_CHECK, check_token, order=85, phases=["doctor"])
register_check(SITES_CHECK, check_sites, order=86, phases=["doctor"])
register_check(LOGS_CHECK, check_logs, order=87, phases=["doctor"])
