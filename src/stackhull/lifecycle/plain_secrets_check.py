"""Doctor check ``apps.plain_secrets``: a setting its app declares as a secret is still stored as plain text.

A value saved before the pack declared the name stays in the app's options, and in its rendered stack, until
``options.store`` saves the app's settings again, which moves it to the SecretStore. The app keeps working meanwhile,
so this is a warning. The result names the app and the setting, never the value; the hint says ``NAME=-`` since the
redaction of a check's text masks what follows a name that ends in SECRET or KEY.
"""

from __future__ import annotations

from stackhull.apps.registry import RegistryError
from stackhull.core.checks import CheckContext, CheckResult, register_check
from stackhull.lifecycle import app_env, records

CHECK = "apps.plain_secrets"


def check_plain_secrets(ctx: CheckContext) -> CheckResult | None:
    """Warn for each installed app with a declared secret in its options as plain text; ``None`` when no app declares one."""
    if ctx.db is None or ctx.registry is None:
        return None
    declared, found = False, {}
    for app_id in records.installed_apps(ctx.db):
        try:
            m = ctx.registry.get(app_id)
        except RegistryError:  # a custom app or a removed pack: reported elsewhere
            continue
        if not m.settings_extra_env.secrets:
            continue
        declared = True
        app = records.get_app(ctx.db, app_id)
        if names := sorted(app_env.plain_declared(m, app.options.get("extra_env") if app else None)):
            found[app_id] = names
    if not declared:
        return None
    if not found:
        return CheckResult(CHECK, "ok", "every setting an app declares as a secret is in the secret store")
    text = "; ".join(f"{app_id}: {', '.join(names)}" for app_id, names in found.items())
    app_id = next(iter(found))
    return CheckResult(
        CHECK, "warn", f"declared as secret by the app but still stored as plain text: {text}",
        f"enter a new value in the app's Settings tab under Advanced, or with `hull app settings {app_id} --env "
        "NAME=-`, then redeploy the app. Saving another change under Options, VPN or Advanced there moves the "
        "value it has, but one with a single quote or a backslash at the end stays until you enter a new one. Backups "
        "and update snapshots made before still hold the old value, so a new one is safer",
        {"apps": found},
    )  # fmt: skip


register_check(CHECK, check_plain_secrets, order=68, phases=["doctor"])
