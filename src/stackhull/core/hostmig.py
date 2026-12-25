"""The one-time host rename: plan, journal and apply what a tag change leaves behind.

Notes
-----
``stackhull.core.state_migration`` renames the stored files before the database opens. This module
runs afterwards, once the manager owns a database, and moves everything else: Compose projects,
networks and volumes, stored JSON values, PATH links and the managed files inside apps. Docker has no
rename operation, so the planner compares the live host with the names this release derives and the
executor recreates or removes whatever still carries the old tag.

The plan is a tuple of typed actions; an action that cannot be decided safely is ``blocked`` and the
unattended start then changes nothing. The journal is a small JSON document beside the file-migration
journal, written atomically after every step, so a crash resumes at the next pending action. It is
deleted only after verification. A host with no old objects writes no journal at all.
"""

from __future__ import annotations

import json
import logging
import os
import re
import socket
import sqlite3
import base64
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from stackhull import __version__
from stackhull.core import naming
from stackhull.core.atomic import atomic_write
from stackhull.core.checks import CheckResult, register_check
from stackhull.core.db import Database
from stackhull.core.paths import StatePaths, ensure_dir
from stackhull.core.settings import Settings
from stackhull.docker.controller import MANAGED_LABEL, DockerError, UnmanagedRefused, managed_labels

log = logging.getLogger(__name__)

# The default network and panel host label of the release before the rename. They are read-only
# detection values: nothing this release writes uses them.
OLD_PACKAGE = "cognitivesystems"
OLD_PREFIX = f"{naming.OLD_TAG}-"
PROJECT_LABEL = "com.docker.compose.project"
_STATE_JOURNAL = "rename.json"  # owned by state_migration; never written or removed here
JOURNAL_NAME = "host-rename.json"
JOURNAL_SCHEMA = 1
_RELEASE = __version__
_STATES = ("pending", "done", "blocked")
_APP_RE = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
_OLD_TOKEN = re.compile(rf"(^|[-._]){re.escape(naming.OLD_TAG)}([-._]|$)")
_SCAN_LIMIT = 64 * 1024
_SCAN_FILES = 500

# Action kinds. The order below is the execution order, and it matters: the old container and
# network names carry the same subnets as the new ones, so every old container is stopped before
# any old network is removed, and every old network is gone before the new networks are created
# and the apps are deployed onto them.
KIND_SETTING = "setting"
KIND_REMOVE = "remove"
KIND_NETREMOVE = "netremove"
KIND_NETWORK = "network"
KIND_VPN = "vpn"
KIND_APP = "app"
KIND_DOCKERAPI = "dockerapi"
KIND_FILE = "file"
KIND_PANEL = "panel"
KIND_EDGE = "edge"
KIND_LINKS = "links"
KIND_GRAFANA = "grafana"
KIND_PATH = "path"
KIND_DNS = "dns"
KIND_QBIT = "qbittorrent"
KIND_REPORT = "report"
KIND_STATE = "state"
KINDS = (
    KIND_STATE,
    KIND_SETTING,
    KIND_QBIT,
    KIND_REMOVE,
    KIND_NETREMOVE,
    KIND_NETWORK,
    KIND_VPN,
    KIND_APP,
    KIND_DOCKERAPI,
    KIND_FILE,
    KIND_PANEL,
    KIND_EDGE,
    KIND_LINKS,
    KIND_GRAFANA,
    KIND_PATH,
    KIND_DNS,
    KIND_REPORT,
)
_ORDER = {kind: index for index, kind in enumerate(KINDS)}


class HostMigrationError(RuntimeError):
    """The host migration cannot continue safely; the message says why and nothing was guessed."""


class HostMigrationBlocked(HostMigrationError):
    """At least one action needs a decision; the unattended start changed nothing."""


@dataclass(frozen=True)
class Action:
    """One typed thing to do; ``blocked`` explains why it cannot be done unattended."""

    kind: str
    key: str
    detail: str
    blocked: str | None = None

    @property
    def id(self) -> str:
        """Return the stable step id used by the journal."""
        return f"{self.kind}:{self.key}"


@dataclass(frozen=True)
class Plan:
    """The typed actions for one host, already in execution order."""

    actions: tuple[Action, ...]

    @property
    def blocked(self) -> tuple[Action, ...]:
        """Return the actions that need an operator decision."""
        return tuple(a for a in self.actions if a.blocked)

    @property
    def pending(self) -> tuple[Action, ...]:
        """Return the actions the unattended start may run."""
        return tuple(a for a in self.actions if not a.blocked)

    @property
    def known(self) -> bool:
        """Return True when every action is one this release knows how to run."""
        return all(a.kind in _ORDER for a in self.actions)

    def summary(self) -> str:
        """Return a one-line description for logs and the dry run."""
        work = len(self.pending)
        blocked = len(self.blocked)
        if not self.actions:
            return "no pre-rename objects found"
        return f"{work} action(s)" + (f", {blocked} blocked" if blocked else "")


def _now() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _version_tuple(text: str) -> tuple[int, ...]:
    """Return the leading numeric components of a release string (``1.2.3rc1`` -> ``(1, 2, 3)``)."""
    parts = re.findall(r"\d+", text.split("+", 1)[0].split("rc", 1)[0])
    return tuple(int(p) for p in parts)


def _has_old_token(value: str) -> bool:
    lowered = value.lower()
    return OLD_PACKAGE in lowered or _OLD_TOKEN.search(lowered) is not None


def new_name(value: str) -> str:
    """Return the post-rename spelling of a stored object name."""
    if value == OLD_PACKAGE:
        return naming.PACKAGE
    if value.startswith(OLD_PREFIX):
        return naming.PREFIX + value[len(OLD_PREFIX):]
    if value.startswith(f"{OLD_PACKAGE}-"):
        return naming.PACKAGE + value[len(OLD_PACKAGE):]
    return value


