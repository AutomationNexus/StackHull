"""Operator-supplied app packs (SECURITY S20): extra app definitions on top of the bundled set.

A pack is a directory with a ``pack.yml`` and an ``apps/`` subtree of ``app.yml`` manifests, each
optionally shipping ``hooks.py`` and ``files/``. A pack hook runs as root, so a pack loads only while
its whole tree matches the sha256 recorded in ``.trusted.json`` when it was trusted; any change makes
it untrusted again until the operator runs ``cs pack trust``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from stackhull import __version__
from stackhull.apps.fixtures import _chain, _tree
from stackhull.apps.manifest import AppManifest, ManifestError, parse_manifest
from stackhull.apps.registry import Registry, RegistryError
from stackhull.core.atomic import atomic_write
from stackhull.core.checks import CheckContext, CheckResult, register_check

PACK_FILE = "pack.yml"
APPS = "apps"
TRUST = ".trusted.json"
ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MAX_BYTES = 64 * 1024 * 1024
_GEN_FILE = re.compile(r"app\.g[1-9]\d*\.yml")
_VERSION = re.compile(r"^\d+(?:\.\d+)*$")
_ZIP_FILE_TYPE = 0o170000
_ZIP_SYMLINK = 0o120000


class PackError(ValueError):
    """An app pack is invalid, unsafe or cannot be installed; ``problems`` lists every reason."""

    def __init__(self, problems: str | Iterable[str]) -> None:
        self.problems = [problems] if isinstance(problems, str) else list(problems)
        super().__init__("; ".join(self.problems))


class PackManifest(BaseModel):
    """The validated ``pack.yml`` of one app pack (unknown keys and mutation are refused)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    name: str = ""
    version: str
    description: str = ""
    min_manager: str | None = None
    apps: list[str] = Field(min_length=1)

    @field_validator("id")
    @classmethod
    def _pack_id(cls, v: str) -> str:
        if not ID.fullmatch(v) or v == "custom":
            raise ValueError(f"invalid pack id {v!r}")
        return v

    @field_validator("version")
    @classmethod
    def _version(cls, v: str) -> str:
        if not v or any(c.isspace() for c in v):
            raise ValueError(f"invalid version {v!r}: it must be non-empty with no spaces")
        return v

    @field_validator("apps")
    @classmethod
    def _apps(cls, v: list[str]) -> list[str]:
        if len(set(v)) != len(v):
            raise ValueError("apps must not repeat an app id")
        for app_id in v:
            if not ID.fullmatch(app_id) or app_id == "custom":
                raise ValueError(f"invalid app id {app_id!r}")
        return v


@dataclass(frozen=True)
class PackInfo:
    """One loaded app pack: its manifest facts, tree digest and directory."""

    id: str
    name: str
    version: str
    description: str
    apps: tuple[str, ...]
    sha256: str
    path: str
    min_manager: str | None = None


@dataclass(frozen=True)
class PackState:
    """What the loader found. ``dir`` is ``None`` while the packs directory does not exist."""

    dir: str | None = None
    packs: tuple[PackInfo, ...] = ()
    problems: tuple[str, ...] = ()
    manifests: dict[str, AppManifest] = field(default_factory=dict)
    dirs: dict[str, Path] = field(default_factory=dict)


def _format_error(src: Path, error: dict[str, Any]) -> str:
    """Render one pydantic error as ``<file>: <field>: <message>``."""
    where = ".".join(str(part) for part in error["loc"])
    message = error["msg"].removeprefix("Value error, ")
    return f"{src}: {where}: {message}" if where else f"{src}: {message}"


def _parse_pack_manifest(pack_dir: Path) -> tuple[PackManifest | None, list[str]]:
    """Parse ``<pack>/pack.yml``; return the model or the problems that refused it."""
    src = pack_dir / PACK_FILE
    try:
        text = src.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return None, [f"{src}: cannot read: {type(exc).__name__}"]
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return None, [f"{src}: invalid YAML: {exc}"]
    if not isinstance(data, dict):
        return None, [f"{src}: {PACK_FILE} must be a mapping"]
    try:
        return PackManifest.model_validate(data), []
    except ValidationError as exc:
        return None, [_format_error(src, error) for error in exc.errors()]


