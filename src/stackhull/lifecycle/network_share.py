"""The ``storage.network_share`` job: the SMB share of an app, mounted at ``<paths.virtual_root>/<app id>``.

An app like Mycelium serves its library as a read-only SMB share inside the container network (``network_share`` in its
manifest, registry allowlist). StackHull mounts that share on the host, where the folder's health check, Plex's bind and
the virtual library expect a streaming app's files, and keeps the mount right: at its start, after each job of the app
and every minute.

**Who mounts.** The service has a mount namespace of its own (``core.unit``: ``PrivateTmp``, ``ProtectKernelTunables``),
so a mount(8) of a child process would never reach the host or Plex. ``mount``, ``umount`` and ``modprobe`` therefore
run as short transient units (``Systemd.run_wait``): PID 1 starts them in the host's namespace, outside the service's
sandbox, and the mount outlives a restart of the service. A ``.mount`` unit would do the same, but it calls mount(8)
without ``-i``, so the result would depend on whether the host has cifs-utils.

**What is mounted.** Only the share's name comes from the manifest. The address is the one Docker reports for the running
container; the folder, the port and every option are fixed here. ``cache=loose`` and ``rasize`` are needed: without them
a seek in a film never ends.

**What is never done.** Nothing is mounted over a folder that holds something. A mount is taken away only when it is a
CIFS mount at the folder StackHull uses, from a source StackHull recorded before it mounted it (or from the app's own
container); a mount that landed elsewhere, because the folder was swapped for a link, is taken away there. A mount is
replaced only when its folder gave an error or no answer, not when the look itself failed. Every look and every command
has a time limit, a stuck one keeps its unit or its lock so a second never joins it, and a failure is a reason in the
doctor, never an error of another app.
"""

from __future__ import annotations

import errno
import ipaddress
import json
import logging
import os
import posixpath
import time
from collections.abc import Iterable, Mapping
from contextlib import suppress
from functools import partial
from typing import Any

from stackhull.apps.registry import RegistryError
from stackhull.core import naming, systemd
from stackhull.core.atomic import atomic_write
from stackhull.core.checks import SystemHostProbe
from stackhull.core.jobs import JobConflict, JobContext, JobEvent, register_kind
from stackhull.core.locks import LockBusy, acquire
from stackhull.core.mountinfo import MOUNTINFO, MountRecord, MountTable, read_table
from stackhull.lifecycle import records
from stackhull.lifecycle.health import PROJECT_LABEL, _address, container_name
from stackhull.storage import virtual_probe
from stackhull.storage.layout import ensure_virtual_root
from stackhull.storage.ownership import PathEscapeError

log = logging.getLogger(__name__)
KIND = "storage.network_share"
STATE = "network-shares.json"
EVERY_S, JITTER_S = 60, 5
HOST_MOUNTINFO = "/proc/1/mountinfo"  # what the host has mounted; the service's own table follows it
PORT = 445
FSTYPES = frozenset({"cifs", "smb3"})
MOUNT, UMOUNT, MODPROBE = "/usr/bin/mount", "/usr/bin/umount", "/usr/sbin/modprobe"
COMMAND_S = 20  # systemd ends a command after this; its two kill waits of 5 s come on top
WAIT_S = 45.0  # for systemd's own answer
LOCK_WAIT_S = 10.0  # a longer job of the app settles the share at its end
AGAIN_S = 5.0  # a share that does not answer gets a second look after this
REMOUNT_EVERY_S = 120.0  # a mount that is there but dead is replaced at most this often
LAYERS = 4  # mounts of ours taken away from one folder in one run
SOURCES = 8  # earlier sources remembered while no mount has succeeded since