def old_name(value: str) -> str | None:
    """Return the pre-rename spelling of a stored object name, or ``None`` when it has none.

    The inverse of ``new_name``: a resumed run reads names an earlier pass already rewrote, while the
    Docker objects behind them still carry the old spelling.
    """
    if value == naming.PACKAGE:
        return OLD_PACKAGE
    if value.startswith(naming.PREFIX):
        return OLD_PREFIX + value[len(naming.PREFIX):]
    if value.startswith(f"{naming.PACKAGE}-"):
        return OLD_PACKAGE + value[len(naming.PACKAGE):]
    return None


def _old_app(project: str) -> str | None:
    """Return the app id of an old Compose project, or ``None`` when it is not one."""
    if not project.startswith(OLD_PREFIX):
        return None
    app = project[len(OLD_PREFIX):]
    return app if _APP_RE.fullmatch(app) else None


def _resolves(host: str) -> bool:
    """Return True when the host name resolves here; the panel rewrite requires it."""
    try:
        socket.getaddrinfo(host, None)
    except OSError:
        return False
    return True


# ---------------------------------------------------------------- journal


@dataclass
class Journal:
    """The durable per-step state of one host migration."""

    path: Path
    data: dict[str, Any]

    @classmethod
    def load(cls, path: Path) -> Journal | None:
        """Read and validate the journal; refuse an unknown schema or a release from the future."""
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise HostMigrationError(f"cannot read {path} ({type(exc).__name__})") from None
        try:
            data = json.loads(raw)
        except ValueError:
            raise HostMigrationError(f"{path} is not valid JSON") from None
        if not isinstance(data, dict) or data.get("schema") != JOURNAL_SCHEMA:
            raise HostMigrationError(
                f"{path} was written by another release (schema "
                f"{data.get('schema') if isinstance(data, dict) else '?'}); inspect it before starting"
            )
        recorded = str(data.get("release") or "")
        if recorded and _version_tuple(recorded) > _version_tuple(_RELEASE):
            raise HostMigrationError(
                f"{path} was written by {recorded}, newer than {_RELEASE}; upgrade this host instead"
            )
        steps = data.get("steps")
        if not isinstance(steps, dict):
            raise HostMigrationError(f"{path} has no steps")
        for step in steps.values():
            if not isinstance(step, dict) or step.get("state") not in _STATES:
                raise HostMigrationError(f"{path} has an unknown step state")
        return cls(path, data)

    def save(self) -> None:
        """Write the journal atomically."""
        self.data["updated"] = _now()
        ensure_dir(self.path.parent)
        atomic_write(self.path, json.dumps(self.data, indent=2, sort_keys=True).encode("utf-8"), 0o600)

    def done(self, step_id: str) -> bool:
        """Return True when the step already finished."""
        step = self.data["steps"].get(step_id)
        return isinstance(step, dict) and step.get("state") == "done"

    def set(self, step_id: str, state: str, detail: str = "", error: str | None = None) -> None:
        """Record one step state and write the journal."""
        if state not in _STATES:
            raise ValueError(f"unknown step state {state!r}")
        self.data["steps"][step_id] = {
            "state": state,
            "detail": detail,
            "error": error,
            "at": _now(),
        }
        self.save()

    def merge(self, plan: Plan) -> None:
        """Add new plan actions, keep finished steps, and drop steps the plan no longer holds."""
        wanted = {action.id for action in plan.actions}
        for stale in [step_id for step_id in self.data["steps"]
                      if step_id != "verify" and step_id not in wanted]:  # fmt: skip
            del self.data["steps"][stale]
        for action in plan.actions:
            current = self.data["steps"].get(action.id)
            if current is None:
                self.data["steps"][action.id] = {
                    "state": "blocked" if action.blocked else "pending",
                    "detail": action.detail,
                    "error": action.blocked,
                    "at": _now(),
                }
            elif current.get("state") != "done":
                current.update(
                    state="blocked" if action.blocked else "pending",
                    detail=action.detail,
                    error=action.blocked,
                    at=_now(),
                )
        self.save()

    def remove(self) -> None:
        """Delete the journal after verification."""
        try:
            self.path.unlink()
        except FileNotFoundError:
            return


def journal_path(paths: StatePaths) -> Path:
    """Return the host-migration journal path (distinct from the file-migration journal)."""
    return paths.root / "migration" / JOURNAL_NAME


def migration_pending(paths: StatePaths) -> bool:
    """Return True while the journal records unfinished work; network owners stay out of the way."""
    try:
        journal = Journal.load(journal_path(paths))
    except HostMigrationError:
        return True
    if journal is None:
        return False
    return any(step.get("state") != "done" for step in journal.data["steps"].values())


def _state_journal_pending(paths: StatePaths) -> bool:
    """Return True when the file rename left a pending journal (read-only, never written here)."""
    path = paths.root / "migration" / _STATE_JOURNAL
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(doc, dict) and doc.get("state") == "pending"


# ---------------------------------------------------------------- planner


def plan_host(
    docker: Any,
    paths: StatePaths,
    settings: Settings,
    db: Database | Any | None = None,
    *,
    bin_dir: Path | None = None,
    resolve: Callable[[str], bool] | None = None,
) -> Plan:
    """Inspect the host and return the ordered actions; nothing is written."""
    resolve = _resolves if resolve is None else resolve
    actions: list[Action] = []
    actions.extend(_state_actions(paths))
    live = _live_projects(docker)
    projects: dict[str, str] = {}
    for project in live:
        app = _old_app(project)
        if app is not None:
            projects[app] = project
    installed = _installed(db)
    deployable = _deployable(db)
    unfinished = migration_pending(paths)
    nets = _network_actions(docker, settings, db, projects, installed, unfinished)
    # Deriving deploys from the stored app state is only right while a rename is actually under way;
    # on an already-renamed host a missing project is somebody else's problem (startup reconcile),
    # and planning it here would block the stack reconcile at every start.
    resume = bool(projects) or unfinished or any(a.kind == KIND_NETREMOVE for a in nets)
    actions.extend(_unfinished_updates(_app_actions(projects, live, installed, deployable, resume), docker, paths, db))
    actions.extend(nets)
    actions.extend(_setting_actions(settings, db, resolve))
    actions.extend(_file_actions(paths, projects))
    actions.extend(_path_actions(bin_dir))
    actions.extend(_operator_actions(paths))
    if actions:
        actions.append(Action(KIND_EDGE, "edge", "re-render Traefik and apply it"))
        actions.append(Action(KIND_LINKS, "links", "re-sync every link"))
        actions.append(Action(KIND_DNS, "dns", "rewrite DNS owner comments through the reconcile job"))
    actions.sort(key=lambda a: (_ORDER[a.kind], a.key))
    return Plan(tuple(actions))


