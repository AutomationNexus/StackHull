"""The observe sync: Prometheus's and Loki's retention, the observe alert rules, and the bundled Alloy's hub push.

Notes
-----
These files belong to no link, so no hook writes them. This module writes them through a hook context of the app
that reads them. The alert rules and Alloy's push files are listed in ``.hook-files`` (a re-render keeps them, drift
never reports them). ``prometheus.yml`` and ``loki.yml`` are not: their templates render the same retention from the
``observe`` template context, so they are written as render output (``Files._write_rendered``, which drops an entry an
earlier 2.0 build listed) and their drift baseline row is refreshed after a write. A rollback to a build without that
context then renders its own template over them instead of keeping this build's files.

The sync runs as sections, each under its own app lock, one after the other and never nested, so the
``core/locks.py`` order is never at stake (a section that finds its lock held by the caller runs under it):
``app:prometheus`` -> ``app:grafana`` -> ``app:loki`` -> ``app:alloy``.

Each section waits at most ``LOCK_WAIT_S`` for its lock. A busy (or out of order) lock skips that section and asks
for one more links sync about ``RETRY_S`` later (``request_retry``; the ``observe.sync_retry`` schedule queues it
unless a links sync is already queued), so a skipped section is repaired within minutes, not at the nightly sync.

Retention: neither Prometheus nor Loki takes it from the environment and an app's ``command`` is not templated, so
the Prometheus section writes ``prometheus.yml`` and the ``app:loki`` section writes ``loki.yml`` themselves
(``observe.retention``: the install template rendered with this host's retention, the bytes a re-render writes, so a
file the last render wrote is not rewritten or restarted). A file the install did not render is never created here. A
changed ``prometheus.yml`` restarts Prometheus (marked pending in ``stacks/prometheus/.observe-sync.json`` before
the write, so a sync cut off after it still restarts); with less than ``RESTART_MIN_S`` left on the hook clock the
restart is left pending and a links sync is requested. Loki restarts only when its bytes changed.

The 1.x pull model is gone: the Prometheus section removes any ``scrape/observe_*`` or ``scrape/federation-*`` file
(and credential) a 1.x install left in Prometheus's files root, and restarts Prometheus once when one went. The
scrape files of a bundled app a release retired (``pve-exporter``) go the same way once that app is not installed.

The observe alert rules (``alerting/observe-rules.yml``, Grafana) are written while this hub has at least one
observe agent and Grafana has the ``hull-prometheus`` datasource the rules query. The rules read the legacy labels
the agents stamp (``hull_target``, ``hull_alert``). The 1.x dead-man rule counted scrape files; pushed series have no
such count, so it is left out (and deleted by uid): the agent-silent rule (the hub's receipt series joined on
``hull_observe_agent_expected``) and the ``observe.agents`` doctor check report a silent agent instead.
Without an agent or the datasource, a file that was written before becomes ``deleteRules`` for every observe uid
(Grafana keeps a provisioned rule whose file changed or went, so the file is never just removed); a host that never
had rules gets no file. Grafana reads the file at start only, so it restarts when the bytes changed, never otherwise.

The same section provisions Grafana's notifications from the notification settings (``sync_notify``): the first
enabled ntfy and SMTP channels become the ``StackHull ntfy`` and ``StackHull email`` contact points and the whole
policy tree (``alerting/notify-policy.yml``, secret mode: it holds the ntfy topic and token), routed on each rule's
``severity``. SMTP goes into ``grafana.ini`` (``GF_PATHS_CONFIG``), whose password is a ``$__file{}`` reference
to ``secrets/smtp-password`` (secret mode): the password is in no config, environment or log.

Pushing to the hub (``app:alloy``, last): a spoke with ``federation.hub_url`` and the secret ``observe-push-token``,
or a hub with that secret (the hub is a site agent of itself and pushes over the bridge, never out and back in),
gets the site section of ``observe.agent_config`` appended to the bundled Alloy's ``config.alloy``. The push token and
the daemon's scrape bearer reach Alloy only as ``observe-push.cred`` and ``metrics-scrape.cred`` (0640, written
before the config that names them) read by ``local.file``; the config, the environment and every log line hold no
value. Without a hub, a token or a site id, both files go and the config is what it was before pushing existed.
Alloy re-reads a ``local.file`` on its own, so a rotated token alone never restarts it; a changed config does. Once
a hub's Alloy pushes its own daemon's metrics, the hub's Prometheus stops scraping the daemon directly
(``hub_pushes_itself``, read by ``links.daemon_scrape``), so the series exist once, with ``agent`` and ``site``.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from contextlib import ExitStack
from typing import Any

import stackhull.links.observe as obs
from stackhull.core import locks, naming
from stackhull.core.scheduler import Interval
from stackhull.core.runtime import bridge_endpoint
from stackhull.core.secrets import SecretNotFound
from stackhull.core.settings import ObserveAgent
from stackhull.observe import agent_config, loki_login, prometheus_login, retention
from stackhull.lifecycle import records, stackfiles

log = logging.getLogger(__name__)

APP = "prometheus"
GRAFANA_APP = "grafana"
LOKI_APP = retention.LOKI_APP
ALLOY_APP = "alloy"
PUSH_SECRET = "observe-push-token"  # the token this site pushes to its hub with (never in settings)
DAEMON_SECRET = "metrics_scrape_token"  # links.daemon_scrape.NAME: the bearer of this daemon's /api/metrics
LOCK_WAIT_S = 5.0  # how long a section waits for its app lock; busy or out of order skips and requests a retry
HOOK_BUDGET_S = 60.0  # the Prometheus section's hook clock: a restart and room for its grace period
RESTART_MIN_S = 15.0  # less hook time than this left: no restart now (it would get a ~1 s grace); a retry does it
STATE_FILE = ".observe-sync.json"  # in stacks/prometheus/, outside files/: never mounted, never rendered
NOTIFY_STATE_FILE = ".notify-sync.json"  # in stacks/grafana/, outside files/: what the notification sync last did
RETRY_S = 60.0  # a skipped section or a deferred restart asks for one more links sync about this much later
RETRY_SCHEDULE = "observe.sync_retry"
RETRY_TICK_S = 30
DAEMON_JOB = 'prometheus.scrape "daemon"'  # the site section's scrape of its own daemon (observe.agent_config)
# what a 1.x install left in Prometheus's files root: a target's or a federated site's scrape file and credential
_APP_ID = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?")  # an app id that can name a scrape file
_LEGACY_FILE = re.compile(r"(?:observe_|federation-)[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?\.(?:yml|cred)")
_clock = time.monotonic  # a seam for the tests
_retry_lock = threading.Lock()
# The monotonic time a retry is due. Process memory only: the daemon's scheduler acts on it. A links sync run
# inline by a short-lived process (a CLI fallback) loses its request when the process exits; queueing a links sync
# from inside a links sync instead would run it at once and loop while a long lock holder keeps a section busy. What
# a lost request leaves is still on disk (the state file) and the next links sync (startup, nightly, any settings
# or app change) finishes it.
_retry_at: list[float | None] = [None]


# ------------------------------------------------------------------ a delayed retry of the links sync


def request_retry() -> None:
    """Ask for one more links sync about ``RETRY_S`` from now (an earlier pending request is kept)."""
    with _retry_lock:
        if _retry_at[0] is None:
            _retry_at[0] = _clock() + RETRY_S


def retry_pending() -> bool:
    """Say whether a retry is requested and not yet queued (the tests, the docs' troubleshooting)."""
    with _retry_lock:
        return _retry_at[0] is not None


def _reset_retry() -> None:
    """Forget a requested retry (the tests)."""
    with _retry_lock:
        _retry_at[0] = None


def _sync_queued(rt: Any) -> bool:
    """Say whether a ``links.sync`` is queued: every links sync runs this module, so that one covers the retry."""
    return rt.db.connection().execute(
        "SELECT 1 FROM jobs WHERE kind = 'links.sync' AND status = 'queued' LIMIT 1"
    ).fetchone() is not None  # fmt: skip


def _retry(rt: Any) -> int | None:
    """Scheduler callable: queue the requested links sync once it is due; never raises (a failure re-arms it)."""
    with _retry_lock:
        due = _retry_at[0]
        if due is None or _clock() < due:
            return None
        _retry_at[0] = None
    try:
        if _sync_queued(rt):
            return None
        from stackhull.links import reconcile  # reconcile imports this module lazily too

        return reconcile.request_sync(rt, actor="system")
    except Exception as exc:  # nothing here may kill the scheduler; try again a little later
        log.warning("observe sync retry not queued: %s", type(exc).__name__)
        request_retry()
        return None


def register_schedule(scheduler: Any) -> None:
    """Check every ``RETRY_TICK_S`` seconds, inline: a job is queued only when a section asked for a retry."""
    scheduler.register(RETRY_SCHEDULE, Interval(RETRY_TICK_S, jitter=5), _retry)

# ------------------------------------------------------------------ the Prometheus section


def _state_path(rt: Any, app: str = APP) -> Any:
    return rt.paths.stacks / app / STATE_FILE


def _restart_pending(rt: Any, app: str = APP) -> bool:
    """Say whether an earlier sync changed ``prometheus.yml`` and could not restart Prometheus yet.

    A missing file is ``False``; an unreadable one (or a 1.x file with its other keys) is read for ``restart`` only.
    """
    path = _state_path(rt, app)
    try:
        if path.is_symlink():
            raise ValueError("a symlink")
        return json.loads(path.read_text(encoding="utf-8")).get("restart") is True
    except FileNotFoundError:
        return False
    except (OSError, ValueError, AttributeError) as exc:
        log.warning("observe sync state not read (%s): %s restarts once", type(exc).__name__, app)
        return True


def _save_restart(rt: Any, restart: bool, app: str = APP) -> None:
    """Record a pending restart (0600, atomic), or remove the state file when there is none."""
    from stackhull.core.atomic import atomic_write

    path = _state_path(rt, app)
    if not restart:
        if path.is_file() and not path.is_symlink():
            path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, (json.dumps({"restart": True}, sort_keys=True) + "\n").encode(), 0o600)


