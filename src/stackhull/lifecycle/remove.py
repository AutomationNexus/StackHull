"""Remove one app: ``compose down`` for ``hull-<id>`` only; config, data, secrets and network stay.

An installed app whose definition is gone (a bundled app a release retired, such as the 1.x ``pve-exporter``) is
still removable: its rendered compose file takes it down, and since it can never be installed again its owned
secrets go too, and so does any retired link network nothing uses any more.

An app that reads the Docker API (``docker_api: read``) also loses its socket-proxy volume, the one named volume
StackHull makes: ``compose down`` keeps it and it holds a unix socket, never data.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from stackhull.apps import dockerapi, linknet
from stackhull.apps.manifest import AppManifest
from stackhull.apps.registry import RegistryError
from stackhull.apps.generations import clear_generation
from stackhull.core import activity, naming, runtime_state
from stackhull.core.jobs import JobContext, register_kind
from stackhull.lifecycle import alloc, edge, network_share, records, shared_vpn, switch_paths
from stackhull.lifecycle.health import PROJECT_LABEL
from stackhull.lifecycle.order import removal_blockers
from stackhull.links import reconcile
from stackhull.lifecycle.redeploy import LifecycleError, _compose, remove_stale_gluetun


def definition(rt: Any, app_id: str) -> AppManifest | None:
    """Return ``app_id``'s definition, or ``None`` when the registry no longer has one (a retired app)."""
    try:
        return rt.registry.get(app_id)
    except RegistryError:
        return None


def _blockers(rt: Any, app_id: str) -> list[str]:
    if definition(rt, app_id) is None:  # no definition: no app can require it
        return []
    return removal_blockers(rt.registry, app_id, records.installed_apps(rt.db))


def remove_preview(rt: Any, app_id: str) -> list[str]:
    """Return what ``remove`` would do and what it keeps, one line each (shown before confirming)."""
    from stackhull.updates import apply  # updates imports the lifecycle

    m = definition(rt, app_id)
    names = sorted(c.name for c in rt.docker.list_containers({PROJECT_LABEL: naming.project(app_id)}))
    lines = [f"containers removed: {', '.join(names) or 'none'}"]
    lines.append(f"stack removed: {rt.paths.stacks / app_id}")
    if blockers := _blockers(rt, app_id):
        lines.append(f"blocked: {app_id} is required by: {', '.join(blockers)}")
    if m is None:
        lines.append(f"{app_id} has no definition in this release: its secrets are deleted, its config dir is kept")
    else:
        if why := apply.interrupted_refusal(rt, app_id):
            lines.append(f"installing {app_id} again on the kept data can start the older version on data the newer one "
                         f"changed. {why}")  # fmt: skip
        lines.append(f"config kept: {rt.settings.paths.config_root}/{m.name}")
    return lines


def _drop_proxy_volume(ctx: JobContext, app_id: str) -> None:
    """Remove ``hull-<app>-dockerapi`` after the down; best effort, by its exact name (never a prune, never ``--volumes``).

    ``compose down`` without ``--volumes`` keeps it, and ``--volumes`` would also take an image's anonymous volumes,
    which this removal promises to keep. A failure is logged, never raised: an orphan socket volume is harmless.
    """
    name = dockerapi.volume_name(app_id)
    try:
        gone = ctx.runtime.docker.volume_remove(name)
    except Exception as exc:  # the removal must not fail on a leftover socket volume
        ctx.log(f"warning: {name} could not be removed: {exc}")
    else:
        ctx.log(f"removed {name}: the socket proxy's volume" if gone else f"{name} was already gone")


