"""The Observe stack scrapes the hosts in the ``observe`` settings: ``scrape/observe_<id>.yml`` plus its credential.

Notes
-----
Observe targets are a settings group, not apps, so no ``link_metrics`` hook can write their scrape files. This
module writes them the way ``federation_sync`` writes a hub's fleet: through a hook context of the app that reads
them, so every file is listed in ``.hook-files`` (a re-render keeps it, drift never reports it). Each target's
credential lives in ``secrets/observe-target-<id>``; for a node target with ``basic`` or ``bearer`` auth its only
copy outside ``secrets/`` is ``scrape/observe_<id>.cred`` (0640), written before the scrape file that names it. A
pve target's scrape file holds no credential at all: the pve-exporter's ``pve.yml`` module does.

The sync runs as sections, each under its own app lock, one after the other and never nested, so the
``core/locks.py`` order is never at stake (a section that finds its lock held by the caller runs under it):

* ``app:prometheus``: the scrape and credential files.
* ``app:pve-exporter``: the exporter's ``pve.yml`` (one module per usable pve target, each holding its API token), and
  only while the pve-exporter app is installed (a pve target has no scrape file without it).
* ``app:grafana``: the observe alert rules, ``alerting/observe-rules.yml`` (only while Grafana is installed). It goes
  last and reads what the Prometheus section left on disk, so the dead-man rule counts real scrape files.

Each section waits at most ``LOCK_WAIT_S`` for its lock. A busy (or out of order) lock skips that section and asks
for one more links sync about ``RETRY_S`` later (``request_retry``; the ``observe.sync_retry`` schedule queues it
unless a links sync is already queued), so a skipped section is repaired within minutes, not at the nightly sync.

``pve.yml`` is read by the exporter once, at its start, and the exporter refuses to start with no module in it. The
file is therefore never empty: the app ships a placeholder module (``files/pve.yml.j2``) that the first install
renders, and the sync writes that same template again while no pve target is usable. It rewrites the whole file
(``secret=True``: 0640, hook-owned so a render and the drift check leave it alone) and restarts the exporter only when
its bytes changed. The scrape files go first, so for a moment after a new target a scrape can meet an exporter that
does not know the module yet: it answers 400 and the next scrape is right.

A disabled, removed or secretless target has both files removed, so a stale credential is never left. A bad scrape
file makes Prometheus refuse its WHOLE config (every scrape stops), so changes are guarded by ``promtool check
config`` (shipped as ``/bin/promtool`` in the ``prom/prometheus`` image), run in the Prometheus container ONCE for
all changed targets together. Only when it refuses does the sync look closer: with every change undone it runs
again, and when the config then passes, the changed targets are tried one at a time (one target alone needs no
extra run) and each refused one gets its old bytes back. When the config fails without the changes too, something
else broke it: the changes are kept (the Python-side check, ``observe_scrape_ok``, passed them), but Prometheus is
not restarted into that config: the restart stays pending until promtool accepts it. When promtool cannot run
(Prometheus is stopped, or the exec failed) the Python-side check is the only guard. A change left without a verdict
(promtool stopped answering, or no time for one more run; the closer look always checks at least one change) goes
back to the bytes the sync found and asks for a retry, at most ``DEFER_MAX`` syncs in a row.

A target whose files were written but not yet accepted is listed in ``stacks/prometheus/.observe-sync.json``
(``unverified``) BEFORE the first byte is written and taken off only once promtool accepted it (or could not run):
a sync cut off between the write and the check, or one that kept a target in a config broken elsewhere, leaves it
listed, so the next sync checks it again instead of reading equal bytes as "unchanged", and removes it if refused.
A changed scrape file also marks the restart pending there before the write, so the recheck still restarts.

Prometheus has no reload endpoint and re-reads a ``password_file``/``credentials_file`` at every scrape, so it
restarts only when a scrape file (``.yml``) changed: a rotated credential alone is picked up without one. A restart
needs time left on the hook clock; with less than ``RESTART_MIN_S`` left it is not attempted with a hurried grace
period: the restart is recorded as pending in the same state file and a links sync is requested, which restarts it.
A log line carries a target id and an exception's type name, never a value.

The alert rules are written only while at least one target is scraped and Grafana has the ``hull-prometheus``
datasource the rules query. A target counts when its scrape file on disk holds the bytes the settings want and it is
not ``unverified``; the dead-man rule expects as many ``up`` series as such targets with alerts on (counting low is
the safe side: the rule cannot fire for a target that was never written). Without a target or the datasource, a file
that was written before becomes ``deleteRules`` for every observe uid (Grafana keeps a provisioned rule whose file
changed or went, so the file is never just removed); a host that never had rules gets no file. Grafana reads the
file at start only, so it restarts when the bytes changed, never otherwise. No rule names a receiver: the default
notification policy routes them, which the operator points at the ntfy contact point (the app's checklist).

Retention: neither Prometheus nor Loki takes it from the environment and an app's ``command`` is not templated, so
the Prometheus section writes ``prometheus.yml`` and the ``app:loki`` section writes ``loki.yml`` themselves
(``observe.retention``: the install template with only the retention line changed, so at the defaults the bytes are
the template's and nothing is rewritten or restarted). A file the install did not render is never created here. A changed ``prometheus.yml`` joins the Prometheus section's
one restart (marked pending before the write, like a scrape file); Loki restarts only when its bytes changed.

Pushing to the hub (``app:alloy``, last): a spoke with ``federation.hub_url`` and the secret ``observe-push-token``,
or a hub with that secret (the hub is a site agent of itself and pushes over the bridge, never out and back in),
gets the site section of ``observe.agent_config`` appended to the bundled Alloy's ``config.alloy``. The push token and
the daemon's scrape bearer reach Alloy only as ``observe-push.cred`` and ``metrics-scrape.cred`` (0640, written
before the config that names them) read by ``local.file``; the config, the environment and every log line hold no
value. Without a hub, a token or a site id, both files go and the config is what it was before pushing existed.
Alloy re-reads a ``local.file`` on its own, so a rotated token alone never restarts it; a changed config does.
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
from stackhull.observe import agent_config, retention
from stackhull.observe.legacy import observe_secret_name
from stackhull.lifecycle import records

log = logging.getLogger(__name__)

APP = "prometheus"
GRAFANA_APP = "grafana"
LOKI_APP = retention.LOKI_APP
ALLOY_APP = "alloy"
PUSH_SECRET = "observe-push-token"  # the token this site pushes to its hub with (never in settings)
DAEMON_SECRET = "metrics_scrape_token"  # links.daemon_scrape.NAME: the bearer of this daemon's /api/metrics
PVE_APP = "pve-exporter"
PVE_FILE = "pve.yml"  # in the pve-exporter's files root, mounted at /etc/prometheus (its default ``--config.file`` directory)
PVE_TEMPLATE = "pve.yml.j2"  # the placeholder module the app ships: the exporter refuses to start with an empty file
LOCK_WAIT_S = 5.0  # how long a section waits for its app lock; busy or out of order skips and requests a retry
PROM_CONFIG = "/etc/prometheus/prometheus.yml"  # the file the container starts with (its app.yml ``command``)
PROMTOOL = ("promtool", "check", "config", PROM_CONFIG)
PROMTOOL_TIMEOUT_S = 30
HOOK_BUDGET_S = 90.0  # the Prometheus section's hook clock: one promtool run, a restart, and room for a closer look
RESTART_MIN_S = 15.0  # less hook time than this left: no restart now (it would get a ~1 s grace); a retry does it
STATE_FILE = ".observe-sync.json"  # in stacks/prometheus/, outside files/: never mounted, never rendered
RETRY_S = 60.0  # a skipped section or a deferred restart asks for one more links sync about this much later
RETRY_SCHEDULE = "observe.sync_retry"
RETRY_TICK_S = 30
DEFER_MAX = 5  # consecutive syncs that left changes unchecked (promtool slow or silent) before retries stop
_FILE = re.compile(r"observe_([a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?)\.(?:yml|cred)")
_clock = time.monotonic  # a seam for the tests
_retry_lock = threading.Lock()
# The monotonic time a retry is due. Process memory only: the daemon's scheduler acts on it. A links sync run
# inline by a short-lived process (a CLI fallback) loses its request when the process exits; queueing a links sync
# from inside a links sync instead would run it at once and loop while a long lock holder keeps a section busy. What
# a lost request leaves is still on disk (the state file) and the next links sync (startup, nightly, any settings
# or app change) finishes it.
_retry_at: list[float | None] = [None]

secret_name = observe_secret_name  # the SecretStore name of a target's credential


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


# ------------------------------------------------------------------ the Prometheus section's state file


def _state_path(rt: Any) -> Any:
    return rt.paths.stacks / APP / STATE_FILE


def _state(rt: Any) -> dict[str, Any]:
    """Return ``{"unverified": set of ids, "restart": bool, "deferrals": int}``; missing or unreadable is empty."""
    path = _state_path(rt)
    try:
        if path.is_symlink():
            raise ValueError("a symlink")
        data = json.loads(path.read_text(encoding="utf-8"))
        ids = {i for i in data.get("unverified", []) if isinstance(i, str) and _FILE.fullmatch(f"observe_{i}.yml")}
        deferrals = data.get("deferrals", 0)
        deferrals = deferrals if isinstance(deferrals, int) and not isinstance(deferrals, bool) and deferrals > 0 else 0
        return {"unverified": ids, "restart": data.get("restart") is True, "deferrals": deferrals}
    except FileNotFoundError:
        return {"unverified": set(), "restart": False, "deferrals": 0}
    except (OSError, ValueError, AttributeError) as exc:
        log.warning("observe sync state not read (%s): every target is checked again", type(exc).__name__)
        return {"unverified": set(), "restart": False, "deferrals": 0, "recheck": True}


def _save_state(rt: Any, unverified: set[str], restart: bool, deferrals: int = 0) -> None:
    """Write the state file (0600, atomic), or remove it when there is nothing to remember."""
    from stackhull.core.atomic import atomic_write

    path = _state_path(rt)
    if not unverified and not restart and not deferrals:
        if path.is_file() and not path.is_symlink():
            path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"unverified": sorted(unverified), "restart": restart, "deferrals": deferrals}
    atomic_write(path, (json.dumps(data, sort_keys=True) + "\n").encode(), 0o600)


def unverified_ids(rt: Any) -> set[str]:
    """Return the targets whose scrape file is on disk but not (yet) accepted by promtool."""
    return set(_state(rt)["unverified"])


# ------------------------------------------------------------------ the scrape and credential files


def _target_ids(rt: Any) -> set[str]:
    """Return the target ids that have a scrape or credential file in Prometheus's files root."""
    scrape = rt.paths.stacks / APP / "files" / "scrape"
    if not scrape.is_dir():
        return set()
    ids = set()
    for path in scrape.iterdir():
        if (match := _FILE.fullmatch(path.name)) and path.is_file() and not path.is_symlink():
            ids.add(match.group(1))
    return ids


