"""Doctor checks for observe targets: their credentials, the apps that scrape them, and addresses they cannot reach.

Notes
-----
A host with no enabled target gets no result at all, so these checks stay silent until the operator adds one.
A target that needs a credential and has none gets no scrape file (the links sync leaves it out), so that state
is a warning rather than silence. No credential value is ever read here: only whether the secret exists.
"""

from __future__ import annotations

from stackhull.core.checks import CheckContext, CheckResult, register_check
from stackhull.core.settings import observe_address_is_v6

# Must match ``stackhull.lifecycle.observe_sync.SECRET_PREFIX``; a core module does not import the lifecycle layer.
SECRET_PREFIX = "observe-target-"
SECRETS_CHECK = "observe.secrets"
APPS_CHECK = "observe.apps"
IPV6_CHECK = "observe.ipv6"


def _enabled(ctx: CheckContext) -> list:
    return [t for t in getattr(getattr(ctx.settings, "observe", None), "targets", ()) if t.enabled]


def check_secrets(ctx: CheckContext) -> CheckResult | None:
    """Warn about enabled targets that need a credential and have no ``observe-target-<id>`` secret."""
    targets = _enabled(ctx)
    if not targets or ctx.secrets is None:
        return None
    missing = [t.id for t in targets if t.needs_secret and not ctx.secrets.exists(f"{SECRET_PREFIX}{t.id}")]
    if missing:
        return CheckResult(
            SECRETS_CHECK, "warn",
            f"{len(missing)} observe target credential(s) missing: {', '.join(missing)}; they are not scraped",
            "store each target's credential (secret observe-target-<id>); the next links sync writes its scrape file",
            {"missing": missing},
        )  # fmt: skip
    return CheckResult(SECRETS_CHECK, "ok", f"every observe target has what it needs ({len(targets)})",
                       data={"targets": len(targets), "missing": []})  # fmt: skip


def check_apps(ctx: CheckContext) -> CheckResult | None:
    """Warn when targets exist but Prometheus (or, for a pve target, the pve-exporter) is not installed."""
    targets = _enabled(ctx)
    if not targets or ctx.db is None:
        return None
    from stackhull.lifecycle import records  # lazy: keep the core package's import graph as it is

    installed = set(records.installed_apps(ctx.db))
    absent = [app for app, needed in (("prometheus", True), ("pve-exporter", any(t.kind == "pve" for t in targets)))
              if needed and app not in installed]  # fmt: skip
    if absent:
        return CheckResult(
            APPS_CHECK, "warn", f"observe targets are configured but {', '.join(absent)} is not installed",
            "install " + " and ".join(absent) + "; until then the targets are not scraped",
            {"absent": absent},
        )  # fmt: skip
    return CheckResult(APPS_CHECK, "ok", "the apps that scrape the observe targets are installed", data={"absent": []})


def check_ipv6(ctx: CheckContext) -> CheckResult | None:
    """Warn about targets at an IPv6 literal: the observe network has no IPv6 egress, so they cannot be reached."""
    targets = _enabled(ctx)
    if not targets:
        return None
    v6 = [t.id for t in targets if observe_address_is_v6(t.address)]
    if v6:
        return CheckResult(
            IPV6_CHECK, "warn", f"{len(v6)} observe target(s) at an IPv6 address: {', '.join(v6)}",
            "the observe network has no IPv6 egress; use an IPv4 address or a DNS name with an A record",
            {"targets": v6},
        )  # fmt: skip
    return CheckResult(IPV6_CHECK, "ok", "no observe target is at an IPv6 address", data={"targets": []})


register_check(SECRETS_CHECK, check_secrets, order=88, phases=["doctor"])
register_check(APPS_CHECK, check_apps, order=89, phases=["doctor"])
register_check(IPV6_CHECK, check_ipv6, order=90, phases=["doctor"])