def _state_actions(paths: StatePaths) -> list[Action]:
    root = paths.root
    try:
        names = [p.name for p in root.glob("*.db") if not p.name.endswith(".pre-hull.db")]
    except OSError:
        names = []
    new, old = naming.DB_FILE in names, naming.OLD_DB_FILE in names
    out: list[Action] = []
    if new and old:
        out.append(Action(KIND_STATE, "databases", f"both {naming.DB_FILE} and {naming.OLD_DB_FILE} exist",
                          "two databases: refusing to pick one"))
    unknown = sorted(n for n in names if n not in (naming.DB_FILE, naming.OLD_DB_FILE))
    if unknown:
        out.append(Action(KIND_STATE, "unknown", ", ".join(unknown),
                          "unrecognised database files beside the manager database"))
    if _state_journal_pending(paths):
        out.append(Action(KIND_STATE, "file-journal", "the stored-file rename is still pending",
                          "the stored-file rename did not finish; start the manager once to complete it"))
    return out


def _live_projects(docker: Any) -> set[str]:
    """Return the name of every Compose project on the daemon, old or current."""
    return {info.name for info in docker.compose_ls()}


def _installed(db: Database | Any | None) -> set[str] | None:
    if db is None:
        return None
    try:
        rows = db.connection().execute("SELECT id FROM apps WHERE installed = 1").fetchall()
    except sqlite3.Error:
        return None
    return {row[0] for row in rows}


def _deployable(db: Database | Any | None) -> set[str] | None:
    """Return the installed apps recorded as running; ``None`` when the database cannot be read."""
    if db is None:
        return None
    try:
        rows = db.connection().execute(
            "SELECT id FROM apps WHERE installed = 1 AND desired_state = 'running'"
        ).fetchall()
    except sqlite3.Error:
        return None
    return {row[0] for row in rows}


def _app_actions(projects: Mapping[str, str], live: set[str], installed: set[str] | None,
                 deployable: set[str] | None, resume: bool) -> list[Action]:  # fmt: skip
    out: list[Action] = []
    for project in sorted(projects.values()):
        # Every old container stops before any old network is removed.
        out.append(Action(KIND_REMOVE, f"project:{project}", f"stop and remove the {project} containers"))
    if not resume:
        return out
    if deployable is None or installed is None:
        # What has to run again is unknown; an earlier pass may already have removed the old
        # project whose app is now down, so every app it touched is retried or reported.
        for app in sorted(projects):
            out.append(Action(KIND_APP, app, f"deploy {naming.project(app)}",
                              "the app list could not be read"))
        return out
    for app in sorted(installed):
        project = naming.project(app)
        if project in live:
            continue  # an earlier pass already deployed it onto the new networks
        if app not in deployable:
            continue  # recorded as stopped: the project stays down, like every other stop
        kind = KIND_VPN if app == "vpn" else KIND_APP
        out.append(Action(kind, app, f"deploy {project} onto the new networks, wait healthy"))
        out.append(Action(KIND_DOCKERAPI, app, f"remove the old {OLD_PREFIX}{app}-{naming.DOCKERAPI_KEY} volume"))
    return out


def _unfinished_updates(actions: list[Action], docker: Any, paths: StatePaths, db: Any) -> list[Action]:
    """Block the deploy of an app whose last update or rollback did not finish.

    The pass would start the recorded version on data another version may have changed. One blocked action keeps the
    whole pass from starting, so no app is removed from its old project before this one is in order.
    """
    from stackhull.updates import apply  # updates imports the lifecycle, which imports this module

    def why(app: str) -> str | None:
        try:
            return apply.interrupted_refusal(SimpleNamespace(db=db, paths=paths, docker=docker), app)
        except sqlite3.Error:  # an older or read-only database: the pass itself decides under the real one
            return None

    return [replace(a, blocked=a.blocked or why(a.key)) if a.kind in (KIND_APP, KIND_VPN) and db is not None else a
            for a in actions]