def _remove_target(ctx: Any, target_id: str) -> bool:
    """Remove a target's scrape file (it names the credential) and its credential; return whether the scrape file existed."""
    gone = ctx.files.remove("stack", obs.observe_scrape_file(target_id))
    ctx.files.remove("stack", obs.observe_cred_file(target_id))
    return gone


def _remove_files(rt: Any) -> bool:
    """Remove every observe file without a context (Prometheus is gone); a plain unlink, never a symlink.

    The names are also dropped from the stack's ``.hook-files`` list, the bookkeeping ``ctx.files.remove``
    would have updated, so a later render does not remember files that no longer exist. The state file goes too.
    """
    state = _state_path(rt)
    if state.is_file() and not state.is_symlink():
        state.unlink()
    scrape = rt.paths.stacks / APP / "files" / "scrape"
    if not scrape.is_dir():
        return False
    names = []
    for target in scrape.iterdir():
        if _FILE.fullmatch(target.name) and target.is_file() and not target.is_symlink():
            target.unlink()
            names.append(f"scrape/{target.name}")
    if names:
        from stackhull.core.atomic import atomic_write

        side = rt.paths.stacks / APP / ".hook-files"
        try:
            have = set(side.read_text(encoding="utf-8").splitlines())
        except FileNotFoundError:
            have = set()
        left = have - set(names)
        if left != have:
            atomic_write(side, ("\n".join(sorted(left)) + "\n" if left else "").encode(), 0o600)
    return bool(names)


