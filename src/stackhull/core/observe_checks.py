"""Doctor checks for push observe: a hub's agents and ingest, a spoke's push setup, and 1.x leftovers.

Notes
-----
``observe.agents`` and ``observe.ingest`` speak on a hub only, ``observe.push`` on a spoke only; each is silent in
every other role. ``observe.legacy`` speaks wherever the 1.x upgrade left something for the operator. No token
value or hash is ever read here: only whether an agent holds a live token and whether the spoke's secret exists.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from stackhull.core.checks import CheckContext, CheckResult, register_check

AGENTS_CHECK = "observe.agents"
INGEST_CHECK = "observe.ingest"
PUSH_CHECK = "observe.push"
LEGACY_CHECK = "observe.legacy"
PUSH_SECRET = "observe-push-token"  # a spoke's push token (settings.FederationSettings names it too)
INGEST_APPS = ("prometheus", "loki")
LEGACY_APP = "pve-exporter"
# The hub's push receiver (the ingest routes and Prometheus' remote-write receiver) ships in a later build of 2.0;
# until then a hub with Prometheus and Loki is told so instead of being reported ready.
RECEIVER_READY = False
_now = lambda: datetime.now(UTC).timestamp()  # noqa: E731  # a seam for the tests


def _role(ctx: CheckContext) -> str:
    return getattr(getattr(ctx.settings, "federation", None), "role", "off")


def _installed(ctx: CheckContext) -> set[str]:
    from stackhull.lifecycle import records  # lazy: keep the core package's import graph as it is

    return set(records.installed_apps(ctx.db))


def check_agents(ctx: CheckContext) -> CheckResult | None:
    """On a hub: warn about expected agents with no live token, that never pushed, or that went silent."""
    if _role(ctx) != "hub" or ctx.db is None:
        return None
    from stackhull.observe import registry, state, tokens  # lazy, as above

    agents = registry.agents(ctx.settings)
    if not agents:
        return CheckResult(AGENTS_CHECK, "info", "no observe agent is registered on this hub",
                           "add one with `hull observe agent add <id>`, then mint its token", {"agents": 0})  # fmt: skip
    live = {agent_id for _, agent_id in tokens.live_digests(ctx.db)}
    states = state.all_states(ctx.db)
    silent_s = ctx.settings.observe.agent_silent_s
    now = _now()
    no_token, never, silent = [], [], []
    for a in agents:
        if not a.expected:
            continue
        st = states.get(a.id)
        if a.id not in live:
            no_token.append(a.id)
        elif st is None or not st.last_push_at:
            never.append(a.id)
        elif now - st.last_push_ts > silent_s:
            silent.append(a.id)
    data: dict[str, Any] = {"agents": len(agents), "no_token": no_token, "never_pushed": never, "silent": silent}
    if silent:
        return CheckResult(AGENTS_CHECK, "warn",
                           f"{len(silent)} observe agent(s) silent for over {silent_s} s: {', '.join(silent)}",
                           "check the agent host and its Alloy; its token may have been revoked", data)  # fmt: skip
    if no_token or never:
        parts = ([f"without a token: {', '.join(no_token)}"] if no_token else []) + (
            [f"never pushed: {', '.join(never)}"] if never else [])  # fmt: skip
        return CheckResult(AGENTS_CHECK, "warn", "observe agent(s) " + "; ".join(parts),
                           "mint a token with `hull observe agent token mint <id>` and install it on the agent host",
                           data)  # fmt: skip
    return CheckResult(AGENTS_CHECK, "ok", f"every expected observe agent is pushing ({len(agents)})", data=data)


def check_ingest(ctx: CheckContext) -> CheckResult | None:
    """On a hub: warn when Prometheus or Loki is missing, or the push receiver is not available yet."""
    if _role(ctx) != "hub" or ctx.db is None:
        return None
    absent = [app for app in INGEST_APPS if app not in _installed(ctx)]
    if absent:
        return CheckResult(INGEST_CHECK, "warn", f"this hub cannot store pushes: {', '.join(absent)} not installed",
                           "install " + " and ".join(absent), {"absent": absent, "receiver": RECEIVER_READY})  # fmt: skip
    if not RECEIVER_READY:
        return CheckResult(INGEST_CHECK, "warn", "the push receiver is not available in this build yet",
                           "agents cannot push to this hub until a build with the receiver is installed",
                           {"absent": [], "receiver": False})  # fmt: skip
    return CheckResult(INGEST_CHECK, "ok", "this hub stores pushed metrics and logs",
                       data={"absent": [], "receiver": True})  # fmt: skip


def check_push(ctx: CheckContext) -> CheckResult | None:
    """On a spoke: warn when the hub URL or the push token is missing."""
    if _role(ctx) != "spoke":
        return None
    hub_url = getattr(ctx.settings.federation, "hub_url", None)
    token = bool(ctx.secrets is not None and ctx.secrets.exists(PUSH_SECRET))
    missing = ([] if hub_url else ["hub_url"]) + ([] if token else ["push token"])
    data = {"hub_url": bool(hub_url), "token": token}
    if missing:
        return CheckResult(PUSH_CHECK, "warn", f"this spoke cannot push to its hub: no {' and no '.join(missing)}",
                           "set federation.hub_url and store the token the hub minted for this site "
                           f"(secret {PUSH_SECRET})", data)  # fmt: skip
    return CheckResult(PUSH_CHECK, "ok", "this spoke has a hub URL and a push token", data=data)


def check_legacy(ctx: CheckContext) -> CheckResult | None:
    """Warn about 1.x leftovers: an installed pve-exporter app and entries the upgrade could not migrate."""
    if ctx.db is None:
        return None
    from stackhull.observe import upgrade  # lazy, as above

    outcome = upgrade.result(ctx.db)
    raw = (outcome or {}).get("unmigrated") or []
    unmigrated = [u for u in raw if isinstance(u, dict)]
    leftover = LEGACY_APP in _installed(ctx)
    if outcome is None and not leftover:
        return None
    data = {"pve_exporter": leftover, "unmigrated": [
        {k: str(u.get(k, "")) for k in ("what", "id", "reason")} for u in unmigrated]}  # fmt: skip
    parts, hints = [], []
    if leftover:
        parts.append("the 1.x pve-exporter app is still installed")
        hints.append("Proxmox metrics now come from a node agent: remove it with `hull remove pve-exporter`")
    if unmigrated:
        ids = ", ".join(f"{u.get('what', '?')} {u.get('id', '?')}" for u in unmigrated)
        parts.append(f"{len(unmigrated)} 1.x observe entr{'y' if len(unmigrated) == 1 else 'ies'} not migrated: {ids}")
        hints.append("re-add each as an agent with `hull observe agent add <id>`")
    if parts:
        return CheckResult(LEGACY_CHECK, "warn", "; ".join(parts), "; ".join(hints), data)
    return CheckResult(LEGACY_CHECK, "ok", "nothing is left over from 1.x observe", data=data)


register_check(AGENTS_CHECK, check_agents, order=84, phases=["doctor"])
register_check(INGEST_CHECK, check_ingest, order=85, phases=["doctor"])
register_check(PUSH_CHECK, check_push, order=86, phases=["doctor"])
register_check(LEGACY_CHECK, check_legacy, order=87, phases=["doctor"])