def _network_actions(docker: Any, settings: Settings, db: Database | Any | None,
                     projects: Mapping[str, str], installed: set[str] | None,
                     unfinished: bool) -> list[Action]:  # fmt: skip
    # Candidate names come from the stored values and from what an earlier pass already rewrote:
    # the settings rewrite replaces ``cs-*`` rows with ``hull-*`` while the networks themselves keep
    # the old spelling until this action runs, so both spellings are inspected. Only names that
    # carry the old tag are candidates; a current or custom name is never removed.
    names: set[str] = {OLD_PACKAGE}
    rows: Iterable[Any] = ()
    if db is not None:
        try:
            rows = db.connection().execute("SELECT stack, network FROM stack_networks").fetchall()
        except sqlite3.Error:
            rows = ()
    values = [settings.network.name, *(row[1] for row in rows), *projects.values()]
    apps = set(projects) | set(installed or ())
    values.extend(f"{OLD_PREFIX}{app}" for app in apps)
    values.extend(f"{OLD_PREFIX}{app}-vpn" for app in apps)  # per-app sidecar networks of an older layout
    for value in values:
        if _has_old_token(value):
            names.add(value)
        previous = old_name(value)
        if previous is not None:
            names.add(previous)
    out: list[Action] = []
    existing: list[str] = []
    foreign: list[str] = []
    for name in sorted(names):
        info = docker.network_inspect(name)
        if info is None:
            continue
        existing.append(name)
        labels = {str(k): str(v) for k, v in (info.get("Labels") or {}).items()}
        if managed_labels(labels):
            out.append(Action(KIND_NETREMOVE, name, f"remove the old network {name}"))
        elif labels.get(PROJECT_LABEL) == OLD_PACKAGE:
            # The adopted v1 network carries no StackHull label; its Compose project label still
            # proves it belongs to the predecessor this release replaces.
            out.append(Action(KIND_NETREMOVE, name, f"remove the old v1 network {name}"))
        else:
            foreign.append(name)
            out.append(Action(KIND_REPORT, f"net:{name}",
                              f"{name} names the old tag but is not managed by this install; left unchanged"))
    # The new network carries the same subnets, so it is only created once every old one is gone.
    # An unfinished journal keeps the creation in the plan even after the old networks are gone: a
    # pass that died between the last removal and the creation would otherwise resume with no
    # network for every compose render to attach to, and nothing else recreates it unattended.
    stored = settings.network.name
    target = naming.PACKAGE if stored == OLD_PACKAGE else stored
    if (existing or projects or unfinished) and docker.network_inspect(target) is None:
        blocked = None
        if foreign:
            blocked = (f"the old network {', '.join(foreign)} is not managed by this install; "
                       "remove it by hand before the new network can use its address space")
        out.append(Action(KIND_NETWORK, target, f"create the {target} network", blocked))
    return out


def _json_has_old(raw: str) -> bool:
    try:
        return _has_old_value(json.loads(raw))
    except ValueError:
        return False