def promtool_verdict(rt: Any, timeout: int = PROMTOOL_TIMEOUT_S) -> bool | None:
    """Run ``promtool check config`` in the Prometheus container: ``True`` valid, ``False`` refused, ``None`` unknown.

    ``None`` covers a stopped or missing container, a failed exec and any exit code but 0 and 1 (promtool's own
    success and failure codes), such as 126/127 from an image without promtool. Its output is never logged: a
    refusal can quote the config.
    """
    try:
        res = rt.docker.exec(naming.container(APP), list(PROMTOOL), timeout=timeout)
    except Exception as exc:  # DockerError, DockerUnavailable, a timeout: promtool cannot judge now
        log.info("promtool check not run: %s", type(exc).__name__)
        return None
    if res.exit_code == 0:
        return True
    if res.exit_code == 1:
        return False
    return None


def _desired(rt: Any, installed: set[str], *, quiet: bool = False) -> dict[str, tuple[str | None, str]]:
    """Return ``{target id: (credential or None, scrape text)}`` for every target that is to be scraped now.

    A disabled target, a pve target while the pve-exporter is not installed, a target whose credential is
    missing or one a header cannot hold, and one the builder refuses are left out (so their files go). ``quiet``
    logs a left-out target at debug level only (the Grafana section asks first; the Prometheus section warns).
    """
    group = getattr(rt.settings, "observe", None)
    want: dict[str, tuple[str | None, str]] = {}
    for target in getattr(group, "targets", ()):
        if not target.enabled or (target.kind == "pve" and PVE_APP not in installed):
            continue
        try:
            value = None
            if target.kind == "node" and target.auth != "none":
                value = obs.credential(rt.secrets.get(secret_name(target.id)).reveal())
            elif target.kind == "pve":  # no module in pve.yml without a usable token: no scrape either
                obs.credential(rt.secrets.get(secret_name(target.id)).reveal())
            text = obs.observe_scrape(target, group.scrape_interval_s)
            if not obs.observe_scrape_ok(text, target.id):
                raise ValueError("the scrape file did not read back")
        except (OSError, ValueError, KeyError) as exc:  # the message never carries the value; one never stops the rest
            (log.debug if quiet else log.warning)("observe scrape not written for %s: %s", target.id, type(exc).__name__)
            continue
        want[target.id] = (value, text)
    return want


