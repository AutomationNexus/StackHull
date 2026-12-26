"""Which release a container really runs: the one place that names it for the update check, the updates and the views.

A tag is trusted only when it belongs to the running digest. Two kinds of container can carry another one:

* An app taken over from 1.x keeps the image it ran (its ref is marked ``v1``), and the tag beside that digest was the
  catalog's. Its ref names the release under ``release`` once the update check found it: ``{"tag", "final"}``, where
  ``final`` means that the registry search is settled and is not repeated while the digest stays. Until then, or when
  nothing names it, the version is ``unknown``, which needs the same confirmation as a major.
* A container without an ``update:`` block keeps its digest when the catalog raises its pin. The tag it was pulled
  under is the one of the oldest deployment in a row that has this digest.

Only reads, except ``remember``, which the update check calls under the app's lock.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from typing import Any

from stackhull.apps.generations import manifest_for
from stackhull.lifecycle import records
from stackhull.updates import versions

log = logging.getLogger(__name__)

UNKNOWN = "unknown"  # never a release: ``versions.parse`` reads no version in it
TAG = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")  # what a registry accepts as a tag


def spec_of(rt: Any, app_id: str, key: str) -> Any:
    """Return the container's manifest entry, or ``None`` when the app or the container is not in the catalog."""
    try:
        return manifest_for(rt, app_id).all_containers.get(key)
    except (ValueError, KeyError, AttributeError):
        return None


def release_tag(ref: Mapping[str, Any]) -> str:
    """Return the release of a ref on its 1.x image, or ``UNKNOWN``; the ref's own ``tag`` is never used."""
    return str((ref.get("release") or {}).get("tag") or UNKNOWN)


def pulled_tag(db: Any, app_id: str, key: str, ref: Mapping[str, Any]) -> str:
    """Return the tag the ref's digest was pulled under: the oldest one recorded for it without a break."""
    tag, seen = str(ref.get("tag") or ""), False
    for r in db.connection().execute(
        "SELECT image_refs_json FROM deployments WHERE app_id = ? AND status IN ('active', 'superseded')"
        " ORDER BY rev DESC, id DESC", (app_id,)):  # fmt: skip
        old = json.loads(r["image_refs_json"]).get(key) or {}
        if old.get("digest") != ref.get("digest") or old.get("v1"):
            if seen:
                break
            continue
        seen, tag = True, str(old.get("tag") or tag)
    return tag


def tag_of(rt: Any, app_id: str, key: str, ref: Mapping[str, Any]) -> str:
    """Return the tag that belongs to the ref's digest (``UNKNOWN`` when nothing names it)."""
    if ref.get("v1"):
        return release_tag(ref)
    spec = spec_of(rt, app_id, key)
    if spec is None or spec.update is not None:  # with a block the tag and the digest are always kept together
        return str(ref.get("tag") or "")
    return pulled_tag(rt.db, app_id, key, ref)