class System:
    """What this module asks of the host; tests replace ``systemd.run`` and the reads."""

    def __init__(self) -> None:
        self.systemd = systemd.Systemd(partial(systemd._run, timeout=WAIT_S))
        self.host = SystemHostProbe()

    def table(self, path: str = HOST_MOUNTINFO) -> MountTable:
        """Return a mount table: the host's, or the service's own."""
        return read_table(self.host.read_text, path)

    def answers(self, address: str) -> bool:
        """Say whether the share's port accepts a connection (2 s)."""
        return self.host.tcp_open(address, PORT)

    def has_cifs(self) -> bool:
        """Say whether the kernel can mount SMB shares right now."""
        return "cifs" in (self.host.read_text("/proc/filesystems") or "").split()

    def look(self, folder: str, lock: str) -> virtual_probe.Look:
        """Look at the mounted folder in a child process with a time limit."""
        return virtual_probe.look(folder, lock)

    def command(self, app_id: str, verb: str, argv: list[str]) -> str | None:
        """Run one command in the host's namespace; return why it failed."""
        try:
            self.systemd.run_wait(f"{naming.PREFIX}share-{app_id}-{verb}", argv, seconds=COMMAND_S)
        except systemd.SystemdError as exc:
            return str(exc)
        return None

    def wait(self) -> None:
        """Wait before the second look."""
        time.sleep(AGAIN_S)


system = System()
_remounted: dict[str, float] = {}  # app id -> when its dead mount was last replaced (monotonic)


def mount_argv(address: str, share: str, target: str, uid: int, gid: int) -> list[str]:
    """Return the one mount command there is; no option comes from an app.

    mount(8) follows a link at ``target``, with its ``-c`` too: ``_strays`` finds a mount that landed behind one.
    """
    options = (f"ip={address},guest,sec=none,ro,nosuid,nodev,noexec,vers=3.0,soft,uid={uid},gid={gid},file_mode=0444,"
               "dir_mode=0555,echo_interval=10,cache=loose,rasize=16777216,actimeo=30")  # fmt: skip
    return [MOUNT, "-i", "-t", "cifs", "-o", options, f"//{address}/{share}", target]


# ---------------------------------------------------------------- record


def load_state(paths: Any) -> dict[str, dict[str, Any]]:
    """Return ``{app id: {"target", "sources", "why"}}`` of the last run; empty when it can't be read."""
    try:
        state = json.loads((paths.root / STATE).read_bytes())
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in state.items() if isinstance(v, dict)} if isinstance(state, dict) else {}


def _sources(kept: Mapping[str, Any]) -> list[str]:
    """Return every source the row names: what StackHull mounted, or tried to, and may still turn up."""
    return [str(s) for s in kept.get("sources") or []]


def _note(paths: Any, app_id: str, new: Mapping[str, Any] | None) -> bool:
    """Record the app's row (``None`` drops it); return whether it changed."""
    state = load_state(paths)
    old = state.pop(app_id, None)
    if new is not None:
        state[app_id] = dict(new)
    if old == new:
        return False
    atomic_write(paths.root / STATE, json.dumps(state, sort_keys=True).encode(), 0o600)
    return True


# ---------------------------------------------------------------- what is there


def _share(rt: Any, app_id: str) -> str | None:
    """Return the share the installed app's manifest names; ``None`` for every other app."""
    with suppress(RegistryError):  # an app this release does not ship
        spec = rt.registry.get(app_id).containers.main.network_share
        return spec.share if spec is not None else None
    return None


def share_apps(rt: Any) -> set[str]:
    """Return the ids of the installed apps with a share."""
    return {a for a in records.installed_apps(rt.db) if _share(rt, a)}


def _server(rt: Any, app_id: str) -> tuple[str | None, str | None]:
    """Return ``(address of the running container, None)`` or ``(None, why there is none)``."""
    name = container_name(app_id, "main")
    info = rt.docker.inspect_container(name)
    if not info or not (info.get("State") or {}).get("Running"):
        return None, "the app is not running"
    if ((info.get("Config") or {}).get("Labels") or {}).get(PROJECT_LABEL) != naming.project(app_id):
        return None, f"the container {name} is not StackHull's"
    try:
        ip = ipaddress.IPv4Address(_address(rt, name, info) or "")
    except ValueError:
        return None, "its container has no address"
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved:
        return None, "its container has no address of its own"
    return str(ip), None


def _mounts() -> list[MountRecord]:
    """Return what is mounted on the host.

    Raises
    ------
    OSError
        The mount table cannot be read (or not to its end), so nothing may be concluded from it.
    """
    table = system.table()
    if not table.available or table.truncated:
        raise OSError("the mount table of the host can't be read")
    return list(table.records)


def _layers(target: str) -> list[MountRecord]:
    """Return the mounts at ``target`` on the host; the last one is what one sees there."""
    return [r for r in _mounts() if r.mount_point == target]


def _top(target: str) -> MountRecord | None:
    return next(reversed(_layers(target)), None)