def _write(ctx: Any, target_id: str, value: str | None, text: str | bytes) -> tuple[bool, bool]:
    """Write a target's credential (or remove it when there is none), then its scrape file.

    Return ``(credential changed, scrape file changed)``.
    """
    cred = obs.observe_cred_file(target_id)
    if value is None:
        cred_changed = ctx.files.remove("stack", cred)
    else:
        cred_changed = ctx.files.write("stack", cred, value, secret=True)  # before the scrape file that names it
    return cred_changed, ctx.files.write("stack", obs.observe_scrape_file(target_id), text)


def _restore(ctx: Any, target_id: str, old_cred: bytes | None, old_yml: bytes | None) -> None:
    """Put a target's files back to the bytes they had before this sync (absent ones are removed)."""
    if old_yml is None:
        _remove_target(ctx, target_id)
        return
    if old_cred is None:
        ctx.files.remove("stack", obs.observe_cred_file(target_id))
    else:
        ctx.files.write("stack", obs.observe_cred_file(target_id), old_cred, secret=True)
    ctx.files.write("stack", obs.observe_scrape_file(target_id), old_yml)


class _Change:
    """One target whose files this sync writes: the new value and text, and the bytes to go back to."""

    __slots__ = ("id", "value", "text", "old_cred", "old_yml", "was_cred", "was_yml")

    def __init__(self, target_id: str, value: str | None, text: str, old: tuple[bytes | None, bytes | None],
                 was: tuple[bytes | None, bytes | None]) -> None:  # fmt: skip
        self.id, self.value, self.text = target_id, value, text
        (self.old_cred, self.old_yml), (self.was_cred, self.was_yml) = old, was


