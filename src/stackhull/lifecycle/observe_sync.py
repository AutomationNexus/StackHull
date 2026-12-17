"""The Observe stack scrapes the hosts in the ``observe`` settings: ``scrape/observe_<id>.yml`` plus its credential.

Notes
-----
Observe targets are a settings group, not apps, so no ``link_metrics`` hook can write their scrape files. This
module writes them the way ``federation_sync`` writes a hub's fleet: through a hook context of the app that reads
them, so every file is listed in ``.hook-files`` (a re-render keeps it, drift never reports it). Each target's
credential lives in ``secrets/observe-target-<id>``; for a node target with ``basic`` or ``bearer`` auth its only
copy outside ``secrets/`` is ``scrape/observe_<id>.cred`` (0640), written before the scrape file that names it. A
pve target's scrape file holds no credential at all: the pve-exporter's ``pve.yml`` module does.

The sync runs as sections, each under its own app lock, one after the other and never nested (``core/locks.py``
order, so the sync never holds ``app:prometheus`` while it takes ``app:grafana``):

* ``app:grafana``: the observe alert rules, ``alerting/observe-rules.yml`` (only while Grafana is installed).
* ``app:prometheus``: the scrape and credential files.
* ``app:pve-exporter``: the exporter's ``pve.yml`` (one module per usable pve target, each holding its API token), and
  only while the pve-exporter app is installed (a pve target has no scrape file without it).

``pve.yml`` is read by the exporter once, at its start, and the exporter refuses to start with no module in it. The
file is therefore never empty: the app ships a placeholder module (``files/pve.yml.j2``) that the first install
renders, and the sync writes that same template again while no pve target is usable. It rewrites the whole file
(``secret=True``: 0640, hook-owned so a render and the drift check leave it alone) and restarts the exporter only when
its bytes changed. The scrape files go first (``app:prometheus``), so for a moment after a new target a scrape can
meet an exporter that does not know the module yet: it answers 400 and the next scrape is right.

A disabled, removed or secretless target has both files removed, so a stale credential is never left. A bad scrape
file makes Prometheus refuse its WHOLE config (every scrape stops), so a changed target is guarded: the old bytes
are kept, the new ones written, and ``promtool check config`` (shipped as ``/bin/promtool`` in the
``prom/prometheus`` image) runs in the Prometheus container. A refusal restores the old bytes unless the config
still fails with them (then something else broke it, and the target's own file passed the Python-side check). When
promtool cannot run (Prometheus is stopped, or the exec failed) the Python-side check (``observe_scrape_ok``) is the
only guard. Prometheus has no reload endpoint: it restarts only when a file changed. A log line carries a target id
and an exception's type name, never a value.

The alert rules are written only while at least one target is scraped (the same set the Prometheus section writes,
computed before it) and Grafana has the ``hull-prometheus`` datasource the rules query. Without either, a file that
was written before becomes ``deleteRules`` for every observe uid (Grafana keeps a provisioned rule whose file
changed or went, so the file is never just removed); a host that never had rules gets no file. The dead-man rule
expects as many ``up`` series as targets with alerts on are scraped. Grafana reads the file at start only, so it
restarts when the bytes changed, never otherwise. No rule names a receiver: the default notification policy routes
them, which the operator points at the ntfy contact point (the app's checklist).
"""

from __future__ import annotations

import logging
import re
from contextlib import ExitStack
from typing import Any

import stackhull.links.observe as obs
from stackhull.core import locks, naming
from stackhull.lifecycle import records

log = logging.getLogger(__name__)

APP = "prometheus"
GRAFANA_APP = "grafana"
PVE_APP = "pve-exporter"
PVE_FILE = "pve.yml"  # in the pve-exporter's files root, mounted at /etc/prometheus (its default ``--config.file`` directory)
PVE_TEMPLATE = "pve.yml.j2"  # the placeholder module the app ships: the exporter refuses to start with an empty file
SECRET_PREFIX = "observe-target-"  # the secret of a target: ``observe-target-<id>``
LOCK_WAIT_S = 5.0  # how long a section waits for its app lock; busy or out of order skips (the next sync repairs)
PROM_CONFIG = "/etc/prometheus/prometheus.yml"  # the file the container starts with (its app.yml ``command``)
PROMTOOL = ("promtool", "check", "config", PROM_CONFIG)
PROMTOOL_TIMEOUT_S = 30
_FILE = re.compile(r"observe_([a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?)\.(?:yml|cred)")


def secret_name(target_id: str) -> str:
    """Return the SecretStore name of a target's credential."""
    return f"{SECRET_PREFIX}{target_id}"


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
    """Remove a target's scrape file (it names the credential) and its credential; return whether either existed."""
    gone = ctx.files.remove("stack", obs.observe_scrape_file(target_id))
    return ctx.files.remove("stack", obs.observe_cred_file(target_id)) or gone


