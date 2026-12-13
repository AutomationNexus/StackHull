"""App packs (docs/app-packs.md): what the service loaded, and removing a pack its apps no longer use.

A pack is a directory in the state dir holding ``pack.yml`` and ``apps/<id>/app.yml``; the service loads
it at start and the hash in ``.trusted.json`` must still match. Removing one rewrites the live registry's
pack apps in place (``Registry.set_packs``) after deleting the directory, so an app from it that is still
installed is refused first (its stack would no longer render). A ``RegistryError`` after the delete is
reported as the half-change it is: on disk gone, live registry unchanged until a restart.
"""

from __future__ import annotations

import threading
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel

from stackhull.api.auth import require_recent_reauth
from stackhull.api.deps import get_runtime
from stackhull.api.errors import ApiError, ErrorCode
from stackhull.apps import custom, packs
from stackhull.apps.registry import RegistryError
from stackhull.core import activity
from stackhull.lifecycle import records

router = APIRouter(prefix="/api")  # the full path lives on the router; see app.ROUTERS
Runtime = Annotated[Any, Depends(get_runtime)]
REAUTH = [Depends(require_recent_reauth)]
_LOCK = threading.Lock()  # one removal at a time in this process; the cross-process locks are taken in ``packs.remove``
LOCK_WAIT_S = 10.0  # the total wait for ``packs`` and the pack's ``app:*`` locks (a ``hull pack`` change or a job holds them)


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


@router.get("/packs", response_model=PacksOut)
def list_packs(rt: Runtime) -> dict[str, Any]:
    """Return the packs the service loaded, with the problems that kept any other pack out."""
    return {"packs": [_out(p) for p in rt.packs.packs], "problems": list(rt.packs.problems)}


@router.delete("/packs/{pack_id}", status_code=204, dependencies=REAUTH,
               openapi_extra={"x-sensitive": True})
def delete_pack(pack_id: str, rt: Runtime) -> Response:
    """Remove a loaded pack from disk and from the live registry (needs a recent re-auth); 409 while it is in use."""
    with _LOCK:
        known = next((p for p in rt.packs.packs if p.id == pack_id), None)
        if known is None:
            raise ApiError(ErrorCode.NOT_FOUND, f"no pack {pack_id}")
        stuck = sorted(set(known.apps) & set(records.installed_apps(rt.db)))
        if stuck:
            raise ApiError(ErrorCode.CONFLICT, f"apps from {pack_id} are installed: {', '.join(stuck)}; "
                           "remove them first")  # fmt: skip

        def reload(_gone: packs.PackInfo) -> None:
            """Swap the live registry while ``remove`` still holds the locks; an ``ApiError`` is not a ``PackError``."""
            try:
                state = packs.load_packs(rt.paths.packs, bundled_ids=_bundled_ids(rt))
                rt.registry.set_packs(state.manifests, state.dirs)
                custom.refresh(rt)  # a custom app the pack was shadowing comes back
            except (RegistryError, packs.PackError) as exc:
                raise ApiError(ErrorCode.CONFLICT, f"{pack_id} was removed from disk but the live registry "
                               f"refused it ({_message(exc)}); restart the service to finish") from None
            rt.packs = state

        try:
            packs.remove(rt.paths.packs, pack_id, installed=lambda: records.installed_apps(rt.db),
                         paths=rt.paths, owner="api.pack_remove", lock_timeout=LOCK_WAIT_S,
                         also=known.apps, after=reload)  # fmt: skip
        except packs.PackInUse as exc:
            raise ApiError(ErrorCode.CONFLICT, f"apps from {pack_id} are installed: {', '.join(exc.apps)}; "
                           "remove them first") from None
        except packs.PackError as exc:
            raise ApiError(ErrorCode.CONFLICT, f"could not remove {pack_id}: {_message(exc)}") from None
        activity.record(rt.db, actor="operator", action="app.pack_removed", target=pack_id,
                        detail={"apps": list(known.apps)})  # fmt: skip
        return Response(status_code=204)