def _promtool_timeout(ctx: Any) -> int:
    """Return promtool's timeout: ``PROMTOOL_TIMEOUT_S``, never past the hook clock."""
    return max(1, min(PROMTOOL_TIMEOUT_S, int(ctx.remaining())))


def _put_back(ctx: Any, changes: list[_Change]) -> set[str]:
    """Return ``changes`` to the bytes they had when this sync began (no verdict on them yet); return their ids."""
    for change in changes:
        _restore(ctx, change.id, change.was_cred, change.was_yml)
    return {c.id for c in changes}


def _judge(rt: Any, ctx: Any, changes: list[_Change]) -> tuple[set[str], set[str], set[str]]:
    """Check the written ``changes`` with promtool; return ``(refused, kept unverified, deferred)``.

    One promtool run judges every change at once. Only a refusal looks closer (see the module notes). A refused
    change is back at its old bytes; a change kept in a config that fails anyway is ``kept unverified``; a
    ``deferred`` change got no verdict (promtool stopped answering, or no time was left) and is back at the bytes it
    had when the sync began. The closer look always checks at least one change, so every sync makes progress.
    """
    first = promtool_verdict(rt, _promtool_timeout(ctx))
    if first is not False:  # accepted, or promtool cannot judge now (the Python-side check is the guard)
        return set(), set(), set()
    for change in changes:
        _restore(ctx, change.id, change.old_cred, change.old_yml)
    base = promtool_verdict(rt, _promtool_timeout(ctx))
    if base is False:  # it fails without these changes too: not their fault; keep them, check again next time
        for change in changes:
            _write(ctx, change.id, change.value, change.text)
        log.warning("observe scrape written for %s; the Prometheus config fails without it too",
                    ", ".join(c.id for c in changes))  # fmt: skip
        return set(), {c.id for c in changes}, set()
    if base is None:  # promtool stopped answering: leave the bytes the sync found, try again shortly
        log.info("observe scrape changes left for a retry: promtool cannot judge now")
        return set(), set(), _put_back(ctx, changes)
    if len(changes) == 1:  # refused with it, valid without it: no extra run needed
        log.warning("observe scrape not written for %s: promtool refused the config", changes[0].id)
        return {changes[0].id}, set(), set()
    refused: set[str] = set()
    for index, change in enumerate(changes):
        if index and ctx.remaining() < PROMTOOL_TIMEOUT_S + RESTART_MIN_S:  # no time for one more run and the restart
            log.info("observe scrape changes left for a retry: %d not checked in time", len(changes) - index)
            return refused, set(), _put_back(ctx, changes[index:])
        _write(ctx, change.id, change.value, change.text)
        verdict = promtool_verdict(rt, _promtool_timeout(ctx))
        if verdict is True:
            continue
        if verdict is None:
            log.info("observe scrape changes left for a retry: promtool cannot judge now")
            return refused, set(), _put_back(ctx, changes[index:])
        _restore(ctx, change.id, change.old_cred, change.old_yml)
        refused.add(change.id)
        log.warning("observe scrape not written for %s: promtool refused the config", change.id)
    return refused, set(), set()


