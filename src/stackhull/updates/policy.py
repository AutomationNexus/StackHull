"""Auto-update policy: the install default and the effective toggle."""

from __future__ import annotations

from typing import Any

from stackhull.apps.generations import manifest_for
from stackhull.apps.manifest import AppManifest
from stackhull.core.settings import Settings
from stackhull.lifecycle import records
from stackhull.updates import versions


PROFILES = ("pinned", "notify", "safe", "manual")
ANNOUNCING = ("safe", "notify")  # profiles whose offers reach notifications and the Attention inbox


def profile_of(rt: Any, app_id: str) -> str:
    """Return the app's update profile; an unset one derives safe (toggle on) or notify (toggle off)."""
    app = records.get_app(rt.db, app_id)
    if app is None:
        return "notify"
    return app.update_profile or ("safe" if app.auto_update else "notify")


def install_default(manifest: AppManifest, settings: Settings) -> bool:
    """Return the first-install value of ``apps.auto_update``: off unless the operator opted in.

    ``updates.notify_only_default`` is true by default, so a manifest ``auto_update.default: true`` can no longer
    turn it on. With the setting turned off the manifest default applies; a manifest can still force off.
    """
    return False if settings.updates.notify_only_default else manifest.auto_update.default


def follows_release(rt: Any, app_id: str) -> bool:
    """Return True for a built-in app (Traefik): its image is a helper image and moves with the manager release.

    The app decides, never its image: another app may run the same image and tag as a container of its own (Loki's
    gateway is a Traefik), and that one is updated like every other container.
    """
    try:
        return manifest_for(rt, app_id).group == "builtin"
    except (ValueError, KeyError):  # an app no longer in the catalog
        return False


def update_source(rt: Any, app_id: str, key: str, ref: dict[str, Any]) -> tuple[str, str]:
    """Return the ``(repo, tag)`` an update checks and pulls for one container ref.

    A ref still on its adopted v1 image (``v1``) may name v1's repository (an old org, Docker Hub); the
    first update moves it to the manifest's repository and tag. A container without an ``update:`` block has no
    version to follow: it checks the manifest's tag too, while its ref keeps the tag its digest was pulled under
    (only in its own repository: another one in the catalog counts from the next redeploy on, which records it).
    Every other ref checks its own repo and tag.
    """
    try:
        spec = manifest_for(rt, app_id).all_containers[key]
        if ref.get("v1") or (spec.update is None and spec.image == ref["repo"]):
            return spec.image, spec.tag
    except (ValueError, KeyError, AttributeError):  # an app or container no longer in the catalog keeps its ref
        pass
    return ref["repo"], ref["tag"]


def moved_to(rt: Any, app_id: str, key: str, ref: dict[str, Any]) -> str | None:
    """Return the catalog's image when a versioned container still runs one from another repository, else ``None``.

    An update pulls from the ref's repository, but the stack is rendered with the manifest's, so a release that only
    the old repository has could never start. The redeploy resolves the running version in the new repository and
    records it; until then the container has no update. A 1.x image (``v1``) is asked in the manifest's repository
    already, and a container without an ``update:`` block follows no releases.
    """
    from stackhull.lifecycle.redeploy import _same_repo  # redeploy imports the updates package

    try:
        spec = manifest_for(rt, app_id).all_containers[key]
    except (ValueError, KeyError, AttributeError):  # an app or container no longer in the catalog
        return None
    if spec.update is None or ref.get("v1") or _same_repo(ref.get("repo"), spec.image):
        return None
    return spec.image


def ceiling_of(rt: Any, app_id: str, key: str) -> tuple[int, ...] | None:
    """Return the parsed tested ceiling of one container, read from its manifest each time.

    ``None`` when the container has no ``update:`` block, no ceiling (exempt, custom, dormant) or an unknown app.
    """
    try:
        spec = manifest_for(rt, app_id).all_containers[key]
    except (ValueError, KeyError):
        return None
    if spec.update is None or not spec.update.ceiling:
        return None
    return versions.parse_ceiling(spec.update.ceiling, spec.update.scheme)


def above_ceiling(rt: Any, app_id: str, key: str, tag: str | None) -> bool:
    """Return True when ``tag`` parses in the container's series and lies above its tested ceiling."""
    ceiling = ceiling_of(rt, app_id, key)
    if ceiling is None or not tag:
        return False
    u = manifest_for(rt, app_id).all_containers[key].update
    ver = versions.parse(tag, u.scheme, u.series)
    return ver is not None and not versions.within_ceiling(ver, ceiling)


def container_auto_update(rt: Any, app_id: str, container: str) -> bool:
    """Return the container's own manifest flag, whatever the app toggle says.

    A sidecar inherits the app toggle unless its manifest sets ``auto_update: false`` (immich's database and ml
    sidecars, paperless's Gotenberg). False for an unknown app or container.
    """
    try:
        return manifest_for(rt, app_id).all_containers[container].auto_update
    except (ValueError, KeyError):
        return False


def effective_auto_update(rt: Any, app_id: str, container: str) -> bool:
    """Return the app toggle AND the container's manifest flag AND not a built-in app."""
    app = records.get_app(rt.db, app_id)
    if app is None or not app.auto_update or not container_auto_update(rt, app_id, container):
        return False
    return not follows_release(rt, app_id)
