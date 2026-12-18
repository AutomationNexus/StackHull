"""Doctor checks for push observe: a hub's agents and ingest, a spoke's push setup, and 1.x leftovers.

Notes
-----
``observe.agents`` speaks on a hub, and elsewhere only to say that registered agents need the hub role;
``observe.ingest`` speaks on a hub only, ``observe.push`` on a spoke (and on a hub that pushes to itself). ``observe.legacy`` speaks wherever the 1.x upgrade left something for the operator. No token
value or hash is ever read here: only whether an agent holds a live token and whether the spoke's secret exists.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from stackhull.observe import loki_login
from stackhull.observe.prometheus_login import rendered_with_login
from stackhull.core.checks import CheckContext, CheckResult, register_check

AGENTS_CHECK = "observe.agents"
INGEST_CHECK = "observe.ingest"
PUSH_CHECK = "observe.push"
LEGACY_CHECK = "observe.legacy"
PUSH_SECRET = "observe-push-token"  # a spoke's push token (settings.FederationSettings names it too)
INGEST_APPS = ("prometheus", "loki")
LEGACY_APP = "pve-exporter"
RECEIVER_FLAG = "--web.enable-remote-write-receiver"  # render.compose.HUB_COMMAND adds it on a hub
WEB_CONFIG_FLAG = "--web.config.file="  # Prometheus' login (web.yml), in its app.yml command
# The hub's push receiver (the ingest routes and Prometheus' remote-write receiver) ships in a later build of 2.0;
# until then a hub with Prometheus and Loki is told so instead of being reported ready, token and push advice is
# info only, no push token can be minted (the agents routes refuse it), and the API reports ``receiver_ready``.
# The single switch: the build that ships the receiver sets it True. Read it as ``observe_checks.RECEIVER_READY`` at
# call time (never ``from ... import``), so a test can monkeypatch it.
RECEIVER_READY = True
_now = lambda: datetime.now(UTC).timestamp()  # noqa: E731  # a seam for the tests


def _role(ctx: CheckContext) -> str:
    return getattr(getattr(ctx.settings, "federation", None), "role", "off")


def _installed(ctx: CheckContext) -> set[str]:
    from stackhull.lifecycle import records  # lazy: keep the core package's import graph as it is

    return set(records.installed_apps(ctx.db))


def check_agents(ctx: CheckContext) -> CheckResult | None:
    """On a hub: warn about expected agents with no live token, that never pushed, or that went silent.

    Until the push receiver ships (``RECEIVER_READY``) no token can be minted and nothing can push, so agents
    without a token or a push are only reported (info).

    Off a hub: warn when agents are registered anyway (the 1.x upgrade on a host whose role is not hub), since no
    token can be minted for them and nothing accepts their pushes; silent otherwise.
    """
    if ctx.db is None:
        return None
    from stackhull.observe import registry, state, tokens  # lazy, as above

    agents = registry.agents(ctx.settings)
    role = _role(ctx)
    if role != "hub":
        if not agents:
            return None
        return CheckResult(AGENTS_CHECK, "warn",
                           f"{len(agents)} observe agent(s) registered, but this host's federation role is {role}",
                           "only a hub mints tokens and accepts pushes: make this host the hub with "
                           "`hull federation role hub`, or remove the agents with `hull observe agent rm <id>`",
                           {"agents": len(agents), "role": role})  # fmt: skip
    if not agents:
        then = ", then mint its token" if RECEIVER_READY else "; tokens can be minted once the push receiver ships"
        return CheckResult(AGENTS_CHECK, "info", "no observe agent is registered on this hub",
                           f"add one with `hull observe agent add <id>`{then}", {"agents": 0})  # fmt: skip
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
    if (no_token or never) and not RECEIVER_READY:
        waiting = no_token + never
        return CheckResult(AGENTS_CHECK, "info", f"{len(waiting)} observe agent(s) waiting for the push receiver",
                           "nothing to do yet: the push receiver is not available in this build; a later build "
                           "lets you mint their tokens", data)  # fmt: skip
    if no_token or never:
        parts = ([f"without a token: {', '.join(no_token)}"] if no_token else []) + (
            [f"never pushed: {', '.join(never)}"] if never else [])  # fmt: skip
        return CheckResult(AGENTS_CHECK, "warn", "observe agent(s) " + "; ".join(parts),
                           "mint a token with `hull observe agent token mint <id>` and install it on the agent host",
                           data)  # fmt: skip
    return CheckResult(AGENTS_CHECK, "ok", f"every expected observe agent is pushing ({len(agents)})", data=data)


def _web_config_rendered(ctx: CheckContext) -> bool | None:
    """Whether the rendered Prometheus starts with its login (``--web.config.file``); None: nothing to judge.

    A Prometheus rendered by a build before the login existed has none, and anything on its network can write to
    the receiver; its next redeploy generates the login and renders it.
    """
    paths = getattr(ctx, "paths", None)
    return None if paths is None else rendered_with_login(paths)  # unreadable: None, as on a host that is no hub


def _loki_without_login(ctx: CheckContext) -> bool:
    """Whether an installed Loki was rendered without its login gateway (a build before it); False: nothing to judge."""
    paths = getattr(ctx, "paths", None)
    return paths is not None and "loki" in _installed(ctx) and loki_login.rendered_with_login(paths) is False


def _receiver_rendered(ctx: CheckContext) -> bool | None:
    """Whether the hub's rendered Prometheus compose file carries the remote-write receiver flag.

    None when there is no state tree to look in (nothing to judge). The flag is added at render time on a hub
    only (``render.compose.HUB_COMMAND``), so a host that became a hub after Prometheus was rendered lacks it
    until a redeploy. Reading the file is cheap and needs no network probe.
    """
    paths = getattr(ctx, "paths", None)
    if paths is None:
        return None
    try:
        text = (paths.stacks / "prometheus" / "compose.yml").read_text(encoding="utf-8")
    except OSError:
        return False
    return RECEIVER_FLAG in text


def check_ingest(ctx: CheckContext) -> CheckResult | None:
    """On a hub: warn when Prometheus or Loki is missing, or the push receiver is not available yet.

    On any host: warn when an installed Prometheus was rendered without its login (an upgrade queues the redeploy
    that adds it; this says so until it ran).
    """
    if ctx.db is None:
        return None
    if _role(ctx) != "hub":
        paths = getattr(ctx, "paths", None)
        if paths is not None and "prometheus" in _installed(ctx) and rendered_with_login(paths) is False:
            return CheckResult(INGEST_CHECK, "warn", "Prometheus on this host was rendered without its login",
                               "redeploy it (`hull redeploy prometheus`) so only StackHull can read or write it",
                               {"login": False})  # fmt: skip
        if _loki_without_login(ctx):
            return CheckResult(INGEST_CHECK, "warn", "Loki on this host was rendered without its login",
                               "redeploy it (`hull redeploy loki`) so only StackHull can read or write it",
                               {"login": False})  # fmt: skip
        return None
    absent = [app for app in INGEST_APPS if app not in _installed(ctx)]
    if absent:
        return CheckResult(INGEST_CHECK, "warn", f"this hub cannot store pushes: {', '.join(absent)} not installed",
                           "install " + " and ".join(absent), {"absent": absent, "receiver": RECEIVER_READY})  # fmt: skip
    if not RECEIVER_READY:
        return CheckResult(INGEST_CHECK, "warn", "the push receiver is not available in this build yet",
                           "agents cannot push to this hub until a build with the receiver is installed",
                           {"absent": [], "receiver": False})  # fmt: skip
    if _receiver_rendered(ctx) is False:
        return CheckResult(INGEST_CHECK, "warn", "Prometheus on this hub was rendered without its remote-write receiver",
                           "redeploy it (`hull redeploy prometheus`) so pushed metrics can be stored",
                           {"absent": [], "receiver": False})  # fmt: skip
    if _web_config_rendered(ctx) is False:
        return CheckResult(INGEST_CHECK, "warn", "Prometheus on this hub was rendered without its login",
                           "redeploy it (`hull redeploy prometheus`) so only StackHull can write to it",
                           {"absent": [], "receiver": True, "login": False})  # fmt: skip
    if _loki_without_login(ctx):
        return CheckResult(INGEST_CHECK, "warn", "Loki on this hub was rendered without its login",
                           "redeploy it (`hull redeploy loki`) so only StackHull can write to it",
                           {"absent": [], "receiver": True, "login": False})  # fmt: skip
    return CheckResult(INGEST_CHECK, "ok", "this hub stores pushed metrics and logs",
                       data={"absent": [], "receiver": True})  # fmt: skip


def check_push(ctx: CheckContext) -> CheckResult | None:
    """On a spoke: warn when the hub URL, the push token or the site id is missing.

    On a hub, speak only when it holds a push token (it pushes to itself) and has no site id. The observe sync skips
    the push without a site id (no ``site`` label to stamp), so this check is where that shows. Until this build can
    store and use a push token (``RECEIVER_READY``), nothing is a warning: a missing hub URL is only reported (info)
    and a missing token is not mentioned, since no hub can mint one yet.
    """
    role = _role(ctx)
    token = bool(ctx.secrets is not None and ctx.secrets.exists(PUSH_SECRET))
    site = getattr(getattr(ctx.settings, "site", None), "id", None)
    no_site = ("the push is skipped: this site has no site id", "set it with `hull setup --site-id <slug>`")
    if role == "hub":
        if token and not site and RECEIVER_READY:
            return CheckResult(PUSH_CHECK, "warn", f"this hub holds a push token, but {no_site[0]}", no_site[1],
                               {"token": True, "site_id": False})  # fmt: skip
        return None
    if role != "spoke":
        return None
    hub_url = getattr(ctx.settings.federation, "hub_url", None)
    missing = ([] if hub_url else ["hub_url"]) + ([] if token or not RECEIVER_READY else ["push token"])
    data = {"hub_url": bool(hub_url), "token": token}
    if not missing and not token:
        return CheckResult(PUSH_CHECK, "info", "this spoke has a hub URL; pushing to the hub comes in a later build",
                           "nothing to do yet: a build with the push receiver will ask for the push token", data)  # fmt: skip
    if missing and not RECEIVER_READY:
        return CheckResult(PUSH_CHECK, "info", "this spoke has no hub URL; pushing to the hub comes in a later build",
                           "set it with `hull federation role spoke --hub-url <url>`", data)  # fmt: skip
    if missing:
        return CheckResult(PUSH_CHECK, "warn", f"this spoke cannot push to its hub: no {' and no '.join(missing)}",
                           "set federation.hub_url and store the token the hub minted for this site with "
                           "`hull federation push-token set`", data)  # fmt: skip
    if not site:
        return CheckResult(PUSH_CHECK, "warn", f"this spoke has a hub URL and a push token, but {no_site[0]}",
                           no_site[1], {**data, "site_id": False})  # fmt: skip
    return CheckResult(PUSH_CHECK, "ok", "this spoke has a hub URL and a push token", data=data)


def check_legacy(ctx: CheckContext) -> CheckResult | None:
    """Report 1.x leftovers: entries the upgrade could not migrate, kept 1.x credentials, an installed pve-exporter.

    Unmigrated entries warn. Until agents can push (``RECEIVER_READY``), a host whose upgrade found 1.x targets or
    sites warns too: the upgrade stopped scraping them at once, and the agents that replace them report only once a
    build with the push receiver is installed. Kept credentials are info: the upgrade leaves them so a rollback to
    1.x still has them. The pve-exporter is named (info) only once agents can push; until then removing it gains
    nothing.
    """
    if ctx.db is None:
        return None
    from stackhull.observe import upgrade  # lazy, as above

    outcome = upgrade.result(ctx.db)
    raw = (outcome or {}).get("unmigrated") or []
    unmigrated = [u for u in raw if isinstance(u, dict)]
    leftover = RECEIVER_READY and LEGACY_APP in _installed(ctx)
    counts = (outcome or {}).get("counts") or {}
    found_1x = bool(unmigrated) or any(isinstance(n, int) and n > 0 for n in counts.values())
    gap = not RECEIVER_READY and found_1x  # the upgrade found 1.x targets or sites: nothing scrapes them now
    try:
        kept = upgrade.legacy_secrets(ctx.secrets) if ctx.secrets is not None else []
    except Exception:  # a secrets store that cannot list never fails the doctor
        kept = []
    if outcome is None and not leftover and not kept:
        return None
    data = {"pve_exporter": leftover, "legacy_secrets": kept, "not_scraped": gap, "unmigrated": [
        {k: str(u.get(k, "")) for k in ("what", "id", "reason")} for u in unmigrated]}  # fmt: skip
    parts, hints = [], []
    if gap:
        parts.append("1.x targets are no longer scraped; push agents arrive in a later build")
        hints.append("the upgrade stopped the 1.x scrapes and federation at once; the agents it created report "
                     "once a build with the push receiver is installed")  # fmt: skip
    if unmigrated:
        ids = ", ".join(f"{u.get('what', '?')} {u.get('id', '?')}" for u in unmigrated)
        parts.append(f"{len(unmigrated)} 1.x observe entr{'y' if len(unmigrated) == 1 else 'ies'} not migrated: {ids}")
        hints.append("re-add each as an agent with `hull observe agent add <id>`")
    if kept:
        parts.append(f"{len(kept)} 1.x observe credential(s) kept for a rollback to 1.x: {', '.join(kept)}")
        hints.append("nothing to do: 2.0 never reads them; they are kept so a rollback to 1.x still has its "
                     "credentials")  # fmt: skip
    if leftover:
        parts.append("the 1.x pve-exporter app is still installed")
        hints.append("Proxmox metrics now come from a node agent: remove it with `hull remove pve-exporter`")
    if parts:
        return CheckResult(LEGACY_CHECK, "warn" if unmigrated or gap else "info", "; ".join(parts), "; ".join(hints),
                           data)  # fmt: skip
    return CheckResult(LEGACY_CHECK, "ok", "nothing is left over from 1.x observe", data=data)


register_check(AGENTS_CHECK, check_agents, order=84, phases=["doctor"])
register_check(INGEST_CHECK, check_ingest, order=85, phases=["doctor"])
register_check(PUSH_CHECK, check_push, order=86, phases=["doctor"])
register_check(LEGACY_CHECK, check_legacy, order=87, phases=["doctor"])