def _legacy_files(rt: Any) -> list[str]:
    """Return the stack-relative names of the stale scrape and credential files in Prometheus's files root.

    Those are the 1.x target and federation files, and the scrape files of a bundled app a release retired
    (``drift.RETIRED_BUNDLED_APPS``) once it is no longer installed: its link can no longer run the unlink hook.
    """
    scrape = rt.paths.stacks / APP / "files" / "scrape"
    if not scrape.is_dir():
        return []
    names = sorted(f"scrape/{p.name}" for p in scrape.iterdir()
                   if _LEGACY_FILE.fullmatch(p.name) and p.is_file() and not p.is_symlink())  # fmt: skip
    return sorted({*names, *_retired_files(rt)})


def _retired_files(rt: Any) -> list[str]:
    """Return the scrape and credential files of the retired bundled apps that are not installed (no symlink)."""
    from stackhull.lifecycle.drift import RETIRED_BUNDLED_APPS  # drift imports the lifecycle

    root = rt.paths.stacks / APP / "files"
    found = [rel for app_id in RETIRED_BUNDLED_APPS for rel in scrape_files(app_id)
             if (root / rel).is_file() and not (root / rel).is_symlink()]  # fmt: skip
    if not found:  # the installed list is read only when there is something to judge
        return []
    installed = set(records.installed_apps(rt.db))
    return [rel for rel in found if rel.split("/", 1)[1].rsplit(".", 1)[0] not in installed]