def _ours(record: MountRecord, sources: Iterable[str | None]) -> bool:
    return record.fstype in FSTYPES and record.source in {s for s in sources if s}


def _still(target: str, sources: Iterable[str], source: str) -> list[str]:
    """Return the sources to remember, ``source`` last.

    An earlier one is forgotten only when ``source`` is mounted and it is not: until then the command that a time limit
    cut off may still bring its mount.
    """
    known = [*(s for s in sources if s != source), source]
    there = {r.source for r in _layers(target)}
    return [s for s in known if s in there] if source in there else known[-SOURCES:]


# ---------------------------------------------------------------- changes


def _take_away(app_id: str, target: str, sources: Iterable[str | None]) -> str | None:
    """Unmount what StackHull mounted at ``target``; return why something is left there."""
    sources = {s for s in sources if s}
    for _ in range(LAYERS):
        top = _top(target)
        if top is None:
            return None
        if not _ours(top, sources):
            return _foreign(top)
        why = None
        for verb, extra in (("umount", []), ("detach", ["-l"])):  # lazy only when the first one did not do it
            why = system.command(app_id, verb, [UMOUNT, "-i", "-c", *extra, target]) or why
            now = _top(target)
            if now is None or now.mount_id != top.mount_id:
                break
        else:
            return f"the old mount can't be taken away ({why or 'it is still there'})"
    return "too many mounts are stacked there"


def _foreign(record: MountRecord) -> str:
    return f"something StackHull did not mount is there ({record.fstype} from {record.source}); it is left alone"


def _folder(root: str, target: str) -> str | None:
    """Make the empty folder to mount on; return why it can't be used. Called only while nothing is mounted there."""
    own = system.table(MOUNTINFO)  # a look at a mount that is still here could hang
    if not own.available or any(r.mount_point == target for r in own.records):
        return "an earlier mount is still being taken away"
    try:
        ensure_virtual_root(root)
        if there := _made(root, posixpath.basename(target)):
            return f"the folder is not empty (it holds {there[0]!r}); move that away first"
    except PathEscapeError as exc:
        return str(exc)
    except OSError as exc:
        if exc.errno in (errno.ENOTDIR, errno.ELOOP):
            return "it is a link or a file, not a folder"
        return f"the folder can't be used ({exc.strerror or type(exc).__name__})"
    return None


def _made(root: str, name: str) -> list[str]:
    """Create the folder ``name`` in ``root`` if it is absent; return what it holds.

    An app that streams may write in ``root``, so every step goes through a descriptor that is no link. Windows has none
    and is never a deploy host.
    """
    if not hasattr(os, "O_NOFOLLOW"):
        with suppress(FileExistsError):
            os.mkdir(f"{root}/{name}")
        return sorted(os.listdir(f"{root}/{name}"))
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    at, fd, new = os.open(root, flags), None, False
    try:
        with suppress(FileExistsError):
            os.mkdir(name, dir_fd=at)
            new = True
        fd = os.open(name, flags, dir_fd=at)
        there = sorted(os.listdir(fd))
        if new and not there:  # the service's umask took the others' rights
            os.fchmod(fd, 0o755)  # nosec B103 - like virtual_root: containers pass it while nothing is mounted
        return there
    finally:
        for each in (fd, at):
            if each is not None:
                os.close(each)


def _strays(app_id: str, target: str, source: str, before: Iterable[int | None]) -> str | None:
    """Take away a mount of ``source`` that landed outside ``target``; return what happened, ``None`` when none did.

    Only while nothing is at ``target``: next to a mount there, a second one is its copy under another name of the folder.
    """
    known = set(before)
    found = [r for r in _mounts() if _ours(r, [source]) and r.mount_id not in known]
    for record in found:
        if why := _take_away(app_id, record.mount_point, [source]):
            return f"the folder was swapped for a link, and the share was mounted at {record.mount_point}: {why}"
    return "the folder was swapped for a link while the share was mounted; that mount was taken away again" if found else None