def _remove_files(rt: Any) -> bool:
    """Remove every observe file without a context (Prometheus is gone); a plain unlink, never a symlink.

    The names are also dropped from the stack's ``.hook-files`` list, the bookkeeping ``ctx.files.remove``
    would have updated, so a later render does not remember files that no longer exist.
    """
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


def promtool_verdict(rt: Any) -> bool | None:
    """Run ``promtool check config`` in the Prometheus container: ``True`` valid, ``False`` refused, ``None`` unknown.

    ``None`` covers a stopped or missing container, a failed exec and any exit code but 0 and 1 (promtool's own
    success and failure codes), such as 126/127 from an image without promtool. Its output is never logged: a
    refusal can quote the config.
    """
    try:
        res = rt.docker.exec(naming.container(APP), list(PROMTOOL), timeout=PROMTOOL_TIMEOUT_S)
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


def _write(ctx: Any, target_id: str, value: str | None, text: str | bytes) -> bool:
    """Write a target's credential (or remove it when there is none), then its scrape file; return whether either changed."""
    cred = obs.observe_cred_file(target_id)
    if value is None:
        changed = ctx.files.remove("stack", cred)
    else:
        changed = ctx.files.write("stack", cred, value, secret=True)  # before the scrape file that names it
    return ctx.files.write("stack", obs.observe_scrape_file(target_id), text) or changed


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


def sync_prometheus(rt: Any, ctx: Any) -> bool:
    """Write every scraped target's files, remove the others', guard each change; return whether a file changed."""
    want = _desired(rt, set(records.installed_apps(rt.db)))
    changed = False
    for target_id in sorted(_target_ids(rt) - set(want)):  # disabled, removed, secretless or refused
        changed = _remove_target(ctx, target_id) or changed
    for target_id, (value, text) in want.items():
        old_cred = ctx.files.read("stack", obs.observe_cred_file(target_id))
        old_yml = ctx.files.read("stack", obs.observe_scrape_file(target_id))
        new_cred = None if value is None else value.encode()
        if old_cred == new_cred and old_yml == text.encode():
            _write(ctx, target_id, value, text)  # a no-op that keeps both names in ``.hook-files``
            continue
        _write(ctx, target_id, value, text)
        if promtool_verdict(rt) is False:
            _restore(ctx, target_id, old_cred, old_yml)
            if promtool_verdict(rt) is False:  # it fails without this target's change too: not this file's fault
                _write(ctx, target_id, value, text)
                log.warning("observe scrape for %s written; the Prometheus config fails without it too", target_id)
            else:
                log.warning("observe scrape not written for %s: promtool refused the config", target_id)
                continue
        changed = True
    if changed:
        obs.restart_if_running(ctx)
    return changed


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


def rules_text(rt: Any, linked: bool) -> str | None:
    """Return the rule file the scraped targets want, or ``None`` when no rule is wanted (no target or datasource)."""
    installed = set(records.installed_apps(rt.db))
    if not linked or APP not in installed:
        return None
    want = _desired(rt, installed, quiet=True)
    group = getattr(rt.settings, "observe", None)
    targets = [t for t in getattr(group, "targets", ()) if t.id in want]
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


def run(jctx: Any) -> bool:
    """Sync the observe targets section by section, each under its own app lock; return whether a file changed.

    Sections run one after the other and never nest (``app:grafana`` -> ``app:prometheus`` -> ``app:pve-exporter``).
    The Grafana section goes first: it reads the same target set the Prometheus section then writes.
    """
    changed = _section(jctx, GRAFANA_APP, _run_grafana)
    changed = _section(jctx, APP, _run_prometheus) or changed
    changed = _section(jctx, PVE_APP, _run_pve_exporter) or changed
    return changed


def _section(jctx: Any, app_id: str, fn: Any) -> bool:
    """Run ``fn(jctx)`` under ``app:<app_id>`` (kept when held, else taken, bounded); busy or out of order skips."""
    rt = jctx.runtime
    lock = f"app:{app_id}"
    if lock in locks.held():
        return fn(jctx)
    stack = ExitStack()
    try:
        stack.enter_context(locks.acquire(lock, timeout=LOCK_WAIT_S, owner="links.observe_sync", paths=rt.paths))
    except (locks.LockBusy, locks.LockOrderError) as exc:
        log.info("observe targets not synced now (%s); the next links sync repairs it", exc)
        if callable(line := getattr(jctx, "log", None)):
            line(f"observe targets skipped: {lock} is busy or out of order; the next links sync repairs it")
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
    ctx.arm(60.0)  # the clock docker.restart reads; an unarmed context has no deadline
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