def _version_tuple(text: str) -> tuple[int, ...] | None:
    """Return a dotted numeric version as an int tuple, or ``None`` when it is not one."""
    if not _VERSION.fullmatch(text):
        return None
    return tuple(int(part) for part in text.split("."))


def _min_manager_problem(manifest: PackManifest) -> str | None:
    """Return why ``min_manager`` excludes this manager, or ``None``."""
    if manifest.min_manager is None:
        return None
    needed = _version_tuple(manifest.min_manager)
    if needed is None:
        return f"min_manager {manifest.min_manager!r} must be a dotted numeric version such as 1.2.0"
    have = _version_tuple(__version__)
    if have is None:
        return f"cannot compare min_manager {manifest.min_manager!r} with the manager version {__version__!r}"
    if needed > have:
        return f"min_manager {manifest.min_manager!r} needs a newer manager (this is {__version__})"
    return None


def pack_digest(base: Path) -> str:
    """Return the sha256 of a pack tree: sorted relative paths, ``__pycache__`` skipped, no symlinks."""
    base = Path(base)
    if not base.is_dir():
        raise PackError(f"{base}: not a directory")
    entries: list[tuple[str, Path, bool]] = []
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        dirnames[:] = sorted(name for name in dirnames if name != "__pycache__")
        for name in dirnames:
            path = Path(dirpath) / name
            rel = path.relative_to(base).as_posix()
            if path.is_symlink():
                raise PackError(f"{rel}: a symlink is not allowed in an app pack")
            entries.append((rel, path, True))
        for name in filenames:
            if name == "__pycache__":
                continue
            path = Path(dirpath) / name
            rel = path.relative_to(base).as_posix()
            if path.is_symlink():
                raise PackError(f"{rel}: a symlink is not allowed in an app pack")
            if not path.is_file():
                raise PackError(f"{rel}: only regular files are allowed in an app pack")
            entries.append((rel, path, False))
    digest = hashlib.sha256()
    for rel, path, is_dir in sorted(entries, key=lambda entry: entry[0]):
        digest.update((b"D" if is_dir else b"F") + rel.encode("utf-8") + b"\0")
        if not is_dir:
            digest.update(path.read_bytes())
    return digest.hexdigest()