def _mount(ctx: JobContext, app_id: str, address: str, share: str, root: str, target: str,
           sources: list[str]) -> str | None:  # fmt: skip
    rt, source = ctx.runtime, f"//{address}/{share}"
    if why := _folder(root, target):
        return why
    if not system.answers(address):
        return "the app runs, but its share does not answer yet"
    if not system.has_cifs():
        failed = system.command("cifs", "load", [MODPROBE, "cifs"])
        if not system.has_cifs():
            return f"this host's kernel can't mount SMB shares: the module cifs is missing ({failed or 'not loaded'})"
    # before the mount: one that a crash or a time limit cuts off is still recognised as StackHull's
    sources = _still(target, sources, source)
    _note(rt.paths, app_id, {"target": target, "sources": sources, "why": "it is being mounted"})
    media, before = rt.settings.media, [r.mount_id for r in _mounts()]
    failed = system.command(app_id, "mount", mount_argv(address, share, target, int(media.puid), int(media.pgid)))
    top = _top(target)
    if top is None:
        return _strays(app_id, target, source, before) or f"it could not be mounted ({failed or 'the mount is not there'})"
    if not _ours(top, sources):
        return _foreign(top)
    if top.source != source:
        return "a mount from an earlier address came late; it is replaced at the next look"
    ctx.mark_acted()
    ctx.log(f"{app_id}: mounted {source} at {target}")
    return _look(rt, app_id, target).why


def _look(rt: Any, app_id: str, target: str) -> virtual_probe.Look:
    return system.look(target, str(rt.paths.locks / f"virtual-mount-{app_id}.lock"))  # the doctor's lock


# ---------------------------------------------------------------- one app


def _wanted(rt: Any, app_id: str) -> bool:
    """Say whether the app is installed and meant to run. An unreadable database raises: that is not a no."""
    row = rt.db.connection().execute("SELECT installed, desired_state FROM apps WHERE id = ?", (app_id,)).fetchone()
    return row is not None and bool(row["installed"]) and row["desired_state"] == "running"


def _settle(ctx: JobContext, app_id: str) -> tuple[dict[str, Any] | None, str | None]:
    """Bring one app's mount to what it should be; return its row to record, and why the share is away."""
    rt = ctx.runtime
    kept = load_state(rt.paths).get(app_id, {})
    share, root = _share(rt, app_id), rt.settings.paths.virtual_root
    target = posixpath.join(root, app_id) if root and share and _wanted(rt, app_id) else None
    was, sources = kept.get("target"), _sources(kept)
    if was and was != target:
        if any(_ours(r, sources) for r in _layers(was)):  # ours may lie under somebody else's: then the row stays
            if why := _take_away(app_id, was, sources):
                return kept, why
            ctx.log(f"{app_id}: unmounted its share from {was}")
        sources = []
    if target is None or share is None or root is None:
        return None, None
    address, away = _server(rt, app_id)
    source = f"//{address}/{share}" if address else None
    row = {"target": target, "sources": sources}
    top = _top(target)
    if top is not None:
        if not _ours(top, [*sources, source]):
            return row, _foreign(top)
        if source is None:
            return row, away  # the mount recovers by itself when the app comes back at the same address
        if top.source == source:
            look = _look(rt, app_id, target)
            if look.dead:
                system.wait()
                look = _look(rt, app_id, target)
            last = _remounted.get(app_id)
            if not look.dead or (last is not None and time.monotonic() - last < REMOUNT_EVERY_S):
                return {**row, "sources": _still(target, sources, source)}, look.why
            _remounted[app_id] = time.monotonic()
            ctx.log(f"{app_id}: the mounted share is dead ({look.why}); mounting it again")
        else:
            ctx.log(f"{app_id}: its container has a new address; mounting the share again")
        ctx.mark_acted()
        if why := _take_away(app_id, target, [*sources, source]):
            return row, why
    elif source is None:
        return row, away
    why = _mount(ctx, app_id, str(address), share, root, target, sources)
    return {"target": target, "sources": _still(target, sources, source)}, why


def reconcile(ctx: JobContext) -> None:
    """Settle every share; one app's failure stops neither the next one nor the job."""
    rt = ctx.runtime
    apps = sorted(share_apps(rt) | set(load_state(rt.paths)))
    for app_id in apps:
        ctx.check_cancel()
        try:
            with acquire(f"app:{app_id}", timeout=LOCK_WAIT_S, owner=KIND, paths=rt.paths):
                before = load_state(rt.paths).get(app_id)
                row, why = _guarded(ctx, app_id)
                now = None if row is None else {**row, "why": why}
                _note(rt.paths, app_id, now)
                if now != before:
                    ctx.mark_acted()
        except LockBusy:
            ctx.log(f"{app_id}: another job works on it; its share is looked at again after that")
            continue
        ctx.log(f"{app_id}: " + ("no share is wanted" if row is None else why or "the share is mounted and can be read"))
    if not apps:
        ctx.log("no installed app has a share")


