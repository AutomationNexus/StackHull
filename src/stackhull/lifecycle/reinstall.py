"""Which version a removed app comes back with.

The folder a remove keeps was last written by the version that ran then. When that version is newer than the
catalog's pin, the pin would open data it is too old for, so the reinstall takes the recorded image again.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from stackhull.lifecycle import records
from stackhull.lifecycle.switch_paths import config_mounts
from stackhull.updates import versions


def _has_files(path: Path) -> bool:
    try:
        return next(path.iterdir(), None) is not None
    except FileNotFoundError:
        return False
    except OSError:  # a single file, or a folder that cannot be listed: something is there
        return True


def newer_refs(rt: Any, m: Any) -> dict[str, dict[str, Any]]:
    """Return the recorded image refs, by container, that are newer than the catalog's pins.

    Empty for an app that is deployed, that never was, or whose config folders are gone or empty (a fresh start).
    Only containers with an ``update:`` block count: without one a version cannot be compared.
    """
    if records.active_deployment(rt.db, m.id) is not None:
        return {}
    last = records.last_superseded(rt.db, m.id)
    app = records.get_app(rt.db, m.id)
    if last is None or not any(
        _has_files(source) for _, _, source in config_mounts(m, rt.settings.paths.config_root, app.options if app else {})
    ):
        return {}
    newer = {}
    for key, spec in m.all_containers.items():
        old, u = last.image_refs.get(key), spec.update
        if not old or u is None or old.get("v1") or not old.get("digest"):
            continue
        ran, pin = versions.parse(old.get("tag") or "", u.scheme, u.series), versions.parse(spec.tag, u.scheme, u.series)
        if ran is not None and pin is not None and ran.key > pin.key:
            newer[key] = old
    return newer


def note(m: Any, refs: dict[str, dict[str, Any]]) -> str | None:
    """Return the sentence that tells the operator which version is installed, or ``None`` for the catalog's."""
    if not refs:
        return None
    ran = refs["main"]["tag"] if "main" in refs else ", ".join(f"{key} {ref['tag']}" for key, ref in sorted(refs.items()))
    return f"{m.name} ran {ran} before; that version is installed again."