def remove_app(ctx: JobContext, app_id: str) -> None:
    """Take ``hull-<app_id>`` down and forget the install; a second call is a no-op."""
    rt = ctx.runtime
    manifest = definition(rt, app_id)
    if manifest is not None and manifest.group == "builtin":  # the API refuses first; this is the backstop
        raise LifecycleError(f"{app_id} is built in and cannot be removed")
    app = records.get_app(rt.db, app_id)
    stack = rt.paths.stacks / app_id
    has_containers = bool(rt.docker.list_containers({PROJECT_LABEL: naming.project(app_id)}))
    if not (app and app.installed) and not has_containers and not stack.exists():
        ctx.log(f"{app_id} is not installed")
        return
    if blockers := _blockers(rt, app_id):
        raise LifecycleError(f"{app_id} is required by: {', '.join(blockers)}")
    compose_file = stack / "compose.yml"
    if has_containers and not compose_file.is_file():
        # compose down needs the file; never record the app removed while its containers run
        raise LifecycleError(
            f"containers of hull-{app_id} exist but {compose_file} is gone; "
            f"install or redeploy {app_id} again, then remove it"
        )
    ctx.step("unlink")
    reconcile.on_app_removing(ctx, app_id)
    network_share.release(ctx, app_id)  # while its server still answers
    ctx.step("down")
    if compose_file.is_file():
        _compose(ctx, "down", rt.docker.compose_down, app_id)
    if manifest is not None and dockerapi.enabled(manifest):  # every docker_api app, not Alloy alone
        _drop_proxy_volume(ctx, app_id)
    remove_stale_gluetun(ctx, app_id)  # an old own tunnel is in no render, so the down left it
    records.set_desired_state(rt.db, app_id, "stopped")  # nothing may start it again
    ctx.step("release ports")
    ctx.log(f"released {alloc.release_app(rt.db, app_id)} port and address rows")  # only after down
    if change := shared_vpn.reconcile(ctx, app_id, leaving=True):  # its ports and alias leave the shared tunnel
        shared_vpn.cascade(ctx, change)
    if manifest is not None:  # a retired app's definition is gone, and with it any sidecar it declared
        shared_vpn.drop_sidecar_network(ctx, app_id)  # hull-vpn held it during the compose down above
    # a stack network (hull-observe included) is a stack's, never dropped with an app
    ctx.step("remove stack")
    shutil.rmtree(stack, ignore_errors=True)
    if app:  # a half-installed app may have no row
        records.mark_removed(rt.db, app_id)
        activity.record(rt.db, actor="system", action="app.removed", target=app_id, detail={})
    if runtime_state.delete(rt.db, edge.MOVE_PREFIX + app_id):
        # a change that never finished describes a row the reinstall will not have
        ctx.log(f"cleared an unfinished exposure change record of {app_id}")
    clear_generation(rt.db, app_id)  # a reinstall is a fresh install and picks its generation again
    if manifest is None:
        _forget_retired(ctx, app_id)
        ctx.log(f"removed {app_id}, which this release no longer ships; config and data are kept")
        return
    ctx.log(f"removed {app_id}; config, data and secrets are kept ({naming.cmd('credentials forget', app_id)} "
            "deletes the secrets)")


def _forget_retired(ctx: JobContext, app_id: str) -> None:
    """After a retired app went: delete its owned secrets and drop the retired link networks nothing uses any more.

    It can never be installed again, so nothing would ever read its secrets (the pve-exporter's held a Proxmox API
    token). A retired network still in use (a Prometheus not redeployed since 1.x) is kept and logged; the doctor's
    network check names it until it goes.
    """
    from stackhull.lifecycle import rotate  # inside: it loads the hook modules

    rt = ctx.runtime
    owned = [m.name for m in rt.secrets.list() if m.owner_app == app_id]
    gone = sum(bool(rt.secrets.delete(name)) for name in owned)
    rotate.forget_marks(rt, app_id)
    ctx.log(f"deleted {gone} secret(s) of {app_id}")
    for short in linknet.RETIRED:
        name = naming.link_network(short)
        try:
            rt.docker.network_remove(name)
        except Exception as exc:  # in use or refused: the doctor keeps reporting it
            ctx.log(f"kept {name}: {type(exc).__name__}")
        else:
            ctx.log(f"removed {name} if it existed: nothing in this release uses it")


def app_config_root(rt: Any, app_id: str) -> Path:
    """Return ``app_id``'s app root ``<config_root>/<Name>``: every config mount without an override, as backups see it.

    A finalize deletes this whole dir: the first mount alone would leave BetterDesk's ``console``
    (password hashes, TOTP secrets) behind.
    """
    return switch_paths.app_root(rt, app_id)


