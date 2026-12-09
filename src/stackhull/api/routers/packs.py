"""App packs (docs/app-packs.md): what the service loaded, and removing a pack its apps no longer use.

A pack is a directory in the state dir holding ``pack.yml`` and ``apps/<id>/app.yml``; the service loads
it at start and the hash in ``.trusted.json`` must still match. Removing one rewrites the live registry's
pack apps in place (``Registry.set_packs``) after deleting the directory, so an app from it that is still
installed is refused first (its stack would no longer render). A ``RegistryError`` after the delete is
reported as the half-change it is: on disk gone, live registry unchanged until a restart.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Iterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel

from stackhull.api.auth import require_recent_reauth
from stackhull.api.deps import get_runtime
from stackhull.api.errors import ApiError, ErrorCode
from stackhull.apps import packs
from stackhull.apps.registry import RegistryError
from stackhull.core import activity, locks
from stackhull.lifecycle import records

router = APIRouter(prefix="/api")  # the full path lives on the router; see app.ROUTERS
Runtime = Annotated[Any, Depends(get_runtime)]
REAUTH = [Depends(require_recent_reauth)]
_LOCK = threading.Lock()  # one removal at a time: delete, reload and swap are one step
LOCK_WAIT_S = 10.0  # the cross-process ``packs`` lock (a ``cs pack`` change on the host holds it briefly)


class PackOut(BaseModel):
    """One loaded pack; ``trusted`` is always true (an untrusted pack never loads) and pins that fact for the UI."""

    id: str
    name: str
    version: str
    description: str
    apps: list[str]
    sha256: str
    path: str
    min_manager: str | None
    trusted: bool


class PacksOut(BaseModel):
    """The loaded packs plus every pack problem the start-up load refused."""

    packs: list[PackOut]
    problems: list[str]


def _out(p: packs.PackInfo) -> dict[str, Any]:
    return {"id": p.id, "name": p.name, "version": p.version, "description": p.description,
            "apps": list(p.apps), "sha256": p.sha256, "path": str(p.path),
            "min_manager": p.min_manager, "trusted": True}  # fmt: skip


def _bundled_ids(rt: Any) -> set[str]:
    """Every id a pack may not shadow: everything the live registry holds except another pack's apps."""
    return {m.id for m in rt.registry.all() if rt.registry.source_of(m.id) != "pack"}


def _message(exc: Exception) -> str:
    problems = getattr(exc, "problems", None) or getattr(exc, "errors", None)
    return "; ".join(str(p) for p in problems) if problems else str(exc)


@contextlib.contextmanager
def _packs_lock(rt: Any) -> Iterator[None]:
    """Hold the cross-process ``packs`` lock (``core.locks``); a 409 when a ``cs pack`` change keeps it."""
    try:
        with locks.acquire(packs.LOCK, timeout=LOCK_WAIT_S, owner="api.pack_remove", paths=rt.paths):
            yield
    except locks.LockBusy:
        raise ApiError(ErrorCode.CONFLICT, "another app pack change is running; try again") from None


@router.get("/packs", response_model=PacksOut)
def list_packs(rt: Runtime) -> dict[str, Any]:
    """Return the packs the service loaded, with the problems that kept any other pack out."""
    return {"packs": [_out(p) for p in rt.packs.packs], "problems": list(rt.packs.problems)}


@router.delete("/packs/{pack_id}", status_code=204, dependencies=REAUTH,
               openapi_extra={"x-sensitive": True})
def delete_pack(pack_id: str, rt: Runtime) -> Response:
    """Remove a loaded pack from disk and from the live registry (needs a recent re-auth); 409 while it is in use."""
    with _LOCK, _packs_lock(rt):
        known = next((p for p in rt.packs.packs if p.id == pack_id), None)
        if known is None:
            raise ApiError(ErrorCode.NOT_FOUND, f"no pack {pack_id}")
        stuck = sorted(set(known.apps) & set(records.installed_apps(rt.db)))
        if stuck:
            raise ApiError(ErrorCode.CONFLICT, f"apps from {pack_id} are installed: {', '.join(stuck)}; "
                           "remove them first")  # fmt: skip
        try:
            packs.remove_pack(rt.paths.packs, pack_id)
        except packs.PackError as exc:
            raise ApiError(ErrorCode.CONFLICT, f"could not remove {pack_id}: {_message(exc)}") from None
        try:
            state = packs.load_packs(rt.paths.packs, bundled_ids=_bundled_ids(rt))
            rt.registry.set_packs(state.manifests, state.dirs)
        except (RegistryError, packs.PackError) as exc:
            raise ApiError(ErrorCode.CONFLICT, f"{pack_id} was removed from disk but the live registry "
                           f"refused it ({_message(exc)}); restart the service to finish") from None
        rt.packs = state
        activity.record(rt.db, actor="operator", action="app.pack_removed", target=pack_id,
                        detail={"apps": list(known.apps)})  # fmt: skip
        return Response(status_code=204)