def scrape_files(provider: str) -> tuple[str, str]:
    """Return the stack-relative scrape file and credential file Prometheus's link hook writes for ``provider``."""
    if _APP_ID.fullmatch(provider) is None:
        raise ValueError("not an app id")
    return obs.scrape_file(provider), obs.cred_file(provider)


def _unlink_names(rt: Any, names: list[str]) -> None:
    """Delete ``names`` from Prometheus's files root (never a symlink) and drop them from ``.hook-files``."""
    from stackhull.core.atomic import atomic_write

    root = rt.paths.stacks / APP / "files"
    for name in names:
        path = root / name
        if path.is_file() and not path.is_symlink():
            path.unlink()
    side = rt.paths.stacks / APP / ".hook-files"
    try:
        have = set(side.read_text(encoding="utf-8").splitlines())
    except FileNotFoundError:
        have = set()
    left = have - set(names)
    if left != have:
        atomic_write(side, ("\n".join(sorted(left)) + "\n" if left else "").encode(), 0o600)


def _remove_files(rt: Any) -> bool:
    """Remove the stale files and the state file without a context (Prometheus is gone); never a symlink.

    The names are also dropped from the stack's ``.hook-files`` list, the bookkeeping ``ctx.files.remove``
    would have updated, so a later render does not remember files that no longer exist.
    """
    _save_restart(rt, False)
    names = _legacy_files(rt)
    if not names:
        return False
    _unlink_names(rt, names)
    return True


def drop_retired_scrape(rt: Any, provider: str) -> bool:
    """Remove the scrape and credential files of a ``metrics`` provider that left the catalog; True if one went.

    Its link's unlink hook cannot run (it needs the provider's definition), but all that hook removes is these two
    files. The caller holds ``app:prometheus``. Prometheus has no reload endpoint: a removal marks its restart pending
    and asks for a links sync, whose Prometheus section restarts it once.
    """
    root = rt.paths.stacks / APP / "files"
    names = [rel for rel in scrape_files(provider) if (root / rel).is_file() and not (root / rel).is_symlink()]
    if not names:
        return False
    if APP in records.installed_apps(rt.db):
        _save_restart(rt, True)  # before the delete: a removal cut off after it still restarts
        request_retry()
    _unlink_names(rt, names)
    return True