def _has_old_value(value: Any) -> bool:
    if isinstance(value, str):
        return _has_old_token(value)
    if isinstance(value, Mapping):
        return any(_has_old_value(k) or _has_old_value(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(_has_old_value(v) for v in value)
    return False


def _setting_actions(settings: Settings, db: Database | Any | None,
                     resolve: Callable[[str], bool]) -> list[Action]:  # fmt: skip
    out: list[Action] = []
    name = settings.network.name
    if name == OLD_PACKAGE:
        out.append(Action(KIND_SETTING, "network.name", f"store {naming.PACKAGE} instead of {name}"))
    elif _has_old_token(name):
        out.append(Action(KIND_SETTING, "network.name", f"the stored network name is {name}",
                          "a custom network name carries the old tag; choose the new name by hand"))
    panel = settings.edge.panel_host
    # Both pre-rename defaults are migrated: the 1.x value and the v1 adoption value.
    if panel in (naming.OLD_TAG, OLD_PACKAGE):
        if resolve(naming.PANEL_HOST_DEFAULT):
            out.append(Action(KIND_PANEL, "panel_host", f"store {naming.PANEL_HOST_DEFAULT} instead of {panel}"))
        else:
            out.append(Action(KIND_REPORT, "panel_host",
                              f"the panel host stays {panel}: {naming.PANEL_HOST_DEFAULT} does not resolve yet"))
    elif _has_old_token(panel):
        out.append(Action(KIND_PANEL, "panel_host", f"the stored panel host is {panel}",
                          "a custom panel host carries the old tag; choose the new name by hand"))
    if db is None:
        return out
    try:
        links = db.connection().execute("SELECT id, managed_refs_json FROM links").fetchall()
        notify = db.connection().execute("SELECT id, config_json FROM notify_channels").fetchall()
        stacks = db.connection().execute("SELECT stack, network FROM stack_networks").fetchall()
    except sqlite3.Error:
        return out
    if any(row[1] == OLD_PACKAGE or row[1].startswith(OLD_PREFIX) for row in stacks):
        out.append(Action(KIND_SETTING, "stack_networks", "rewrite the stored stack network names"))
    for row in links:
        if _json_has_old(row[1]):
            out.append(Action(KIND_SETTING, f"links.{row[0]}", "rewrite the link's managed references"))
    for row in notify:
        if _json_has_old(row[1]):
            out.append(Action(KIND_SETTING, f"notify.{row[0]}", "rewrite the channel's stored names"))
    return out


def _file_actions(paths: StatePaths, projects: Mapping[str, str]) -> list[Action]:
    from stackhull.links import observe as obs

    root = paths.stacks
    out: list[Action] = []
    qbit = root / "qbittorrent" / "files" / "webhooks.env"
    try:
        if qbit.is_file() and f"{naming.OLD_ENV_PREFIX}SINK_" in qbit.read_text(encoding="utf-8", errors="replace"):
            out.append(Action(KIND_QBIT, "webhooks.env", f"rename the sink variables in {qbit}"))
    except OSError:
        pass
    files = [
        ("grafana", f"dashboards/{naming.OLD_TAG}.yml"),
        ("grafana", f"dashboards/{naming.OLD_TAG}/{naming.OLD_TAG}-overview.json"),
        ("prometheus", obs.retired_path(obs.scrape_file(naming.SCRAPE_JOB))),
        ("prometheus", obs.retired_path(obs.cred_file(naming.SCRAPE_JOB))),
    ]
    for app, old in files:
        path = root / app / "files" / old
        if path.is_file() or path.is_symlink():
            out.append(Action(KIND_FILE, f"{app}:{old}", f"remove the old file {path}"))
    if "grafana" in projects:
        out.append(Action(KIND_GRAFANA, f"dashboard:{naming.OLD_TAG}-overview",
                          "delete the pre-rename overview dashboard through Grafana's API"))
    return out


def _bin_dir(bin_dir: Path | None) -> Path:
    if bin_dir is not None:
        return bin_dir
    root = os.environ.get(naming.env("INSTALL_ROOT"), "")
    return Path(root + "/usr/local/bin")


def _path_actions(bin_dir: Path | None) -> list[Action]:
    """Plan PATH-link work only for links this install owns, exactly as the repair touches them.

    A foreign file or link at one of the names is left alone by the executor, so it never plans
    an action; otherwise a host with such a command would report a plan forever and the
    migration job would run again at every start with nothing to do.
    """
    base = _bin_dir(bin_dir)
    root = os.environ.get(naming.env("INSTALL_ROOT"), "")
    target = root + naming.INSTALL_TARGET
    from stackhull.core import cli_link

    ours = {root + t for t in cli_link.TARGETS}
    old_present = [base / name for name in (naming.OLD_TAG, OLD_PACKAGE) if _link_target(base / name) in ours]
    stale = []
    missing = []
    for name in (naming.CLI, naming.LONG_CLI):
        link = base / name
        held = _link_target(link)
        if held in ours and held != target:
            stale.append(link)
        elif held is None and not link.exists():
            missing.append(link)
    out = [Action(KIND_PATH, link.name, f"remove the old command link {link}") for link in old_present]
    if Path(target).is_file():  # the repair only creates links when the entry point it names exists
        out += [Action(KIND_PATH, link.name, f"point {link} at {naming.INSTALL_TARGET}") for link in stale + missing]
    return out


def _link_target(path: Path) -> str | None:
    """Return what ``path`` is a symlink to, or ``None`` when it is not one (or cannot be read)."""
    try:
        return os.readlink(path) if path.is_symlink() else None
    except OSError:
        return None



def _operator_actions(paths: StatePaths) -> list[Action]:
    """Report operator-owned files that name the old tag; never edit them."""
    out: list[Action] = []
    roots = [paths.packs]
    for base in roots:
        if not base.is_dir():
            continue
        seen = 0
        for path in sorted(base.rglob("*")):
            if seen >= _SCAN_FILES:
                break
            if not path.is_file() or path.is_symlink():
                continue
            seen += 1
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")[:_SCAN_LIMIT]
            except OSError:
                continue
            if naming.OLD_ENV_PREFIX in text or OLD_PACKAGE in text:
                out.append(Action(KIND_REPORT, str(path), f"{path} names the old tag; left unchanged"))
    for base in (paths.stacks,):
        if not base.is_dir():
            continue
        for path in sorted(base.glob("*/files/*override*")):
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")[:_SCAN_LIMIT]
            except OSError:
                continue
            if naming.OLD_ENV_PREFIX in text or OLD_PACKAGE in text:
                out.append(Action(KIND_REPORT, str(path), f"{path} names the old tag; left unchanged"))
    return out


# ---------------------------------------------------------------- executor


class LiveOps:
    """The operations ``execute`` runs against a real runtime."""

    def __init__(self, rt: Any, ctx: Any) -> None:
        self.rt = rt
        self.ctx = ctx

    def run(self, action: Action) -> None:
        """Run one action."""
        handler = getattr(self, f"_do_{action.kind}", None)
        if handler is None:
            raise HostMigrationError(f"no handler for {action.id}")
        handler(action)

    def verify(self, plan: Plan, baseline: Mapping[str, int]) -> list[str]:
        """Return every verification failure; an empty list means the migration is complete."""
        rt = self.rt
        problems: list[str] = []
        root = rt.paths.root
        try:
            dbs = sorted(p.name for p in root.glob("*.db") if not p.name.endswith(".pre-hull.db"))
        except OSError:
            dbs = []
        if dbs != [naming.DB_FILE]:
            problems.append(f"databases are {dbs or 'missing'}, expected only {naming.DB_FILE}")
        # Rows may legitimately be added (a redeploy records a deployment, a sync may add a link);
        # losing rows is what the rename must never do.
        counts = _table_counts(rt.db)
        for table, before in baseline.items():
            if counts.get(table, 0) < before:
                problems.append(f"the migration lost rows in {table} ({before} -> {counts.get(table, 0)})")
        containers = rt.docker.list_containers({MANAGED_LABEL: "true"}, all=True)
        old = sorted(c.name for c in containers
                     if (c.labels.get(PROJECT_LABEL) or "").startswith(OLD_PREFIX))  # fmt: skip
        if old:
            problems.append("old containers remain: " + ", ".join(old))
        for action in plan.actions:
            if action.kind == KIND_NETREMOVE and rt.docker.network_inspect(action.key) is not None:
                problems.append(f"old network {action.key} remains")
        from stackhull.lifecycle import records

        for app in records.installed_apps(rt.db):
            if not records.wants_running(rt.db, app):
                continue
            project = naming.project(app)
            if not any(c.labels.get(PROJECT_LABEL) == project for c in containers):
                problems.append(f"{app} has no running container under {project}")
        return problems

    def _do_state(self, action: Action) -> None:
        raise HostMigrationBlocked(action.blocked or action.detail)

    def _do_setting(self, action: Action) -> None:
        key = action.key
        if key == "network.name":
            self.rt.store.update("network", {"name": naming.PACKAGE}, actor="system")
        elif key == "stack_networks":
            _rewrite_stack_networks(self.rt.db)
        elif key.startswith("links."):
            _rewrite_json(self.rt.db, "links", "managed_refs_json", key.split(".", 1)[1])
        elif key.startswith("notify."):
            _rewrite_json(self.rt.db, "notify_channels", "config_json", key.split(".", 1)[1])

    def _do_network(self, action: Action) -> None:
        from stackhull.net import network

        try:
            network.ensure_network(self.rt.settings, self.rt.docker, paths=self.rt.paths)
        except DockerError as exc:
            raise HostMigrationError(
                f"the {action.key} network could not be created ({exc}); "
                "an old network with the same subnet is probably still present"
            ) from None

    def _do_remove(self, action: Action) -> None:
        project = action.key.partition(":")[2]
        self._remove_project_name(project)

    def _do_netremove(self, action: Action) -> None:
        name = action.key
        docker = self.rt.docker
        try:
            docker.network_remove(name)
        except UnmanagedRefused:
            # The adopted v1 network has no StackHull label; its Compose project label is the
            # ownership proof the v1 helper checks, and the rename replaces it either way.
            try:
                docker.v1_network_remove(name)
            except UnmanagedRefused:
                raise HostMigrationError(
                    f"old network {name} is not managed by this install; remove it by hand"
                ) from None
            except DockerError as exc:
                raise HostMigrationError(f"old network {name} could not be removed ({exc})") from None
        except DockerError as exc:
            if docker.network_inspect(name) is not None:
                raise HostMigrationError(f"old network {name} could not be removed ({exc})") from None

    def _do_vpn(self, action: Action) -> None:
        self._redeploy(action.key)

    def _do_app(self, action: Action) -> None:
        self._redeploy(action.key)

    def _redeploy(self, app: str) -> None:
        from stackhull.lifecycle import redeploy

        # The job registers no locks, so the body takes what a recreate needs: ``reapply`` asserts
        # ``app:<id>`` and a shared-VPN member needs the tunnel's set. Taken before the old project
        # is removed so no other job can start the app underneath.
        with self.ctx.locked(*_redeploy_locks(app, self.rt)):
            self._remove_project(app)
            redeploy.redeploy_app(self.ctx, app, force_recreate=True)

    def _do_dockerapi(self, action: Action) -> None:
        old = f"{OLD_PREFIX}{action.key}-{naming.DOCKERAPI_KEY}"
        try:
            self.rt.docker.volume_remove(old)
        except DockerError as exc:
            # The volume name embeds the socket-proxy suffix; log the app instead.
            log.info("old socket-proxy volume for %s was not removed (%s)", action.key, exc)

    def _do_file(self, action: Action) -> None:
        app, _, rel = action.key.partition(":")
        path = self.rt.paths.stacks / app / "files" / rel
        try:
            path.unlink()
        except FileNotFoundError:
            pass

    def _do_edge(self, action: Action) -> None:
        from stackhull.lifecycle import edge

        # The job registers no locks, and the recreate of Traefik inside apply_edge asserts the
        # same set an edge apply takes: a missing ``app:traefik`` raised LockNotHeld mid-pass.
        with self.ctx.locked("network", "edge", f"app:{edge.TRAEFIK}"):
            edge.apply_edge(self.ctx)

    def _do_links(self, action: Action) -> None:
        from stackhull.links import reconcile

        reconcile.sync(self.ctx, {})

    def _do_grafana(self, action: Action) -> None:
        """Delete the pre-rename overview dashboard; removing its file never deletes it from Grafana."""
        from stackhull.lifecycle import hookctx

        uid = action.key.split(":", 1)[1]
        try:
            hook = hookctx.build_context(self.ctx, "grafana", mode="migrate")
            password = hook.secrets.get("admin_password").reveal()
        except Exception as exc:
            raise HostMigrationError(f"grafana was not reachable: {type(exc).__name__}") from None
        token = base64.b64encode(f"admin:{password}".encode()).decode()
        response = hook.http.request(
            "DELETE", f"/api/dashboards/uid/{uid}",
            headers={"Authorization": f"Basic {token}"},
        )  # fmt: skip
        if response.status not in (200, 404):
            raise HostMigrationError(f"grafana dashboard {uid}: HTTP {response.status}")

    def _do_path(self, action: Action) -> None:
        _repair_links()

    def _do_dns(self, action: Action) -> None:
        self.rt.runner.submit("dns.reconcile", {"source": "migration"}, actor="system")

    def _do_panel(self, action: Action) -> None:
        self.rt.store.update("edge", {"panel_host": naming.PANEL_HOST_DEFAULT}, actor="system")

    def _do_qbittorrent(self, action: Action) -> None:
        _rewrite_sink_env(self.rt.paths.stacks / "qbittorrent" / "files" / "webhooks.env")

    def _do_report(self, action: Action) -> None:
        self.ctx.log(action.detail)

    def _remove_project(self, app: str) -> None:
        self._remove_project_name(f"{OLD_PREFIX}{app}")

    def _remove_project_name(self, project: str) -> None:
        containers = self.rt.docker.list_containers({PROJECT_LABEL: project}, all=True)
        for container in containers:
            try:
                self.rt.docker.stop_container(container.name)
            except UnmanagedRefused:
                raise HostMigrationError(
                    f"the {project} containers are not managed by this install; remove the project by hand"
                ) from None
            except DockerError as exc:
                log.info("old container %s did not stop (%s)", container.name, exc)
            try:
                self.rt.docker.remove_container(container.name, force=True)
            except UnmanagedRefused:
                raise HostMigrationError(
                    f"the {project} containers are not managed by this install; remove the project by hand"
                ) from None
            except DockerError as exc:
                log.info("old container %s was not removed (%s)", container.name, exc)


def _redeploy_locks(app: str, rt: Any) -> list[str]:
    """Return the locks one app's recreate needs: ``network`` before the app, plus any VPN peers."""
    from stackhull.lifecycle import shared_vpn

    return ["network", f"app:{app}", *shared_vpn.lock_names(rt, [app])]


def _table_counts(db: Any) -> dict[str, int]:
    """Return row counts of the tables the rename reads and rewrites; none may shrink."""
    tables = ("apps", "deployments", "links", "stack_networks", "notify_channels")
    out: dict[str, int] = {}
    for table in tables:
        try:
            row = db.connection().execute(f"SELECT COUNT(*) FROM {table}").fetchone()  # nosec B608 - names come from the fixed tuple above
        except sqlite3.Error:
            continue
        out[table] = int(row[0]) if row else 0
    return out


def _rewrite_stack_networks(db: Any) -> None:
    rows = db.connection().execute("SELECT stack, network FROM stack_networks").fetchall()
    with db.transaction() as conn:
        for row in rows:
            old, new = row[1], new_name(row[1])
            if new == old:
                continue
            conn.execute("UPDATE stack_networks SET network = ? WHERE stack = ?", (new, row[0]))
            conn.execute("UPDATE net_segmentation SET network = ? WHERE network = ?", (new, old))


def _rename_values(value: Any) -> Any:
    if isinstance(value, str):
        return new_name(value)
    if isinstance(value, list):
        return [_rename_values(v) for v in value]
    if isinstance(value, dict):
        return {(_rename_values(k) if isinstance(k, str) else k): _rename_values(v) for k, v in value.items()}
    return value


def _rewrite_json(db: Any, table: str, column: str, row_id: str) -> None:
    row = db.connection().execute(
        f"SELECT {column} FROM {table} WHERE id = ?", (row_id,)  # nosec B608 - table/column from fixed callers
    ).fetchone()
    if row is None:
        return
    try:
        data = json.loads(row[0])
    except ValueError:
        return
    changed = _rename_values(data)
    if changed == data:
        return
    with db.transaction() as conn:
        if table == "links":
            conn.execute("UPDATE links SET managed_refs_json = ? WHERE id = ?", (json.dumps(changed), row_id))
        else:
            conn.execute("UPDATE notify_channels SET config_json = ? WHERE id = ?", (json.dumps(changed), row_id))


def _rewrite_sink_env(path: Path) -> None:
    """Rename ``CS_SINK_<id>_KEY`` to ``HULL_SINK_<id>_KEY`` and keep every value verbatim.

    The file's mode and ownership are kept: the app reads it as its own group, and a rewrite
    that narrowed it to the root default would break that read.
    """
    text = path.read_text(encoding="utf-8")
    old = f"{naming.OLD_ENV_PREFIX}SINK_"
    new = f"{naming.ENV_PREFIX}SINK_"
    lines = [new + line[len(old):] if line.startswith(old) else line for line in text.splitlines()]
    st = path.stat()
    atomic_write(
        path,
        ("\n".join(lines) + ("\n" if text.endswith("\n") else "")).encode("utf-8"),
        st.st_mode & 0o7777,
        owner=(st.st_uid, st.st_gid),
    )


def _repair_links() -> None:
    from stackhull.core import cli_link

    root = os.environ.get(naming.env("INSTALL_ROOT"), "")
    base = Path(root + "/usr/local/bin")
    target = root + naming.INSTALL_TARGET
    ours = {root + t for t in cli_link.TARGETS}
    for name in (naming.OLD_TAG, OLD_PACKAGE):
        link = base / name
        # A link this install made to one of its own entry points; a foreign command of the same
        # name stays, like everywhere else links are touched.
        if _link_target(link) in ours:
            link.unlink()
    ready = Path(target).is_file()
    for name in (naming.CLI, naming.LONG_CLI):
        link = base / name
        held = _link_target(link)
        if held == target:
            continue  # already the current entry point
        if held is None and link.exists():
            continue  # a foreign file keeps the name; doctor's install.cli_link reports it
        if held is not None and held not in ours:
            continue  # a foreign link keeps the name; doctor's install.cli_link reports it
        # Ours at an earlier entry point, or nothing here: replace or create only when ready.
        # A broken install keeps a working old link rather than trading it for nothing.
        if not ready:
            continue
        if held is not None:
            link.unlink()
        os.symlink(target, link)
    if ready:  # repointing while the entry point is missing would trade a working link for a dangling one
        cli_link.repoint_links()


def execute(rt: Any, *, plan: Plan | None = None, ops: Any | None = None, ctx: Any | None = None,
            paths: StatePaths | None = None) -> Plan:  # fmt: skip
    """Plan (unless given) and run the migration under its journal; returns the plan that ran."""
    paths = rt.paths if paths is None else paths
    plan = plan_host(rt.docker, paths, rt.settings, rt.db) if plan is None else plan
    path = journal_path(paths)
    journal = Journal.load(path)
    ops = LiveOps(rt, ctx) if ops is None else ops
    if not plan.actions:
        if journal is None:
            return plan
        # No old object is left, but an earlier pass journalled work it never verified. The host
        # may have finished anyway (an app redeployed by hand); verification decides, so a
        # journal that reports an unfinished migration is never dropped unproven.
        recorded = journal.data.get("row_counts") or _table_counts(rt.db)
        problems = ops.verify(plan, recorded)
        if problems:
            journal.set("verify", "blocked", "verification", "; ".join(problems))
            raise HostMigrationError("verification failed: " + "; ".join(problems))
        journal.remove()
        return plan
    baseline = _table_counts(rt.db)
    if journal is None:
        journal = Journal(path, {
            "schema": JOURNAL_SCHEMA, "release": _RELEASE, "created": _now(),
            "steps": {}, "row_counts": baseline,
        })  # fmt: skip
    journal.merge(plan)
    if plan.blocked:
        reasons = "; ".join(f"{a.id}: {a.blocked}" for a in plan.blocked)
        raise HostMigrationBlocked(reasons)
    if not plan.known:
        raise HostMigrationError("the plan contains an action this release does not know")
    for action in plan.pending:
        if journal.done(action.id):
            continue
        try:
            ops.run(action)
        except Exception as exc:
            journal.set(action.id, "blocked", action.detail, str(exc))
            raise
        journal.set(action.id, "done", action.detail)
    recorded = journal.data.get("row_counts") or baseline
    problems = ops.verify(plan, recorded)
    if problems:
        journal.set("verify", "blocked", "verification", "; ".join(problems))
        raise HostMigrationError("verification failed: " + "; ".join(problems))
    journal.set("verify", "done", "verified")
    journal.remove()
    return plan


# ---------------------------------------------------------------- wiring


KIND = "migration.host_rename"


def start_host_migration(rt: Any) -> bool:
    """Queue the migration at startup when old objects exist; the cheap path writes nothing.

    Returns True when a pass is queued or already running: the caller then holds back the
    remaining startup hooks, which would start work the pass recreates networks under.
    """
    plan = plan_host(rt.docker, rt.paths, rt.settings, rt.db)
    path = journal_path(rt.paths)
    journal = Journal.load(path)
    unfinished = journal is not None and any(
        step.get("state") != "done" for step in journal.data["steps"].values()
    )
    if not plan.actions:
        if not unfinished:
            if journal is not None:  # nothing left to rename: an older journal is stale
                journal.remove()
            return False
        # The journal reports work the current host no longer shows. The job verifies before the
        # journal is dropped, so an app left down by an interrupted pass still surfaces.
        return _queue(rt)
    _open_journal(rt, plan)  # the pending marker exists before any other job can see the queue empty
    if plan.blocked:
        reasons = "; ".join(f"{a.id}: {a.blocked}" for a in plan.blocked)
        log.warning("host rename needs a decision: %s", reasons)
        return False
    return _queue(rt)


def _open_journal(rt: Any, plan: Plan) -> Journal:
    """Load or create the journal and merge the plan; the journal is what ``migration_pending`` reads."""
    path = journal_path(rt.paths)
    journal = Journal.load(path) or Journal(path, {
        "schema": JOURNAL_SCHEMA, "release": _RELEASE, "created": _now(),
        "steps": {}, "row_counts": _table_counts(rt.db),
    })  # fmt: skip
    journal.merge(plan)
    return journal


def _queue(rt: Any) -> bool:
    """Queue the pass for the worker pool; startup itself must stay short.

    An inline pass holds application startup for as long as the rename takes (tens of minutes on
    a real host), and the self-update health gate (``HEALTH_WAIT``) gives the new version about
    two minutes to turn healthy: run inline, every update off a pre-rename release rolled back.
    The queued job takes its locks per step (``_redeploy_locks``, the edge set); the startup hooks
    that would start more work are deferred to the end of the pass, and the network and link jobs
    that would race it stand down while ``migration_pending`` reports the journal.
    """
    from stackhull.core.jobs import JobConflict

    try:
        rt.runner.submit(KIND, {"source": "startup"}, actor="system")
        return True
    except JobConflict as exc:  # a pass is already queued or running: later work must wait for it too
        log.info("the host rename is already queued: %s", exc)
        return True
    except Exception as exc:  # a broken runner must not fail the start; the journal retries next boot
        log.warning("the host rename could not be queued: %s", exc)
        return False


_DEFERRED: list[Callable[[Any], None]] = []


def defer_startup(hooks: Iterable[Callable[[Any], None]]) -> None:
    """Hold the remaining startup hooks for the queued pass; ``_run_deferred`` runs them when it ends.

    Register the hooks in the same breath as the submit: a verify-only pass can finish at once and
    drain this list, so a deferral made after ``_queue`` returned could be drained by nobody.
    """
    _DEFERRED.extend(hooks)


def undefer_startup(hooks: Iterable[Callable[[Any], None]]) -> None:
    """Take a deferral back: no pass was queued, so the hooks run in the startup loop after all."""
    taken = {id(hook) for hook in hooks}
    _DEFERRED[:] = [hook for hook in _DEFERRED if id(hook) not in taken]


def _run_deferred(rt: Any) -> None:
    """Run the startup hooks held back for the queued pass, in their original order."""
    while _DEFERRED:
        hook = _DEFERRED.pop(0)
        try:
            hook(rt)
        except Exception:
            log.exception("a startup hook deferred behind the host rename failed: %s",
                          getattr(hook, "__name__", hook))  # fmt: skip


def _job(ctx: Any, params: dict[str, Any]) -> None:
    try:
        execute(ctx.runtime, ctx=ctx)
        ctx.log("host rename complete")
    finally:  # a failed or blocked pass still hands the host back to the hooks that waited for it
        _run_deferred(ctx.runtime)


def register_kind() -> None:
    """Register the migration job; the body takes its locks per step (locks are not re-entrant)."""
    from stackhull.core.jobs import register_kind as _register

    _register(KIND, _job, locks=lambda params, rt: [], single_flight=True)


def read_stored_settings(root: Path) -> Settings:
    """Load settings read-only from either database name; missing rows mean defaults (dry run)."""
    from stackhull.core import state_migration
    from stackhull.core.settings import GROUPS

    values = {name: model() for name, model in GROUPS.items()}
    path = state_migration.existing_db(root)
    if path.is_file():
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        except sqlite3.Error:
            conn = None
        if conn is not None:
            try:
                for name, model in GROUPS.items():
                    row = conn.execute("SELECT value_json FROM settings WHERE key = ?", (name,)).fetchone()
                    if row is not None:
                        values[name] = model.model_validate_json(row[0])
            except (sqlite3.Error, ValueError):
                pass
            finally:
                conn.close()
    return Settings(**values)


def read_stored_db(root: Path) -> Any | None:
    """Open either database read-only for the planner; ``None`` when it cannot be read."""
    from stackhull.core import state_migration

    path = state_migration.existing_db(root)
    if not path.is_file():
        return None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    return _ReadOnly(conn)


class _ReadOnly:
    """A connection wrapper exposing only ``connection()`` so the planner stays read-only."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def connection(self) -> sqlite3.Connection:
        """Return the read-only connection."""
        return self._conn

    def close(self) -> None:
        """Close the connection."""
        self._conn.close()


CHECK = "migration.host_rename"


def check_host_migration(ctx: Any) -> CheckResult | None:
    """Warn while the host rename has unfinished or blocked steps; ``None`` once it is done."""
    path = journal_path(ctx.paths)
    if not path.exists():
        return None
    try:
        journal = Journal.load(path)
    except HostMigrationError as exc:
        return CheckResult(CHECK, "warn", str(exc), naming.cmd("migrate-host"))
    if journal is None:
        return None
    open_steps = [
        step_id for step_id, step in journal.data["steps"].items() if step.get("state") != "done"
    ]
    if not open_steps:
        return None
    blocked = [
        step_id for step_id, step in journal.data["steps"].items() if step.get("state") == "blocked"
    ]
    summary = f"{len(open_steps)} host rename step(s) unfinished"
    if blocked:
        summary += f", {len(blocked)} blocked"
    return CheckResult(CHECK, "warn", summary, naming.cmd("migrate-host"))


register_check(CHECK, check_host_migration, order=4, phases=["doctor"])
register_kind()