def _guarded(ctx: JobContext, app_id: str) -> tuple[dict[str, Any] | None, str | None]:
    try:
        return _settle(ctx, app_id)
    except Exception as exc:  # Docker, the disk or the mount table: unknown is no reason to change anything
        log.warning("the network share of %s could not be settled", app_id, exc_info=True)
        kept = load_state(ctx.runtime.paths).get(app_id, {})
        return kept, f"it could not be checked ({type(exc).__name__})"


# ---------------------------------------------------------------- a stop, a removal, an uninstall


def release(ctx: JobContext, app_id: str) -> None:
    """Take the app's mount away while its container still answers; the caller holds the app's lock.

    Best effort: what is left is logged, and the next run of the job goes on with it. Never raises.
    """
    rt = ctx.runtime
    try:
        kept, share, root = load_state(rt.paths).get(app_id, {}), _share(rt, app_id), rt.settings.paths.virtual_root
        if not kept and not share:
            return
        target = kept.get("target") or (posixpath.join(root, app_id) if root else None)
        if target is None or _top(target) is None:
            return
        address = _server(rt, app_id)[0] if share else None
        if why := _take_away(app_id, target, [*_sources(kept), f"//{address}/{share}" if address else None]):
            ctx.log(f"warning: the share of {app_id} at {target}: {why}")
            return
        ctx.log(f"{app_id}: its share was unmounted from {target}")
    except Exception as exc:  # a stop or a removal never fails on it
        ctx.log(f"warning: the share of {app_id} was not unmounted: {type(exc).__name__}")


def release_all(paths: Any) -> list[str]:
    """Take every recorded mount away (``hull uninstall``); return a line for each. Never raises."""
    out = []
    for app_id, kept in load_state(paths).items():
        target = str(kept.get("target") or "")
        try:
            if not target or _top(target) is None:
                continue
            why = _take_away(app_id, target, _sources(kept))
        except Exception as exc:
            why = type(exc).__name__
        out.append(f"the share at {target} was left mounted: {why}" if why else f"share unmounted from {target}")
    return out


# ---------------------------------------------------------------- the doctor's words


def trouble(db: Any, paths: Any, app_id: str) -> str | None:
    """Return why the app's share is away, as far as the record says; ``None`` when it was right."""
    if not records.wants_running(db, app_id):
        return "the app is stopped, so its share is not mounted"
    kept = load_state(paths).get(app_id)
    return "it was not mounted yet" if kept is None else kept.get("why")


# ---------------------------------------------------------------- triggers


def _submit(rt: Any, actor: str) -> int | None:
    """Submit the job unless no app has a share and none is recorded. A failing check submits."""
    try:
        if not share_apps(rt) and not load_state(rt.paths):
            return None
    except Exception:
        log.debug("network share precheck failed; submitting", exc_info=True)
    with suppress(JobConflict):  # one runs already; the next one is a minute away
        return rt.runner.submit(KIND, {}, actor=actor)
    return None


def _after_job(rt: Any) -> Any:
    def listener(event: JobEvent) -> None:
        if event.type != "status" or event.data.get("status") not in ("succeeded", "failed", "cancelled"):
            return
        job = rt.runner.get(event.job_id)
        if job.kind != KIND and job.app_id and (_share(rt, job.app_id) or job.app_id in load_state(rt.paths)):
            _submit(rt, "system")

    return listener


def start_triggers(rt: Any) -> None:
    """Startup hook: settle the shares now, and after each job of an app that has one."""
    rt.runner.add_listener(_after_job(rt))
    _submit(rt, "system")


def register_schedule(scheduler: Any) -> None:
    """Every minute; no job while no app has a share."""
    from stackhull.core.scheduler import Interval

    scheduler.register(KIND, Interval(EVERY_S, jitter=JITTER_S), lambda rt: _submit(rt, "scheduler"))


register_kind(KIND, lambda ctx, _params: reconcile(ctx), locks=lambda params, rt: [], single_flight=True, quiet=True)