def sync_prometheus(rt: Any, ctx: Any) -> bool:
    """Write ``prometheus.yml``'s retention and remove the 1.x scrape files; return whether a file changed.

    Prometheus has no reload endpoint, so a changed file restarts it, once, when time is left (else a retry does).
    """
    restart = _restart_pending(rt)
    changed = False
    # the template's prometheus.yml reads web.cred: a Prometheus rendered before its login keeps its file until the
    # login redeploy renders both (``prometheus_login.ensure_on_upgrade``)
    login = prometheus_login.rendered_with_login(rt.paths) is True
    kept_text = _retention_text(rt, retention.PROMETHEUS_APP) if login else None
    on_disk = ctx.files.read("stack", retention.PROMETHEUS_FILE)
    if kept_text is not None and on_disk is not None:
        if on_disk != kept_text.encode():
            _save_restart(rt, True)  # before the write: a sync cut off after it still restarts
        # unchanged bytes write nothing, but still drop an entry an earlier build left in .hook-files
        written, dropped = ctx.files._write_rendered(retention.PROMETHEUS_FILE, kept_text)
        if written or dropped:  # a dropped entry left its bytes out of the baseline: record them, so no drift
            stackfiles.refresh(rt, APP, retention.PROMETHEUS_FILE)
        if written:
            restart = changed = True
    for name in _legacy_files(rt):  # a 1.x or retired app's scrape file: nothing reads it in 2.0
        if ctx.files.remove("stack", name):
            if not restart:
                _save_restart(rt, True)
            restart = changed = True
    if not restart:
        _save_restart(rt, False)
        return changed
    if ctx.remaining() < RESTART_MIN_S:  # a restart now would get a ~1 s grace: leave it to a retry
        log.info("Prometheus restart left for a retry: too little time left in this sync")
        _save_restart(rt, True)
        request_retry()
        return changed
    obs.restart_if_running(ctx)  # a restart that fails stays pending for the next sync
    _save_restart(rt, False)
    return changed


# ------------------------------------------------------------------ the observe alert rules (Grafana)


def _datasource_linked(ctx: Any) -> bool:
    """Say whether Grafana provisions the ``hull-prometheus`` datasource the rules query (not its delete file)."""
    import yaml

    raw = ctx.files.read("stack", obs.datasource_file(APP))
    try:
        data = yaml.safe_load(raw) if raw is not None else None
    except yaml.YAMLError:
        return False
    return isinstance(data, dict) and bool(data.get("datasources"))

def rules_text(rt: Any, linked: bool) -> str | None:
    """Return the rule file this hub's agents want, or ``None`` when no rule is wanted (no agent or datasource)."""
    if not linked or APP not in records.installed_apps(rt.db):
        return None
    agents: list[Any] = list(getattr(rt.settings.observe, "agents", ()))
    if not agents:
        return None
    intervals = [s.interval_s if s.interval_s is not None else agent_config.DEFAULT_INTERVAL_S
                 for a in agents for s in a.scrape if s.enabled and s.alerts]  # fmt: skip
    down_for = obs.target_down_for(intervals or [agent_config.DEFAULT_INTERVAL_S])
    return obs.observe_rules(down_for, 0, agent_silent_s=rt.settings.observe.agent_silent_s,
                             hub=rt.settings.site.id or None)


def notify_targets(rt: Any, skipped: dict[str, str] | None = None, missing: set[str] | None = None) -> tuple[Any, Any]:
    """Return ``(Ntfy | None, Smtp | None)``: the first enabled ntfy and SMTP channels that Grafana can use.

    A channel whose secrets are missing or whose values Grafana's files cannot hold is skipped: logged by kind and
    error class only, and its id mapped to a reason in ``skipped`` (fixed texts, never a value). The kind of a
    channel whose secret could not be read goes into ``missing``.
    """
    from stackhull.notify import channels

    found: dict[str, Any] = {}
    for ch in channels.all_channels(rt.db):
        if not ch.enabled or ch.kind not in ("ntfy", "smtp") or ch.kind in found:
            continue
        try:
            sec = channels.secret_values(rt.secrets, ch)
            cfg = ch.config
            if ch.kind == "ntfy":
                found["ntfy"] = obs.Ntfy(cfg.get("server") or "", sec["topic"], sec.get("token"))
                found["ntfy"].channel_id = ch.id
            else:
                if cfg.get("username") and not sec.get("password"):
                    raise KeyError("password")  # an optional secret this channel needs: it is missing
                found["smtp"] = obs.Smtp(cfg.get("host"), cfg.get("port"), cfg.get("security", "starttls"),
                                         cfg.get("username"), cfg.get("from"), cfg.get("to"), sec.get("password"))
        except (ValueError, KeyError, TypeError, SecretNotFound) as exc:  # ChannelError is a ValueError
            log.warning("grafana notifications skip %s channel %s: %s", ch.kind, ch.id, type(exc).__name__)
            if skipped is not None:
                skipped[ch.id] = _skip_reason(exc)
            if missing is not None and isinstance(exc, (KeyError, SecretNotFound, channels.ChannelError)):
                missing.add(ch.kind)
    return found.get("ntfy"), found.get("smtp")


def _notify_state_path(rt: Any) -> Any:
    return rt.paths.stacks / GRAFANA_APP / NOTIFY_STATE_FILE


def _notify_state(rt: Any) -> dict[str, Any]:
    """Return what the notification sync recorded last (an empty dict when nothing or unreadable)."""
    try:
        data = json.loads(_notify_state_path(rt).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log.warning("grafana notification state not read (%s)", type(exc).__name__)
        return {}
    return data if isinstance(data, dict) else {}


def _save_notify_state(rt: Any, state: dict[str, Any]) -> None:
    """Write the state (0600, atomic), or remove the file when the state is empty."""
    from stackhull.core.atomic import atomic_write

    path = _notify_state_path(rt)
    if not state:
        if path.is_file() and not path.is_symlink():
            path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, (json.dumps(state, sort_keys=True) + "\n").encode(), 0o600)