def sync_prometheus(rt: Any, ctx: Any) -> bool:
    """Write every scraped target's files, remove the others', check the changes once; return whether a file changed."""
    want = _desired(rt, set(records.installed_apps(rt.db)))
    state = _state(rt)
    unverified = set(want) if state.get("recheck") else state["unverified"] & set(want)
    changed = restart = False
    kept_text = _retention_text(rt, retention.PROMETHEUS_APP)
    on_disk = ctx.files.read("stack", retention.PROMETHEUS_FILE)
    if kept_text is not None and on_disk is not None and on_disk != kept_text.encode():
        # before the write: a sync cut off after it still restarts (the next one finds equal bytes)
        _save_state(rt, state["unverified"], True, state["deferrals"])
        ctx.files.write("stack", retention.PROMETHEUS_FILE, kept_text)
        state["restart"] = changed = True
    for target_id in sorted(_target_ids(rt) - set(want)):  # disabled, removed, secretless or refused
        restart = _remove_target(ctx, target_id) or restart
        changed = True
    changes: list[_Change] = []
    for target_id, (value, text) in want.items():
        old_cred = ctx.files.read("stack", obs.observe_cred_file(target_id))
        old_yml = ctx.files.read("stack", obs.observe_scrape_file(target_id))
        new_cred = None if value is None else value.encode()
        same = old_cred == new_cred and old_yml == text.encode()
        if same and target_id not in unverified:
            _write(ctx, target_id, value, text)  # a no-op that keeps both names in ``.hook-files``
            continue
        was = (old_cred, old_yml)
        if same:  # written earlier, never accepted: a refusal now removes it rather than "restoring" the same bytes
            old_cred = old_yml = None
        changes.append(_Change(target_id, value, text, (old_cred, old_yml), was))
    kept: set[str] = set()
    deferred: set[str] = set()
    if changes:
        # before the first byte is written: a sync cut off after the write leaves them listed for a recheck, and a
        # scrape file it changed leaves the restart pending (the recheck finds equal bytes and would not restart)
        moved = any(c.text.encode() != c.was_yml for c in changes)
        _save_state(rt, unverified | {c.id for c in changes}, state["restart"] or moved, state["deferrals"])
        try:
            for change in changes:
                _write(ctx, change.id, change.value, change.text)
            _refused, kept, deferred = _judge(rt, ctx, changes)
        except BaseException:
            for change in changes:  # never leave an unchecked change behind; the state file still lists them
                try:
                    _restore(ctx, change.id, change.old_cred, change.old_yml)
                except Exception as exc:
                    log.warning("observe scrape for %s not restored: %s", change.id, type(exc).__name__)
            raise
        # a deferred change is back at the bytes it had: still unverified if it was so before this sync
        unverified = (unverified - {c.id for c in changes}) | kept | (deferred & unverified)
        for change in changes:
            yml_now = ctx.files.read("stack", obs.observe_scrape_file(change.id))
            cred_now = ctx.files.read("stack", obs.observe_cred_file(change.id))
            restart = restart or yml_now != change.was_yml  # a credential alone is re-read at every scrape
            changed = changed or yml_now != change.was_yml or cred_now != change.was_cred
    restart = restart or state["restart"]
    deferrals = state["deferrals"] + 1 if deferred else 0
    if deferred:
        _ask_retry(deferrals)
    if restart and (kept or deferred & unverified):  # a config promtool refused (or never judged) is on disk
        log.warning("Prometheus not restarted: its config holds scrape files promtool has not accepted")
        _save_state(rt, unverified, True, deferrals)
        return changed
    if restart and ctx.remaining() < RESTART_MIN_S:  # a restart now would get a ~1 s grace: leave it to a retry
        log.info("Prometheus restart left for a retry: too little time left in this sync")
        _save_state(rt, unverified, True, deferrals)
        request_retry()
        return changed
    _save_state(rt, unverified, restart, deferrals)  # a restart that fails stays pending for the next sync
    if restart:
        obs.restart_if_running(ctx)
        _save_state(rt, unverified, False, deferrals)
    return changed