def shown_refs(rt: Any, app_id: str, refs: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Return deployment image refs for a view: each with the tag that belongs to its digest."""
    return {k: {**{f: v for f, v in r.items() if f != "release"}, "tag": tag_of(rt, app_id, k, r)}
            for k, r in refs.items()}  # fmt: skip


def image_label(rt: Any, ref: Mapping[str, Any]) -> str | None:
    """Return the version label of the ref's local image, or ``None`` when it cannot be read.

    ``""`` without one, and for a text that cannot be a tag: an image may carry any text of any length there.
    """
    try:
        image = rt.docker.inspect_image(f"{ref['repo']}@{ref['digest']}")
    except Exception as exc:  # a name for a view: Docker not answering must never fail a check or a deploy
        log.warning("reading the version label of %s failed (%s)", ref.get("repo"), type(exc).__name__)
        return None
    if image is None:
        return None
    text = str(getattr(image, "version", "") or "").strip()
    return text if TAG.fullmatch(text) else ""


def label_version(text: str | None, spec: Any) -> versions.Version | None:
    """Return the version a label names when it is a release of the container's series, else ``None``.

    A label often has the leading ``v`` its tags lack, or the other way round; any other difference is no match.
    """
    if not text:
        return None
    for name in (text, text[1:] if text.startswith("v") else f"v{text}"):
        if (found := versions.parse(name, spec.scheme, spec.series)) is not None:
            return found
    return None


def label_release(rt: Any, ref: Mapping[str, Any], spec: Any) -> dict[str, Any] | None:
    """Return the ``release`` entry the image's own label gives (not final: the registry was not asked)."""
    if spec is None or spec.update is None:
        return None
    found = label_version(image_label(rt, ref), spec.update)
    return {"tag": found.tag, "final": False} if found else None


def remember(conn: Any, dep: Any, releases: Mapping[str, dict[str, Any]]) -> None:
    """Write the releases the check found into the active deployment's 1.x refs; the caller holds the app's lock.

    Neither ``tag`` nor the render hash changes, so no redeploy becomes pending and no container is recreated.
    """
    refs = {k: dict(r) for k, r in dep.image_refs.items()}
    changed = False
    for key, release in releases.items():
        if refs.get(key, {}).get("v1") and refs[key].get("release") != release:
            refs[key]["release"], changed = release, True
    if changed:
        conn.execute("UPDATE deployments SET image_refs_json = ? WHERE id = ?",
                     (json.dumps(refs, sort_keys=True), dep.id))  # fmt: skip


def at_pin(ref: Mapping[str, Any], spec: Any) -> bool:
    """Say whether a ref on its 1.x image is known to be the release the catalog pins.

    The digest of the pin is then the same release built again, an ordinary digest move.
    """
    tag = release_tag(ref)
    if tag == UNKNOWN or spec is None:
        return False
    if spec.update is None:
        return tag == spec.tag
    cur, pin = (versions.parse(t, spec.update.scheme, spec.update.series) for t in (tag, spec.tag))
    return cur is not None and pin is not None and cur.key == pin.key


def raised_pin(rt: Any, app_id: str, key: str, ref: Mapping[str, Any]) -> bool:
    """Say whether the catalog pins another tag than the running one of a container without an ``update:`` block.

    There is no version to compare, so the step can be a major: only a manual update takes it.
    """
    spec = spec_of(rt, app_id, key)
    return (spec is not None and spec.update is None and not ref.get("v1") and spec.image == ref.get("repo")
            and tag_of(rt, app_id, key, ref) != spec.tag)  # fmt: skip


def bump_from(current: versions.Version | None, target: versions.Version | None, spec: Any) -> str:
    """Return the step from the running release; an unknown one is ``track_manual`` (confirmed like a major)."""
    if current is None or target is None:
        return "track_manual"
    return versions.bump(current, target, spec.bump)


def view(rt: Any, r: Any) -> dict[str, Any]:
    """Return one ``updates`` row with the running version and, for a 1.x image, the offer judged from it.

    A row an older StackHull wrote (or a check that could not reach the registry) can hold the catalog's tag and a
    step counted from it. The row of an ordinary container is returned as it is. For a 1.x image the digest of the
    catalog's pin is an offer of that pin, never a move under the same tag.
    """
    row = dict(r)
    dep = records.active_deployment(rt.db, row["app_id"])
    ref = (dep.image_refs.get(row["container"]) if dep else None) or {}
    spec = spec_of(rt, row["app_id"], row["container"])
    if not ref or (not ref.get("v1") and (spec is None or spec.update is not None)):
        return row
    row["tag"] = tag_of(rt, row["app_id"], row["container"], ref)
    if not ref.get("v1") or spec is None:
        return row
    if spec.update is None:  # no version to offer: the digest move itself is the one from an unknown version
        if row.get("available_digest") and not at_pin(ref, spec):
            row["bump"] = "track_manual"
        return row
    u = spec.update
    read = lambda tag: versions.parse(tag or "", u.scheme, u.series)  # noqa: E731
    cur, offered = read(row["tag"]), row.get("available_digest")
    if offered and offered != row.get("held_digest") and not at_pin(ref, spec):
        pin = read(spec.tag)
        if (not row.get("available_tag") and pin is not None and offered != ref["digest"]
                and row.get("skipped_tag") != spec.tag):  # fmt: skip
            row.update(available_tag=spec.tag, available_version=".".join(map(str, pin.parts)))
        row["available_digest"] = None
    if row.get("available_tag"):
        target = read(row["available_tag"])
        if cur is not None and target is not None and target.key <= cur.key:
            row.update(available_tag=None, available_version=None, bump=None)
        else:
            row["bump"] = bump_from(cur, target, u)
    if row.get("untested_tag"):
        row["untested_bump"] = bump_from(cur, read(row["untested_tag"]), u)
    return row


def views(rt: Any, app_id: str | None = None) -> list[dict[str, Any]]:
    """Return the ``updates`` rows (of one app) as every view, count and schedule must read them (``view``)."""
    rows = rt.db.connection().execute("SELECT * FROM updates ORDER BY app_id, container").fetchall()
    return [view(rt, r) for r in rows if app_id is None or r["app_id"] == app_id]


def pending(row: Mapping[str, Any]) -> bool:
    """Say whether a row holds an offer that differs from the held one."""
    return bool((row["available_digest"] and row["available_digest"] != row["held_digest"])
                or (row["available_tag"] and row["available_tag"] != row["held_tag"]))  # fmt: skip