def _grafana_started(ctx: Any) -> str | None:
    """Return the ``StartedAt`` of Grafana's running container, or ``None`` when none runs."""
    for name in ctx.docker.containers():
        state = (ctx.docker.inspect(name) or {}).get("State") or {}
        if state.get("Running"):
            return str(state.get("StartedAt") or "")
    return None


def _sync_reset(rt: Any, ctx: Any, state: dict[str, Any]) -> bool:
    """With no channel left: reset the tree once, then drop the file after Grafana has applied it.

    A reset left in place would wipe an operator's own tree on every start. The marker is durable: the ``StartedAt``
    Grafana had when the reset was written (``None`` when it was stopped). A running Grafana with another
    ``StartedAt`` has started since, read the file, reset the tree and deleted our contact points, so the file goes
    (no restart: Grafana does nothing when a provisioning file disappears).
    """
    text = obs.notify_policy(None, None)
    current = ctx.files.read("stack", obs.NOTIFY_FILE)
    if current is None:
        state.pop("reset", None)
        return False
    reset = state.get("reset")
    started = _grafana_started(ctx)
    if current == text.encode() and isinstance(reset, dict) and started is not None and started != reset.get("started"):
        ctx.files.remove("stack", obs.NOTIFY_FILE)
        state.pop("reset", None)
        return False
    wrote = ctx.files.write("stack", obs.NOTIFY_FILE, text, secret=True)
    if wrote or not isinstance(reset, dict):
        state["reset"] = {"started": started}
    return wrote


POLICY_ACTION = "notify.grafana_policy"  # the activity row of the first provisioned tree (it replaced Grafana's)


def _ntfy_target(rt: Any, ctx: Any, ntfy: Any) -> Any:
    """Prefer the linked in-network ntfy sink over ``ntfy-local``, the bundled ntfy reached through its domain.

    The sink is what 1.10 alerted through (topic ``hull-grafana``, no hairpin through the edge). It stands in for an
    enabled ``ntfy-local`` row, or for no ntfy channel when there is no such row; a disabled ``ntfy-local`` mutes it,
    and an operator's own ntfy channel wins over it.
    """
    from stackhull.notify import channels, managed

    if ntfy is not None and ntfy.channel_id != managed.CHANNEL:
        return ntfy
    local = channels.get(rt.db, managed.CHANNEL)
    if local is not None and not local.enabled:
        return ntfy
    sink = obs.Ntfy.from_sink(ctx.files.read("stack", obs.contact_point_file("ntfy")))
    return sink if sink is not None else ntfy


def _first_smtp_id(rt: Any) -> str:
    from stackhull.notify import channels

    return next((c.id for c in channels.all_channels(rt.db) if c.enabled and c.kind == "smtp"), "smtp")


def _skip_reason(exc: Exception) -> str:
    """Say why a channel is skipped: the builders' and the channel table's fixed texts; anything else by class."""
    from stackhull.notify.channels import ChannelError

    if isinstance(exc, ChannelError):
        return "a secret is missing"
    if type(exc) is ValueError:  # obs.Ntfy and obs.Smtp raise only fixed texts that name no value
        return str(exc)[:200]
    return "a secret is missing" if isinstance(exc, (KeyError, SecretNotFound)) else type(exc).__name__


SKIP_ACTION = "notify.grafana_skip"  # the activity row that says a channel does not reach Grafana, and why


def _note_skips(rt: Any, state: dict[str, Any], skipped: dict[str, str]) -> None:
    """Record an activity row when a channel starts being skipped (or for another reason); forget the ones that are not."""
    from stackhull.core import activity

    noted = state.get("skipped") if isinstance(state.get("skipped"), dict) else {}
    for channel_id, reason in sorted(skipped.items()):
        if noted.get(channel_id) != reason:
            activity.record(rt.db, actor="system", action=SKIP_ACTION, target=channel_id,
                            detail={"reason": reason, "app": GRAFANA_APP})  # fmt: skip
    if skipped:
        state["skipped"] = dict(sorted(skipped.items()))
    else:
        state.pop("skipped", None)