def _ask_retry(deferrals: int) -> None:
    """Request a retry for changes left unchecked, unless ``DEFER_MAX`` syncs in a row already left some."""
    if deferrals < DEFER_MAX:
        request_retry()
        return
    log.warning("observe scrape changes left unchecked by %d syncs in a row (promtool slow or silent): "
                "no more early retries; the next links sync checks them", deferrals)  # fmt: skip


def _pve_tokens(rt: Any) -> tuple[list[Any], dict[str, str]]:
    """Return the enabled pve targets that can have a module in ``pve.yml`` and their token values.

    A target without a stored token, with a token a file cannot hold or with an identity the builder refuses is
    left out and logged by its id and the exception's type; one such target never keeps the others from a module.
    """
    group = getattr(rt.settings, "observe", None)
    targets: list[Any] = []
    tokens: dict[str, str] = {}
    for target in getattr(group, "targets", ()):
        if target.kind != "pve" or not target.enabled:
            continue
        try:
            token = obs.credential(rt.secrets.get(secret_name(target.id)).reveal())
            obs.pve_modules([target], {target.id: token})  # the identity check, for this target alone
        except (OSError, ValueError, KeyError) as exc:  # the message never carries the value
            log.warning("observe pve module not written for %s: %s", target.id, type(exc).__name__)
            continue
        targets.append(target)
        tokens[target.id] = token
    return targets, tokens


def sync_pve_exporter(rt: Any, ctx: Any) -> bool:
    """Write the exporter's ``pve.yml`` whole; restart the exporter only when its bytes changed.

    With no usable pve target the file is the app's own placeholder (never empty: the exporter would not start). A
    file the Python-side check cannot read back is not written and the old one stays.
    """
    targets, tokens = _pve_tokens(rt)
    if tokens:
        text = obs.pve_modules(targets, tokens)
        if not obs.pve_modules_ok(text, tokens):
            log.warning("observe pve.yml not written: it did not read back")
            return False
        changed = ctx.files.write("stack", PVE_FILE, text, secret=True)
    else:
        changed = ctx.files.render("stack", PVE_FILE, PVE_TEMPLATE, secret=True)
    if changed:
        obs.restart_if_running(ctx)
    return changed


def _datasource_linked(ctx: Any) -> bool:
    """Say whether Grafana provisions the ``hull-prometheus`` datasource the rules query (not its delete file)."""
    import yaml

    raw = ctx.files.read("stack", obs.datasource_file(APP))
    try:
        data = yaml.safe_load(raw) if raw is not None else None
    except yaml.YAMLError:
        return False
    return isinstance(data, dict) and bool(data.get("datasources"))


def scraped_targets(rt: Any, want: dict[str, tuple[str | None, str]]) -> set[str]:
    """Return the wanted targets Prometheus really scrapes.

    A target counts when its scrape file on disk holds the wanted bytes and is not ``unverified`` (written but never
    accepted). It is read without a lock: a stale answer only counts low.
    """
    scrape = rt.paths.stacks / APP / "files"
    skip = unverified_ids(rt)
    out = set()
    for target_id, (_value, text) in want.items():
        path = scrape / obs.observe_scrape_file(target_id)
        try:
            if target_id not in skip and not path.is_symlink() and path.read_bytes() == text.encode():
                out.add(target_id)
        except OSError:
            continue
    return out


def rules_text(rt: Any, linked: bool) -> str | None:
    """Return the rule file the scraped targets want, or ``None`` when no rule is wanted (no target or datasource)."""
    installed = set(records.installed_apps(rt.db))
    if not linked or APP not in installed:
        return None
    scraped = scraped_targets(rt, _desired(rt, installed, quiet=True))
    group = getattr(rt.settings, "observe", None)
    targets = [t for t in getattr(group, "targets", ()) if t.id in scraped]
    if not targets:
        return None
    alerting = [t for t in targets if t.alerts]
    intervals = [t.interval_s if t.interval_s is not None else group.scrape_interval_s for t in alerting]
    return obs.observe_rules(obs.target_down_for(intervals or [group.scrape_interval_s]), len(alerting))


