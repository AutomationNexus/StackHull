"""Apps StackHull stopped because they ran outside the shared VPN tunnel although their VPN is on.

Such an app's compose file or container is not the one its settings ask for, so every start from it would leak again.
The hold keeps it stopped until a redeploy renders it from the present settings: ``vpn-holds.json`` at the state root,
written only by the VPN watch (``shared_vpn``). It is apart from the mount holds, which a returning mount releases.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from stackhull.core import naming
from stackhull.core.atomic import atomic_write
from stackhull.core.db import now_iso
from stackhull.docker.controller import DockerError, DockerUnavailable
from stackhull.lifecycle.health import container_name, in_tunnel, on_shared, vpn_group
from stackhull.apps import vpn

HOLDS_FILE = "vpn-holds.json"


def _load(rt: Any) -> dict[str, str]:
    """Return ``{app: held_at}``; a missing or damaged file holds nothing."""
    try:
        data = json.loads((rt.paths.root / HOLDS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    held = data.get("held") if isinstance(data, dict) else None
    return {str(a): str(at) for a, at in held.items()} if isinstance(held, dict) else {}


def _save(rt: Any, held: dict[str, str]) -> None:
    atomic_write(rt.paths.root / HOLDS_FILE, json.dumps({"held": held}, indent=1, sort_keys=True).encode())


def _applied(rt: Any, app_id: str) -> bool:
    """Say whether the app's VPN is on and applied: a change that is saved but not redeployed yet is neither."""
    return on_shared(rt, app_id) and vpn.is_shared(vpn_group(rt, app_id))


def _mode(info: dict[str, Any] | None) -> str:
    return str(((info or {}).get("HostConfig") or {}).get("NetworkMode") or "")


def outside(rt: Any, app_id: str) -> bool:
    """Say whether the app's main container runs on a normal network although its VPN is on and applied.

    Docker fixes the network mode when it creates the container, so this is never a passing state. A container
    without a readable mode is not judged.
    """
    if not _applied(rt, app_id):
        return False
    info = rt.docker.inspect_container(container_name(app_id, "main"))
    mode = _mode(info)
    return bool(((info or {}).get("State") or {}).get("Running")) and bool(mode) and not in_tunnel(mode)


def held(rt: Any) -> set[str]:
    """Return the apps held now.

    A hold ends by itself once the app has a container in a tunnel (its redeploy) or its VPN is off.
    """
    return {a for a in _load(rt)
            if _applied(rt, a) and not in_tunnel(_mode(rt.docker.inspect_container(container_name(a, "main"))))}


def is_held(rt: Any, app_id: str) -> bool:
    """Say whether ``app_id`` is held; one on file counts as held too while Docker cannot say."""
    if app_id not in _load(rt):
        return False
    try:
        return app_id in held(rt)
    except (DockerError, DockerUnavailable):
        return True


def running_rest(rt: Any, app_id: str) -> list[str]:
    """Return the app's running containers but its main one, by name: what a hold leaves up."""
    found = rt.docker.list_containers({"com.docker.compose.project": naming.project(app_id)})
    return sorted(c.name for c in found if c.state == "running" and c.name != container_name(app_id, "main"))


def start_rest(rt: Any, app_id: str, names: list[str], log: Callable[[str], None]) -> None:
    """Start ``names`` again after a job stopped the whole held app; its main container stays stopped.

    ``compose start`` would start main as well, outside the VPN.
    """
    log(f"{app_id} ran outside its VPN and is held: its main container stays stopped until a redeploy")
    for name in names:
        try:
            rt.docker.start_container(name)
        except (DockerError, DockerUnavailable) as exc:  # the job's own work is done; the others still get their start
            log(f"warning: {name} could not start again: {exc}")


def add(rt: Any, app_id: str) -> None:
    """Hold ``app_id``."""
    _save(rt, {**_load(rt), app_id: now_iso()})


def prune(rt: Any) -> None:
    """Forget the holds that ended, so an old one never comes back with a later change."""
    was = _load(rt)
    if was and (keep := held(rt)) != set(was):
        _save(rt, {a: at for a, at in was.items() if a in keep})


def why(app_id: str) -> str:
    """Return the refusal of a start while ``app_id`` is held."""
    return (f"{app_id} ran outside its VPN and is held: this start would use the same container settings. "
            f"Redeploy it: hull redeploy {app_id}")