def sync_notify(rt: Any, ctx: Any) -> bool:
    """Write Grafana's SMTP password file, ``grafana.ini`` and the policy file, in that order; say what changed.

    The password file comes first and goes last, so the ini never names a file that is missing. With no channel
    the policy file is written only when one was before: it resets the tree and deletes our contact points once,
    and goes when Grafana has applied it (``_sync_reset``).
    """
    skipped: dict[str, str] = {}
    missing: set[str] = set()
    try:
        ntfy, smtp = notify_targets(rt, skipped, missing)
    except Exception as exc:  # a broken channel table must not stop the rule sync
        log.warning("grafana notifications not synced: %s", type(exc).__name__)
        return False
    state = _notify_state(rt)
    before = dict(state)
    used = set(state.get("used") or ())
    lost = {k for k in missing & used if (ntfy if k == "ntfy" else smtp) is None}
    if lost:  # a secret the last policy used could not be read (a passing store error): keep every file as it is
        log.warning("grafana notifications kept as they are: a secret of the %s channel could not be read",
                    " and ".join(sorted(lost)))  # fmt: skip
        return False
    changed = False
    # the install ships the ini (and GF_PATHS_CONFIG with it): a render from before it gets neither ini nor password,
    # so it has no SMTP and no email contact point until the next redeploy renders the ini
    ini = ctx.files.read("stack", obs.GRAFANA_INI) is not None
    if smtp is not None and not ini:
        skipped.setdefault(_first_smtp_id(rt), "Grafana was rendered before its SMTP settings: redeploy Grafana")
        smtp = None
    _note_skips(rt, state, skipped)
    ntfy = _ntfy_target(rt, ctx, ntfy)
    password = smtp.password if smtp is not None else None
    if password is not None:
        changed = ctx.files.write("stack", obs.SMTP_PASSWORD_FILE, password, secret=True) or changed
    if ini:
        changed = ctx.files.write("stack", obs.GRAFANA_INI, obs.grafana_ini(smtp)) or changed
    if password is None:
        changed = ctx.files.remove("stack", obs.SMTP_PASSWORD_FILE) or changed
    if ntfy is not None or smtp is not None:
        first = ctx.files.read("stack", obs.NOTIFY_FILE) is None
        if ctx.files.write("stack", obs.NOTIFY_FILE, obs.notify_policy(ntfy, smtp), secret=True):
            changed = True
            if first:  # Grafana's own tree (an operator's routes, too) is replaced and read-only from now on
                from stackhull.core import activity

                activity.record(rt.db, actor="system", action=POLICY_ACTION, target=GRAFANA_APP,
                                detail={"receivers": [k for k, v in (("ntfy", ntfy), ("email", smtp)) if v]})  # fmt: skip
        state.pop("reset", None)
        # the channel kinds the policy uses (the sink is no channel: its file, not a secret, decides)
        state["used"] = [k for k, v in (("ntfy", ntfy and ntfy.channel_id), ("smtp", smtp)) if v]
    else:
        state.pop("used", None)
        changed = _sync_reset(rt, ctx, state) or changed
    if state != before:
        _save_notify_state(rt, state)
    return changed


NOTIFY_KINDS = ("ntfy", "smtp")  # the channel kinds Grafana's notification files are built from


def request_notify_sync(rt: Any, *kinds: str | None, actor: str = "operator") -> None:
    """Queue a links sync after an ntfy or SMTP channel changed, so Grafana's notification files follow; never raises.

    Nothing is queued without Grafana, or when none of ``kinds`` (the channel's old and new kind) is one Grafana uses.
    The sync then finds the channel as it is, and queues nothing more once it is current.
    """
    if not any(k in NOTIFY_KINDS for k in kinds):
        return
    try:
        if GRAFANA_APP not in records.installed_apps(rt.db):
            return
        from stackhull.links import reconcile  # links imports lifecycle

        reconcile.request_sync(rt, actor=actor)
    except Exception as exc:  # the channel write already succeeded; the nightly sync catches up
        log.warning("grafana notification sync not queued: %s", type(exc).__name__)


def sync_grafana(rt: Any, ctx: Any) -> bool:
    """Write the notification settings and the observe rules; restart Grafana only when some file's bytes changed."""
    changed = sync_notify(rt, ctx)
    changed = _sync_rules(rt, ctx) or changed
    if changed:  # Grafana reads all three at start only: one restart for whatever changed
        obs.restart_if_running(ctx)
    return changed


def _sync_rules(rt: Any, ctx: Any) -> bool:
    """Write the observe rules (or delete them by uid); say whether the file's bytes changed."""
    try:
        text = rules_text(rt, _datasource_linked(ctx))
    except ValueError as exc:  # a stored interval the builder refuses: keep the old file
        log.warning("observe alert rules not written: %s", type(exc).__name__)
        return False
    if text is None:
        if ctx.files.read("stack", obs.RULES_FILE) is None:
            return False  # never written: nothing for Grafana to delete
        text = obs.observe_rules_delete()
    if not obs.observe_rules_ok(text):
        log.warning("observe alert rules not written: the file did not read back")
        return False
    return ctx.files.write("stack", obs.RULES_FILE, text)


def _retention_text(rt: Any, app_id: str) -> str | None:
    """Return the retention config ``app_id`` should run with, or ``None`` (logged) when it cannot be built."""
    metrics, logs = rt.settings.observe.retention(rt.settings.federation.role)
    try:
        if app_id == retention.PROMETHEUS_APP:
            return retention.prometheus_config(metrics)
        return retention.loki_config(logs)
    except (retention.RetentionTemplateError, ValueError, OSError) as exc:
        log.warning("%s retention not written: %s", app_id, type(exc).__name__)
        return None