def read_trust(root: Path) -> dict[str, str]:
    """Return the recorded pack digests; a missing or unreadable file means nothing is trusted."""
    try:
        data = json.loads((Path(root) / TRUST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {key: value for key, value in data.items() if isinstance(key, str) and isinstance(value, str)}


def write_trust(root: Path, trust: Mapping[str, str]) -> None:
    """Record ``trust`` (pack id -> sha256) at ``root/.trusted.json`` with mode 0600."""
    payload = json.dumps(dict(trust), indent=2, sort_keys=True) + "\n"
    atomic_write(Path(root) / TRUST, payload.encode("utf-8"), 0o600)


def _subdirs(path: Path) -> list[Path]:
    """Return the visible subdirectories of ``path`` (dot/underscore names and ``__pycache__`` skipped)."""
    try:
        return sorted(
            (p for p in path.iterdir()
             if p.is_dir() and p.name != "__pycache__" and not p.name.startswith((".", "_"))),
            key=lambda p: p.name,
        )
    except OSError:
        return []


def _validate_apps(
    pack_dir: Path, manifest: PackManifest, reserved_ids: set[str], claimed_ids: set[str],
) -> tuple[dict[str, AppManifest], list[str]]:  # fmt: skip
    """Validate the packed ``apps/`` tree; return the manifests and every problem found."""
    apps_dir = pack_dir / APPS
    if not apps_dir.is_dir():
        return {}, [f"{pack_dir}: {APPS}/ is missing"]
    declared = list(manifest.apps)
    declared_set = set(declared)
    problems = [
        f"{path}: app {path.name!r} is not declared in {PACK_FILE}"
        for path in _subdirs(apps_dir) if path.name not in declared_set
    ]
    apps: dict[str, AppManifest] = {}
    for app_id in declared:
        app_dir = apps_dir / app_id
        if not app_dir.is_dir():
            problems.append(f"{app_dir}: {APPS}/{app_id}/app.yml is missing")
            continue
        try:
            generations = [path.name for path in app_dir.iterdir() if _GEN_FILE.fullmatch(path.name)]
        except OSError as exc:
            problems.append(f"{app_dir}: cannot be read: {type(exc).__name__}")
            continue
        if generations:
            problems.append(f"{app_dir}: app packs do not support generations yet")
            continue
        app_yml = app_dir / "app.yml"
        if not app_yml.is_file():
            problems.append(f"{app_dir}: app.yml is missing")
            continue
        try:
            app_manifest = parse_manifest(app_yml.read_text(encoding="utf-8"),
                                          f"{manifest.id}/{app_id}/app.yml")  # fmt: skip
        except ManifestError as exc:
            problems.extend(f"{app_dir}: {error}" for error in exc.errors)
            continue
        except (OSError, UnicodeDecodeError) as exc:
            problems.append(f"{app_dir}: cannot read app.yml: {type(exc).__name__}")
            continue
        if app_manifest.group == "custom":
            problems.append(f"{app_dir}: group custom is reserved for operator-defined apps")
        elif app_manifest.id != app_id:
            problems.append(f"{app_dir}: id {app_manifest.id!r} must equal its directory name")
        elif app_id in reserved_ids:
            problems.append(f"{app_dir}: id {app_id!r} is already a bundled or fixture app")
        elif app_id in claimed_ids:
            problems.append(f"{app_dir}: id {app_id!r} is already provided by another app pack")
        else:
            apps[app_id] = app_manifest
    return apps, problems


def load_packs(
    root: Path, *, bundled_ids: set[str], root_uid: int | None = None, top: Path | None = None,
) -> PackState:  # fmt: skip
    """Load and verify every trusted pack under ``root``; a refused pack is skipped, others still load."""
    root = Path(root)
    if root_uid is None:
        root_uid = os.getuid() if hasattr(os, "getuid") else 0
    top = root if top is None else Path(top)
    if not root.exists():
        return PackState()
    if not root.is_dir():
        return PackState(str(root), problems=(f"{root}: not a directory",))
    trust = read_trust(root)
    infos: list[PackInfo] = []
    manifests: dict[str, AppManifest] = {}
    dirs: dict[str, Path] = {}
    problems: list[str] = []
    claimed: set[str] = set()
    for pack_dir in _subdirs(root):
        pack_id = pack_dir.name
        if why := _chain(pack_dir, root_uid, top):
            problems.append(f"{pack_dir}: refused, {why}")
            continue
        if why := _tree(pack_dir, root_uid):
            problems.append(f"{pack_dir}: refused, {why}")
            continue
        manifest, parse_problems = _parse_pack_manifest(pack_dir)
        if manifest is None:
            problems.extend(parse_problems)
            continue
        if manifest.id != pack_id:
            problems.append(f"{pack_dir}: pack id {manifest.id!r} must equal its directory name")
            continue
        if why := _min_manager_problem(manifest):
            problems.append(f"{pack_dir}: {why}")
            continue
        try:
            digest = pack_digest(pack_dir)
        except (PackError, OSError) as exc:
            details = exc.problems if isinstance(exc, PackError) else [type(exc).__name__]
            problems.extend(f"{pack_dir}: {problem}" for problem in details)
            continue
        if trust.get(pack_id) != digest:
            problems.append(f"{pack_id}: not trusted (its contents changed or it was never trusted); "
                            f"run: cs pack trust {pack_id}")  # fmt: skip
            continue
        apps, app_problems = _validate_apps(pack_dir, manifest, bundled_ids, claimed)
        if app_problems:
            problems.extend(app_problems)
            continue
        infos.append(PackInfo(pack_id, manifest.name, manifest.version, manifest.description,
                              tuple(manifest.apps), digest, str(pack_dir), manifest.min_manager))  # fmt: skip
        manifests.update(apps)
        dirs.update({app_id: pack_dir / APPS / app_id for app_id in apps})
        claimed.update(apps)
    return PackState(str(root), tuple(infos), tuple(problems), manifests, dirs)


def apply_packs(registry: Registry, state: PackState) -> tuple[Registry, PackState]:
    """Add the loaded pack apps to ``registry``; an inconsistent set loads nothing and says why."""
    if not state.manifests:
        return registry, state
    try:
        return registry.with_packs(state.manifests, state.dirs), state
    except RegistryError as exc:
        why = f"{state.dir}: refused, {'; '.join(exc.errors)}"
        return registry, PackState(state.dir, problems=(*state.problems, why))


def check_packs(ctx: CheckContext) -> CheckResult | None:
    """Report loaded packs; nothing while the packs dir is unset or empty and there is no problem."""
    state = ctx.packs
    if state is None or state.dir is None:
        return None
    data = {"dir": state.dir, "packs": [pack.id for pack in state.packs], "problems": list(state.problems)}
    if state.problems:
        return CheckResult("apps.packs", "fail", f"app packs refused: {'; '.join(state.problems)}",
                           "Run: cs pack list", data)  # fmt: skip
    if state.packs:
        loaded = ", ".join(f"{pack.id} {pack.version}" for pack in state.packs)
        return CheckResult("apps.packs", "ok", f"app packs loaded: {loaded}", None, data)
    return None


register_check("apps.packs", check_packs, order=71, phases=["doctor"])


def _archive_symlink(info: zipfile.ZipInfo) -> bool:
    """Return True when a zip member records itself as a symlink."""
    return (info.external_attr >> 16) & _ZIP_FILE_TYPE == _ZIP_SYMLINK


def unpack(path: Path, into: Path) -> Path:
    """Return a pack directory: ``path`` itself, or a safely extracted ``.whl``/``.zip`` under ``into``."""
    path, into = Path(path), Path(into)
    if path.is_dir():
        return path
    if not path.is_file():
        raise PackError(f"{path}: not a directory or a .whl/.zip archive")
    if path.suffix.lower() not in (".whl", ".zip"):
        raise PackError(f"{path}: unsupported archive (expected .whl or .zip)")
    into.mkdir(parents=True, exist_ok=True)
    dest = Path(tempfile.mkdtemp(prefix="pack-", dir=into))
    root = dest.resolve()
    total = 0
    try:
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                name = info.filename
                if not name or "\0" in name:
                    raise PackError(f"{path}: invalid archive member {name!r}")
                if name.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", name):
                    raise PackError(f"{name}: absolute paths are not allowed in an app pack archive")
                if _archive_symlink(info):
                    raise PackError(f"{name}: symlinks are not allowed in an app pack archive")
                target = (dest / name).resolve()
                if not target.is_relative_to(root):
                    raise PackError(f"{name}: path escapes the extraction directory")
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                data = archive.read(info)
                total += len(data)
                if total > MAX_BYTES:
                    raise PackError(f"{path}: archive is larger than {MAX_BYTES} bytes")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
    except (zipfile.BadZipFile, OSError) as exc:
        shutil.rmtree(dest, ignore_errors=True)
        raise PackError(f"{path}: cannot extract: {type(exc).__name__}") from None
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    entries = list(dest.iterdir())
    if len(entries) == 1 and entries[0].is_dir() and not entries[0].is_symlink():
        return entries[0]
    return dest


def _check_source_tree(src: Path) -> None:
    """Refuse symlinks and non-regular files in ``src`` and ``src`` larger than ``MAX_BYTES``."""
    if src.is_symlink() or not src.is_dir():
        raise PackError(f"{src}: not a directory")
    total = 0
    for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
        dirnames[:] = sorted(name for name in dirnames if name != "__pycache__")
        for name in dirnames:
            path = Path(dirpath) / name
            if path.is_symlink():
                raise PackError(f"{path}: a symlink is not allowed in an app pack")
        for name in filenames:
            if name == "__pycache__":
                continue
            path = Path(dirpath) / name
            if path.is_symlink():
                raise PackError(f"{path}: a symlink is not allowed in an app pack")
            if not path.is_file():
                raise PackError(f"{path}: only regular files are allowed in an app pack")
            total += path.stat().st_size
            if total > MAX_BYTES:
                raise PackError(f"{src}: app pack is larger than {MAX_BYTES} bytes")


def _normalize_modes(base: Path) -> None:
    """Set every directory under ``base`` to 0700 and every file to 0600: the state dir's modes (doctor ``state.perms``)."""
    for dirpath, _dirnames, filenames in os.walk(base):
        os.chmod(dirpath, 0o700)
        for name in filenames:
            os.chmod(Path(dirpath) / name, 0o600)


def install(
    src: Path, root: Path, *, reserved_ids: set[str], root_uid: int | None = None,
) -> tuple[PackManifest, str, Path]:  # fmt: skip
    """Validate, copy and trust one app pack; return ``(manifest, digest, destination)``.

    The source tree is checked for symlinks, non-regular files and size only: the operator may keep it
    in a home directory, so no parent-ownership walk runs there (``root_uid`` is accepted for parity).
    """
    src, root = Path(src), Path(root)
    _check_source_tree(src)
    manifest, parse_problems = _parse_pack_manifest(src)
    if manifest is None:
        raise PackError(parse_problems)
    if why := _min_manager_problem(manifest):
        raise PackError(f"{src}: {why}")
    _apps, app_problems = _validate_apps(src, manifest, reserved_ids, set())
    if app_problems:
        raise PackError(app_problems)
    try:
        digest = pack_digest(src)
    except OSError as exc:
        raise PackError(f"{src}: cannot read: {type(exc).__name__}") from None
    dest = root / manifest.id
    if dest.exists() or dest.is_symlink():
        raise PackError(f"{dest}: already exists; remove it first (--replace)")
    root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns("__pycache__"))
    try:
        _normalize_modes(dest)
        if pack_digest(dest) != digest:
            raise PackError(f"{dest}: the copied tree does not match the source")
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    trust = read_trust(root)
    trust[manifest.id] = digest
    write_trust(root, trust)
    return manifest, digest, dest


def remove_pack(root: Path, pack_id: str) -> PackInfo:
    """Remove a pack's directory and trust entry; return what was removed."""
    if not ID.fullmatch(pack_id):
        raise PackError(f"{pack_id!r}: invalid pack id")
    root = Path(root)
    target = root / pack_id
    resolved_root = root.resolve()
    resolved = target.resolve()
    if (target.is_symlink() or not target.is_dir()
            or not resolved.is_relative_to(resolved_root) or resolved == resolved_root):  # fmt: skip
        raise PackError(f"{target}: not a pack directory inside {root}")
    manifest, parse_problems = _parse_pack_manifest(target)
    if manifest is None:
        raise PackError(parse_problems)
    if manifest.id != pack_id:
        raise PackError(f"{target}: pack id {manifest.id!r} must equal its directory name")
    try:
        digest = pack_digest(target)
    except (PackError, OSError):
        digest = ""
    shutil.rmtree(target)
    trust = read_trust(root)
    if trust.pop(pack_id, None) is not None:
        write_trust(root, trust)
    return PackInfo(pack_id, manifest.name, manifest.version, manifest.description,
                    tuple(manifest.apps), digest, str(target), manifest.min_manager)  # fmt: skip