def sync_grafana(rt: Any, ctx: Any) -> bool:
    """Write the observe rules (or delete them by uid); restart Grafana only when the file's bytes changed."""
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
    changed = ctx.files.write("stack", obs.RULES_FILE, text)
    if changed:
        obs.restart_if_running(ctx)
    return changed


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
    """Write ``loki.yml`` with this host's log retention; restart Loki only when the file's bytes changed."""
    if ctx.files.read("stack", retention.LOKI_FILE) is None:  # the install renders it; never created here
        return False
    text = _retention_text(rt, LOKI_APP)
    if text is None:
        return False
    changed = ctx.files.write("stack", retention.LOKI_FILE, text)
    if changed:
        obs.restart_if_running(ctx)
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
    current = obs.alloy_parse(ctx.files.read("stack", obs.ALLOY_FILE))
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
        config = obs.alloy_config(current[0], text)
    else:
        if plan is not None:
            log.warning("hub push not configured: config.alloy is not a file the link sync wrote")
        config = obs.alloy_config(current[0]) if current is not None else None
    if config is not None and ctx.files.write("stack", obs.ALLOY_FILE, config):
        obs.restart_if_running(ctx)  # Alloy has no reload endpoint StackHull enables
        changed = True
    if plan is None:  # after the config that named them is gone
        for name in (agent_config.PUSH_CRED, agent_config.DAEMON_CRED):
            changed = ctx.files.remove("stack", name) or changed
    return changed


def run(jctx: Any) -> bool:
    """Sync the observe targets section by section, each under its own app lock; return whether a file changed.

    Sections run one after the other and never nest: ``app:prometheus`` -> ``app:pve-exporter`` -> ``app:grafana``
    -> ``app:loki`` -> ``app:alloy``. Grafana goes after Prometheus, so the alert rules count the scrape files the
    Prometheus section actually left on disk.
    """
    changed = _section(jctx, APP, _run_prometheus)
    changed = _section(jctx, PVE_APP, _run_pve_exporter) or changed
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
        log.info("observe targets not synced now (%s); a links sync is requested for later", exc)
        if callable(line := getattr(jctx, "log", None)):
            line(f"observe targets skipped: {lock} is busy or out of order; a links sync follows in about a minute")
        request_retry()
        return False
    with stack:
        return fn(jctx)


def _run_prometheus(jctx: Any) -> bool:
    """Sync the scrape files when Prometheus is installed; remove them (and build no context) when it is not."""
    from stackhull.lifecycle.hookctx import build_context  # hookctx imports the link tree

    rt = jctx.runtime
    if APP not in records.installed_apps(rt.db):
        return _remove_files(rt)
    ctx = build_context(jctx, APP, mode="reconcile")
    ctx.arm(HOOK_BUDGET_S)  # the clock promtool, the closer look and docker.restart read
    try:
        return sync_prometheus(rt, ctx)
    finally:
        ctx.revoke()


def _run_pve_exporter(jctx: Any) -> bool:
    """Sync ``pve.yml`` when the pve-exporter is installed; nothing else (its stack, and the file, go with the app)."""
    from stackhull.lifecycle.hookctx import build_context  # hookctx imports the link tree

    rt = jctx.runtime
    if PVE_APP not in records.installed_apps(rt.db):
        return False
    ctx = build_context(jctx, PVE_APP, mode="reconcile")
    ctx.arm(60.0)
    try:
        return sync_pve_exporter(rt, ctx)
    finally:
        ctx.revoke()


def _run_grafana(jctx: Any) -> bool:
    """Sync the alert rules when Grafana is installed; nothing else (its stack, and the file, go with the app)."""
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