def sync_loki(rt: Any, ctx: Any) -> bool:
    """Write ``loki.yml`` with this host's log retention; restart Loki only when the file's bytes changed.

    Nothing is written while the rendered compose file has no login gateway (a host upgraded from 1.x before its
    login redeploy ran, or one whose redeploy was skipped): the template's loopback listener needs the gateway.
    """
    if ctx.files.read("stack", retention.LOKI_FILE) is None:  # the install renders it; never created here
        return False
    if loki_login.rendered_with_login(rt.paths) is not True:
        # a Loki rendered before its gateway listens on :3100 itself; the template's loopback file would leave it
        # unreachable until the login redeploy (``loki_login.ensure_on_upgrade``) renders the gateway beside it
        log.info("loki retention left for after the login redeploy: its compose file has no gateway yet")
        return False
    text = _retention_text(rt, LOKI_APP)
    if text is None:
        return False
    pending = _restart_pending(rt, LOKI_APP)
    if ctx.files.read("stack", retention.LOKI_FILE) != text.encode():
        _save_restart(rt, True, LOKI_APP)  # before the write: a sync cut off after it still restarts
    changed, dropped = ctx.files._write_rendered(retention.LOKI_FILE, text)  # see the module notes
    if changed or dropped:
        stackfiles.refresh(rt, LOKI_APP, retention.LOKI_FILE)
    if changed or pending:
        obs.restart_if_running(ctx)  # a restart that fails stays pending for the next sync
        _save_restart(rt, False, LOKI_APP)
    return changed


def _site_agent(settings: Any) -> Any:
    """Return this site's own agent: the hub's ``observe.agents`` entry for it (its probes), else a bare one."""
    site = settings.site.id
    if not site:
        return None
    for agent in settings.observe.agents:
        if agent.kind == "site" and agent.id == site:
            return agent
    return ObserveAgent(id=site, name=site, kind="site", site=site)


def push_plan(rt: Any) -> tuple[str, str, str] | None:
    """Return ``(hub section, push token, daemon bearer)`` when this site pushes to a hub, else ``None``.

    A spoke pushes to ``federation.hub_url``; a hub to itself over the bridge (its logs are already in its own Loki,
    so only the metrics). Both need the stored push token, a site id and the bridge (the daemon it scrapes).
    """
    fed = rt.settings.federation
    if fed.role not in ("hub", "spoke") or (fed.role == "spoke" and not fed.hub_url):
        return None
    endpoint = bridge_endpoint(rt)
    agent = _site_agent(rt.settings)
    if endpoint is None or agent is None:
        return None
    try:
        token = rt.secrets.get(PUSH_SECRET).reveal()
    except SecretNotFound:
        return None
    try:
        bearer = rt.secrets.get(DAEMON_SECRET).reveal()
    except SecretNotFound:
        bearer = rt.secrets.generate(DAEMON_SECRET, kind="token").reveal()
    obs.credential(token)  # a value a header can hold; the message never carries it
    obs.credential(bearer)
    daemon = f"{endpoint[0]}:{endpoint[1]}"
    hub = fed.role == "hub"
    base = agent_config.ingest_base(rt.settings, agent, bridge=daemon) if hub else fed.hub_url
    text = agent_config.section(agent, base, secrets="file", daemon=daemon, logs=fed.push_logs and not hub,
                                bridge=hub)  # fmt: skip
    return text, token, bearer


def sync_alloy(rt: Any, ctx: Any) -> bool:
    """Append (or take out) the hub section of ``config.alloy`` and write (or remove) its credential files.

    A ``config.alloy`` this module cannot read back (hand-edited) is left alone; the next link sync rewrites it.
    """
    on_disk = ctx.files.read("stack", obs.ALLOY_FILE)
    current = obs.alloy_parse(on_disk)
    login = obs.alloy_login(on_disk)  # the link hook's Loki login stays as it wrote it
    try:
        plan = push_plan(rt)
    except (OSError, ValueError, KeyError) as exc:  # the message never carries a value
        log.warning("hub push not configured: %s", type(exc).__name__)
        plan = None
    changed = False
    if plan is not None and current is not None:
        text, token, bearer = plan
        changed = ctx.files.write("stack", agent_config.PUSH_CRED, token, secret=True)  # before the config
        changed = ctx.files.write("stack", agent_config.DAEMON_CRED, bearer, secret=True) or changed
        config = obs.alloy_config(current[0], text, login=login)
    else:
        if plan is not None:
            log.warning("hub push not configured: config.alloy is not a file the link sync wrote")
        config = obs.alloy_config(current[0], login=login) if current is not None else None
    if config is not None and ctx.files.write("stack", obs.ALLOY_FILE, config):
        obs.restart_if_running(ctx)  # Alloy has no reload endpoint StackHull enables
        changed = True
    if plan is None:  # after the config that named them is gone
        for name in (agent_config.PUSH_CRED, agent_config.DAEMON_CRED):
            changed = ctx.files.remove("stack", name) or changed
    return changed