def purge_retained(rt: Any, app_id: str, path: str | os.PathLike[str]) -> bool:
    """Delete the retained config dir of a parked, not installed app (switch finalize); True if deleted.

    Refuses (``LifecycleError``) an installed app, a path that is not ``app_id``'s app root
    (``<config_root>/<Name>``) or under it,
    a path through a symlink (every component is resolved and must equal the lexical path), and a config
    dir that is not strictly inside ``paths.config_root``, and a tree holding a mount point or another
    filesystem. A path that is itself a mount point is emptied, not removed. A missing path is not an error
    (False).
    """
    rec = records.get_app(rt.db, app_id)
    if rec and rec.installed:
        raise LifecycleError(f"{app_id} is installed: its config is not parked")
    root = Path(os.path.realpath(rt.settings.paths.config_root))
    own = Path(os.path.realpath(app_config_root(rt, app_id)))
    lexical = Path(os.path.abspath(path))
    real = Path(os.path.realpath(lexical))
    if root not in own.parents:
        raise LifecycleError(f"{app_id}'s config dir is not inside the config root; refusing to delete it")
    if real != lexical or os.path.islink(lexical):
        raise LifecycleError(f"{lexical} goes through a symlink; refusing to delete it")
    if real != own and own not in real.parents:
        raise LifecycleError(f"{lexical} is not {app_id}'s config dir; refusing to delete it")
    if not os.path.lexists(real):
        return False
    if not real.is_dir():
        raise LifecycleError(f"{lexical} is not a directory; refusing to delete it")
    _refuse_mounts(real)
    if os.path.ismount(real):  # a bind or volume mounted on the dir: empty it, the mount point stays
        for child in real.iterdir():
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
        return True
    shutil.rmtree(real)  # links inside are unlinked, never followed
    return True


def _refuse_mounts(top: Path) -> None:
    """Refuse when anything below ``top`` is a mount point or on another filesystem than ``top``.

    ``rmtree`` would otherwise delete into a bind-mounted share. Links are not followed (``lstat``).
    """
    dev = os.lstat(top).st_dev
    for dirpath, dirnames, filenames in os.walk(top, followlinks=False):
        for name in (*dirnames, *filenames):
            child = os.path.join(dirpath, name)
            if os.path.ismount(child) or os.lstat(child).st_dev != dev:
                raise LifecycleError(f"{child} is a mount point or on another filesystem; refusing to delete "
                                     f"{top}")  # fmt: skip


def _remove_job(ctx: JobContext, p: dict[str, Any]) -> None:
    from stackhull.lifecycle.edge import trigger_apply  # edge imports redeploy
    from stackhull.lifecycle.route_takeover import close_open, reopen  # route_takeover imports this module

    # a normal removal ends the takeover undo window, and before the app leaves: a manager that dies in between must
    # not leave an open row of an app that is gone, or its next start would restore the external route
    closed = close_open(ctx.runtime, p["app"])
    try:
        remove_app(ctx, p["app"])
    except BaseException:  # a cancel too: an app that is still installed keeps its undo
        if p["app"] in records.installed_apps(ctx.runtime.db):
            reopen(ctx.runtime, closed)
        raise
    # the route file must go even if the manager stops while the watchers are rewritten: record and queue it first
    trigger_apply(ctx.runtime)  # drop the app's route file
    from stackhull.lifecycle import watchers  # watchers imports hookctx, which imports this

    watchers.after_change(ctx)  # a watcher's own tiles drop the app that is gone; its lock is in _remove_locks


def _remove_locks(p: dict[str, Any], rt: Any) -> list[str]:
    from stackhull.lifecycle import watchers  # watchers imports hookctx, which imports this

    # a watcher is held for the whole job: its tiles are rewritten after the removal, and an ``app:*`` lock
    # cannot be taken later while a name that sorts after it is held (Homepage need not consume the removed app)
    ids = sorted({p["app"], *reconcile.consumers_of(rt, p["app"]),
                  *(n.removeprefix("app:") for n in watchers.lock_names(rt))})  # fmt: skip
    return ["network", *(f"app:{a}" for a in ids), *shared_vpn.lock_names(rt, ids)]


register_kind("app.remove", _remove_job, locks=_remove_locks)