def _alloy_running(rt: Any) -> bool:
    """Whether the bundled Alloy's container runs; a Docker error reads as "not running" (keep the direct scrape)."""
    try:
        info = rt.docker.inspect_container(naming.container(ALLOY_APP, "main"))
    except Exception:
        return False
    return bool(((info or {}).get("State") or {}).get("Running"))


def hub_pushes_itself(rt: Any) -> bool:
    """Say whether this hub's bundled Alloy pushes its own daemon's metrics through the ingest.

    Read from the ``config.alloy`` on disk (the one Alloy runs), not from settings: only a config this module wrote,
    with the push section and its daemon scrape in it, counts, and only while Alloy's container runs (a stopped or
    crash-looping Alloy pushes nothing). ``links.daemon_scrape`` then drops the hub Prometheus's direct scrape of the
    daemon, so the daemon's series exist once; when Alloy stops, the next links sync brings the direct scrape back.
    """
    if rt.settings.federation.role != "hub" or ALLOY_APP not in records.installed_apps(rt.db):
        return False
    if not _alloy_running(rt):
        return False
    path = rt.paths.stacks / ALLOY_APP / "files" / obs.ALLOY_FILE
    try:
        if path.is_symlink():
            return False
        parsed = obs.alloy_parse(path.read_bytes())
    except OSError:
        return False
    return parsed is not None and parsed[1] is not None and DAEMON_JOB in parsed[1]


def run(jctx: Any) -> bool:
    """Run the observe sync section by section, each under its own app lock; return whether a file changed.

    Sections run one after the other and never nest: ``app:prometheus`` -> ``app:grafana`` -> ``app:loki`` ->
    ``app:alloy``.
    """
    changed = _section(jctx, APP, _run_prometheus)
    changed = _section(jctx, GRAFANA_APP, _run_grafana) or changed
    changed = _section(jctx, LOKI_APP, _run_loki) or changed
    changed = _section(jctx, ALLOY_APP, _run_alloy) or changed
    return changed


def _section(jctx: Any, app_id: str, fn: Any) -> bool:
    """Run ``fn(jctx)`` under ``app:<app_id>`` (kept when held, else taken, bounded).

    A busy or out of order lock skips the section and requests a retry: one more links sync about ``RETRY_S`` later.
    """
    rt = jctx.runtime
    lock = f"app:{app_id}"
    if lock in locks.held():
        return fn(jctx)
    stack = ExitStack()
    try:
        stack.enter_context(locks.acquire(lock, timeout=LOCK_WAIT_S, owner="links.observe_sync", paths=rt.paths))
    except (locks.LockBusy, locks.LockOrderError) as exc:
        log.info("observe sync section skipped now (%s); a links sync is requested for later", exc)
        if callable(line := getattr(jctx, "log", None)):
            line(f"observe sync skipped: {lock} is busy or out of order; a links sync follows in about a minute")
        request_retry()
        return False
    with stack:
        return fn(jctx)

def _run_prometheus(jctx: Any) -> bool:
    """Sync retention when Prometheus is installed; remove the 1.x files (and build no context) when it is not."""
    from stackhull.lifecycle.hookctx import build_context  # hookctx imports the link tree

    rt = jctx.runtime
    if APP not in records.installed_apps(rt.db):
        return _remove_files(rt)
    ctx = build_context(jctx, APP, mode="reconcile")
    ctx.arm(HOOK_BUDGET_S)  # the clock docker.restart reads
    try:
        return sync_prometheus(rt, ctx)
    finally:
        ctx.revoke()


def _run_grafana(jctx: Any) -> bool:
    """Sync the notification settings and the alert rules when Grafana is installed (its stack and files go with it)."""
    from stackhull.lifecycle.hookctx import build_context  # hookctx imports the link tree

    rt = jctx.runtime
    if GRAFANA_APP not in records.installed_apps(rt.db):
        return False
    ctx = build_context(jctx, GRAFANA_APP, mode="reconcile")
    ctx.arm(60.0)
    try:
        return sync_grafana(rt, ctx)
    finally:
        ctx.revoke()


def _run_installed(jctx: Any, app_id: str, fn: Any) -> bool:
    """Run ``fn(rt, ctx)`` through ``app_id``'s hook context when it is installed; nothing otherwise."""
    from stackhull.lifecycle.hookctx import build_context  # hookctx imports the link tree

    rt = jctx.runtime
    if app_id not in records.installed_apps(rt.db):
        return False
    ctx = build_context(jctx, app_id, mode="reconcile")
    ctx.arm(60.0)
    try:
        return fn(rt, ctx)
    finally:
        ctx.revoke()


def _run_loki(jctx: Any) -> bool:
    """Write Loki's retention when Loki is installed (its stack, and the file, go with the app)."""
    return _run_installed(jctx, LOKI_APP, sync_loki)


def _run_alloy(jctx: Any) -> bool:
    """Sync the hub push of the bundled Alloy when it is installed (its stack, and the files, go with the app)."""
    return _run_installed(jctx, ALLOY_APP, sync_alloy)
