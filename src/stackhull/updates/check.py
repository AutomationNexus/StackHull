"""The digest check: one registry ``HEAD`` per container, results in ``updates``.

Advisory only: the check writes ``updates`` rows and emits ``update_available``; it never pulls,
renders or touches a stack. ``HEAD`` requests run without any lock; the rows of one app are
written under its app lock (timeout 0) in one transaction, after re-reading the active deployment.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Any

from stackhull.apps.generations import manifest_for
from stackhull.core.db import now_iso
from stackhull.core.jobs import JobConflict, JobContext, register_kind
from stackhull.core.locks import LockBusy, acquire
from stackhull.core.redaction import redact
from stackhull.core.scheduler import Interval
from stackhull.core.settings import Settings, interval_minutes
from stackhull.docker.registry_client import RegistryClient, RegistryError, TagList, parse_image_ref
from stackhull.lifecycle import records
from stackhull.notify import emit
from stackhull.updates import notes_link, running, series, versions
from stackhull.updates.policy import ANNOUNCING, follows_release, moved_to, profile_of, update_source

log = logging.getLogger(__name__)

KIND = "update.check"
BUSY = "skipped (busy)"
REDEPLOY_FIRST = "redeploy_first"  # the catalog moved the image to another repository: only a redeploy records that
JITTER_SECONDS = 300


class CheckFailed(RuntimeError):
    """Every registry request of the run failed (no network, say); the message is short and safe."""


@dataclass(frozen=True)
class CheckResult:
    """One container's outcome.

    ``result`` is ``up_to_date``, ``available``, ``redeploy_first``, ``error:<class>``, ``skipped (busy)`` or
    ``discarded`` (the active deployment changed while checking).
    """

    app_id: str
    container: str
    image: str
    tag: str
    current_digest: str | None
    available_digest: str | None
    result: str
    requested: bool = True  # a request was sent (the job fails only if every one failed)
    runs: str | None = None  # the running image's own tag when it is not ``tag``, the one that was asked for


def make_client(rt: Any) -> RegistryClient:
    """Build a fresh client per run: current registry settings and a token cache that lives one run."""
    return RegistryClient(rt.settings, rt.secrets)


def head(client: Any, app_id: str, key: str, repo: str, tag: str, pinned: str,
          limited: set[str]) -> CheckResult:  # fmt: skip
    """One ``HEAD``; the digest is compared with the deployment's pinned digest only."""
    def out(result: str, avail: str | None = None, requested: bool = True) -> CheckResult:
        return CheckResult(app_id, key, repo, tag, pinned, avail, result, requested)

    try:
        host = parse_image_ref(repo).authority
        if host in limited:
            return out("error:rate_limited", requested=False)
        digest = client.head_manifest(f"{repo}:{tag}").digest
    except RegistryError as exc:
        if exc.error_class == "rate_limited":
            limited.add(parse_image_ref(repo).authority)
        log.warning("update check %s/%s: %s", app_id, key, redact(str(exc)))
        return out(f"error:{exc.error_class}")
    return out("up_to_date") if digest == pinned else out("available", digest)


def _store(conn: Any, app_id: str, results: list[CheckResult]) -> list[CheckResult]:
    """Upsert the rows and delete stale ones; return the results whose digest is new."""
    now, fresh = now_iso(), []
    old = {r["container"]: r for r in conn.execute(
        "SELECT container, current_digest, available_digest FROM updates WHERE app_id = ?", (app_id,))}
    for r in results:
        prev = old.get(r.container)
        if r.result.startswith("error:"):  # a flaky registry never clears a badge
            current = prev["current_digest"] if prev and prev["current_digest"] else r.current_digest
            available = prev["available_digest"] if prev else None
        else:
            current, available = r.current_digest, r.available_digest
            if available and (prev is None or prev["available_digest"] != available):
                fresh.append(r)
        conn.execute(
            "INSERT INTO updates(app_id, container, image, tag, current_digest, available_digest,"
            " checked_at, last_result) VALUES (?,?,?,?,?,?,?,?)"
            " ON CONFLICT(app_id, container) DO UPDATE SET image=excluded.image, tag=excluded.tag,"
            " current_digest=excluded.current_digest, available_digest=excluded.available_digest,"
            " checked_at=excluded.checked_at, last_result=excluded.last_result",
            (app_id, r.container, r.image, r.runs or r.tag, current, available, now, r.result))  # fmt: skip
    kept = {r.container for r in results}
    for container in old.keys() - kept:  # static SQL: no string-built statement
        conn.execute("DELETE FROM updates WHERE app_id = ? AND container = ?", (app_id, container))
    return fresh


def _store_series(conn: Any, app_id: str, infos: dict[str, series.SeriesInfo]) -> list[tuple[str, series.Candidate]]:
    """Write the version columns of the containers with an ``update:`` block; return the new offers."""
    now, fresh = now_iso(), []
    for container, info in infos.items():
        if info.deferred:
            continue
        prev = conn.execute("SELECT available_tag, skipped_tag, untested_tag, untested_since FROM updates WHERE app_id = ? AND container = ?",
                            (app_id, container)).fetchone()
        if prev is None:
            continue
        stamp = None if info.error == "rate_limited" else now  # a limited run keeps the old check time
        if info.failed:  # keep the old offer, report why
            conn.execute("UPDATE updates SET tags_error = ?, tags_checked_at = COALESCE(?, tags_checked_at)"
                         " WHERE app_id = ? AND container = ?", (info.error, stamp, app_id, container))
            continue
        cand, skipped = info.candidate, prev["skipped_tag"]
        if cand.tag and skipped == cand.tag:  # skipped: not offered; a newer tag clears the skip
            offer = replace(cand, tag=None, version=None, bump=None)
        else:
            offer, skipped = cand, (None if cand.tag else skipped)
        # the untested offer's age: kept while the tag is unchanged, restarted for a different one, cleared for none
        since = (prev["untested_since"] or now) if offer.untested_tag == prev["untested_tag"] else now
        if offer.untested_tag is None:
            since = None
        if offer.tag and prev["available_tag"] != offer.tag:
            fresh.append((container, offer))
        if info.identified:  # a floating tag's release, matched by digest (the digest check still HEADs the tag)
            conn.execute("UPDATE updates SET tag = ? WHERE app_id = ? AND container = ?",
                         (info.identified, app_id, container))  # fmt: skip
        conn.execute(
            "UPDATE updates SET available_tag = ?, available_version = ?, bump = ?, blocked_reason = ?,"
            " skipped_tag = ?, tags_checked_at = ?, tags_error = ?, untested_tag = ?, untested_version = ?,"
            " untested_bump = ?, untested_since = ? WHERE app_id = ? AND container = ?",
            (offer.tag, offer.version, offer.bump, offer.blocked, skipped, now, info.error, offer.untested_tag,
             offer.untested_version, offer.untested_bump, since, app_id, container))  # fmt: skip
    return fresh


def _identifier(run: series.TagRun, app_id: str, key: str, repo: str, pinned: str, limited: set[str],
                prev: Any = None, spec: Any = None) -> series.Identify:  # fmt: skip
    """Return the ``identify`` callable of one container: the first release whose ``HEAD`` digest is the running one.

    One ``HEAD`` per release, newest first (``series.head_order`` caps them); a rate limit stops the search and
    leaves the running tag unidentified (its track offer is then manual only), unsettled so the next run retries.
    ``prev`` is the container's row: when its ``current_digest`` is the running one and an earlier run settled the
    search (a release in ``tag``, or ``tags_error = 'unidentified'``), that answer is reused without a ``HEAD``.
    """
    def identify(order: list[Any]) -> tuple[Any, bool]:
        if prev is not None and spec is not None and prev["current_digest"] == pinned:
            known = versions.parse(prev["tag"] or "", spec.scheme, spec.series)
            if known is not None:
                return known, True
            if prev["tags_error"] == "unidentified":
                return None, True
        settled = True
        for v in order:
            r = head(run.client, app_id, key, repo, v.tag, pinned, limited)
            if r.result == "up_to_date":
                return v, True
            if r.result == "error:rate_limited":
                return None, False
            if r.result.startswith("error:"):
                settled = False
        return None, settled

    return identify


def _adopted_release(rt: Any, run: series.TagRun, app_id: str, key: str, ref: dict[str, Any], spec: Any, repo: str,
                     pin_result: str, limited: set[str]) -> dict[str, Any]:  # fmt: skip
    """Name the release of a container that still runs its 1.x image; the ref's ``tag`` is never asked.

    The registry first: the pin's ``HEAD`` this run already sent, then one ``HEAD`` per release until a digest matches
    (the release the image's label names, then ``series.head_order``; at most ``IDENTIFY_HEADS`` with the pin's). Then
    the label itself, when it is a release of the series. Else ``running.UNKNOWN``. A settled answer is ``final``:
    it is kept in the ref and no later run asks again while the digest stays.
    """
    if pin_result == "up_to_date":
        return {"tag": spec.tag, "final": True}
    if (ref.get("release") or {}).get("final"):
        return ref["release"]
    u, listing, text = spec.update, run.listing(repo), running.image_label(rt, ref)
    settled = isinstance(listing, TagList) and text is not None and not pin_result.startswith("error:")
    pin = versions.parse(spec.tag, u.scheme, u.series)
    if isinstance(listing, TagList) and pin is not None:
        order = [v for v in series.head_order(listing.tags, pin, u) if v.tag != pin.tag]
        if text and (hint := versions.parse_bound(text, u.scheme)) is not None:  # tags of the labelled number, any suffix
            same = [v for t in listing.tags if (v := versions.parse(t, u.scheme, u.series)) and v.key[0] == hint.key[0]]
            same.sort(key=lambda v: (v.tag not in (text, f"v{text}", text.removeprefix("v")), -v.build))
            order = [*same[:2], *(v for v in order if v not in same[:2])]
        for v in order[: series.IDENTIFY_HEADS - 1]:
            r = head(run.client, app_id, key, repo, v.tag, ref["digest"], limited)
            if r.result == "up_to_date":
                return {"tag": v.tag, "final": True}
            if r.result.startswith("error:"):
                settled = False
                if r.result == "error:rate_limited":
                    break
    named = running.label_version(text, u)
    if named is not None and isinstance(listing, TagList):  # a version the registry never released names nothing
        listed = {v.key[0] for t in (*listing.tags, spec.tag) if (v := versions.parse(t, u.scheme, u.series))}
        if named.key[0] not in listed and (not listing.truncated or named.key[0] > max(listed, default=named.key[0])):
            named = None
    return {"tag": named.tag if named else running.UNKNOWN, "final": settled}


def _series_infos(rt: Any, app_id: str, dep: Any, run: series.TagRun, limited: set[str] | None = None,
                  heads: dict[str, str] | None = None,
                  releases: dict[str, dict[str, Any]] | None = None) -> dict[str, series.SeriesInfo]:  # fmt: skip
    """Run the version check of each container whose manifest has an ``update:`` block.

    A running tag outside the series (``latest``) is checked against the catalog pin (``series._track``). A container
    on its 1.x image is checked from the release it really is, which is added to ``releases`` (``heads``: the result
    of each container's digest check).
    """
    limited = set() if limited is None else limited
    infos: dict[str, series.SeriesInfo] = {}
    if follows_release(rt, app_id):
        return infos
    try:
        specs = manifest_for(rt, app_id).all_containers
    except (ValueError, KeyError, AttributeError):
        return infos
    rows = {r["container"]: r for r in rt.db.connection().execute(
        "SELECT container, tag, current_digest, tags_error FROM updates WHERE app_id = ?", (app_id,))}  # fmt: skip
    for key, ref in dep.image_refs.items():
        spec = specs.get(key)
        if spec is None or spec.update is None:
            continue
        if moved_to(rt, app_id, key, ref):
            infos[key] = series.SeriesInfo()  # clears an offer stored before the catalog moved
            continue
        repo, tag = update_source(rt, app_id, key, ref)
        if ref.get("v1"):
            found = _adopted_release(rt, run, app_id, key, ref, spec, repo, (heads or {}).get(key, "error:"), limited)
            if releases is not None:
                releases[key] = found
            infos[key] = series.check_adopted(
                run, repo, versions.parse(found["tag"], spec.update.scheme, spec.update.series), spec.update, spec.tag)
            continue
        infos[key] = series.check_series(run, repo, [tag], spec.update, pin=spec.tag,  # a newer pin is an update
                                         identify=_identifier(run, app_id, key, repo, ref["digest"], limited,
                                                              rows.get(key), spec.update))  # fmt: skip
    return infos


def _as_running(rt: Any, app_id: str, ref: dict[str, Any], r: CheckResult, releases: dict[str, dict[str, Any]],
                judged: bool) -> CheckResult:  # fmt: skip
    """Return the digest result with the running image's own tag (``runs``) where the check asked for another one.

    For a 1.x image the asked tag is the catalog's pin. Its digest is a digest move only when the running image is that
    release already; else the version offer stands for it (``judged``: there is one, or the tags were read). A
    container without an ``update:`` block has no version offer, so its digest offer always stays.
    """
    if not ref.get("v1"):
        return replace(r, runs=running.tag_of(rt, app_id, r.container, ref) or None)
    if r.container not in releases and r.result == "up_to_date":
        releases[r.container] = {"tag": r.tag, "final": True}
    release = releases.get(r.container) or ref.get("release") or {}
    out = replace(r, runs=running.release_tag({"release": release}))
    spec = running.spec_of(rt, app_id, r.container)
    if (judged and r.result == "available" and spec is not None and spec.update is not None
            and not running.at_pin({"release": release}, spec)):  # fmt: skip
        return replace(out, available_digest=None, result="up_to_date")
    return out


def check_app(rt: Any, app_id: str, *, client: Any = None, limited: set[str] | None = None,
              tag_run: series.TagRun | None = None) -> list[CheckResult]:  # fmt: skip
    """Check every container of the app's active deployment and store the results.

    ``limited`` collects registry hosts that answered 429 during this run; ``tag_run`` is the run's
    tag-listing cache and budget (a fresh one when the app is checked on its own).
    """
    client = client or make_client(rt)
    limited = set() if limited is None else limited
    if profile_of(rt, app_id) == "pinned":  # pinned: no registry request, no offer, no announcement
        return []
    infos: dict[str, series.SeriesInfo] = {}
    releases: dict[str, dict[str, Any]] = {}  # the release of each container on its 1.x image
    dep = records.active_deployment(rt.db, app_id)
    app = records.get_app(rt.db, app_id)
    results: list[CheckResult] = []
    if dep is not None and app is not None and app.installed and not follows_release(rt, app_id):
        for key, ref in dep.image_refs.items():
            (repo, tag), pinned = update_source(rt, app_id, key, ref), ref["digest"]
            if moved_to(rt, app_id, key, ref):  # nothing the old repository has can be applied before the redeploy
                results.append(CheckResult(app_id, key, repo, tag, pinned, None, REDEPLOY_FIRST, False))
                continue
            results.append(head(client, app_id, key, repo, tag, pinned, limited))
        heads = {r.container: r.result for r in results}
        infos = _series_infos(rt, app_id, dep, tag_run or series.TagRun(client), limited, heads, releases)
        judged = {k for k, i in infos.items() if not (i.deferred or i.failed)} | {
            r["container"] for r in rt.db.connection().execute(
                "SELECT container FROM updates WHERE app_id = ? AND available_tag IS NOT NULL", (app_id,))}
        results = [_as_running(rt, app_id, dep.image_refs[r.container], r, releases, r.container in judged)
                   for r in results]
    versions_fresh: list[tuple[str, series.Candidate]] = []
    try:
        with acquire(f"app:{app_id}", timeout=0, owner="update.check", paths=rt.paths):
            now = records.active_deployment(rt.db, app_id)
            if (now.id if now else None) != (dep.id if dep else None):
                return [CheckResult(r.app_id, r.container, r.image, r.tag, r.current_digest, None,
                                    "discarded", r.requested) for r in results]  # fmt: skip
            with rt.db.transaction() as conn:
                running.remember(conn, now, releases)
                fresh = _store(conn, app_id, results)
                versions_fresh = _store_series(conn, app_id, infos)
    except LockBusy:
        return [CheckResult(r.app_id, r.container, r.image, r.tag, r.current_digest, None,
                            BUSY, r.requested) for r in results]  # fmt: skip
    if profile_of(rt, app_id) in ANNOUNCING:  # a manual or pinned app's offers never announce
        for r in fresh:  # once per new digest, after the commit
            try:
                emit("update_available", app=app_id, container=r.container, image=r.image, tag=r.tag,
                     digest=r.available_digest, **_offer_link(rt, app_id, r.container, r.tag, None))  # fmt: skip
            except Exception:
                log.exception("update_available sink failed")
        images = {r.container: r for r in results}
        for container, offer in versions_fresh:  # once per new version, bump class in the text
            try:
                emit("update_available", app=app_id, container=container, image=images[container].image,
                     tag=offer.tag, version=offer.version, bump=offer.bump,
                     **_offer_link(rt, app_id, container, offer.tag, offer.version))  # fmt: skip
            except Exception:
                log.exception("update_available sink failed")
    return results


def _offer_link(rt: Any, app_id: str, container: str, tag: str | None, version: str | None) -> dict[str, str]:
    """Return the container's release-notes link as an ``update_available`` field, or nothing when it has none."""
    try:
        update = manifest_for(rt, app_id).all_containers[container].update
    except (ValueError, KeyError, AttributeError):
        return {}
    link = notes_link.fill(update.release_notes, tag, version) if update is not None else None
    return {"release_notes": link} if link else {}


def _prune_uninstalled(rt: Any) -> None:
    """Drop the rows of apps that are no longer installed."""
    installed = set(records.installed_apps(rt.db))
    with rt.db.transaction() as conn:
        for row in conn.execute("SELECT DISTINCT app_id FROM updates").fetchall():
            if row["app_id"] not in installed:
                conn.execute("DELETE FROM updates WHERE app_id = ?", (row["app_id"],))


def _oldest_tags_check(rt: Any, app_id: str) -> str:
    """Return the app's oldest ``tags_checked_at`` (empty, so first, when never listed)."""
    row = rt.db.connection().execute(
        "SELECT MIN(COALESCE(tags_checked_at, '')) AS t FROM updates WHERE app_id = ?", (app_id,)).fetchone()
    return (row["t"] if row else "") or ""


def _job(ctx: JobContext, params: dict[str, Any]) -> None:
    rt = ctx.runtime
    apps = [params["app"]] if params.get("app") else records.installed_apps(rt.db)
    client, limited = make_client(rt), set()
    tag_run = series.TagRun(client)
    apps = sorted(apps, key=lambda a: _oldest_tags_check(rt, a))  # oldest tags_checked_at first (the repo budget)
    sent = failed = 0
    broken: list[str] = []
    for app_id in apps:
        ctx.step(f"check {app_id}")  # the cancellation point between apps
        try:
            results = check_app(rt, app_id, client=client, limited=limited, tag_run=tag_run)
        except Exception as exc:  # one app never stops the check of the others; the job still fails at its end
            log.exception("the update check of %s failed", app_id)
            ctx.log(f"{app_id}: the check failed ({type(exc).__name__})")
            broken.append(app_id)
            continue
        for r in results:
            ctx.log(f"{app_id}/{r.container}: {r.result}")
            sent += r.requested
            failed += r.requested and r.result.startswith("error:")
    if not params.get("app"):
        _prune_uninstalled(rt)
    ctx.log(f"checked {len(apps)} app(s): {sent} request(s), {failed} failed")
    if params.get("scheduled"):  # a scheduled check that ends inside the window starts the auto-apply
        from stackhull.updates import apply  # apply imports this module

        try:
            apply.auto_apply_tick(rt)
        except Exception:
            log.exception("auto-apply after the scheduled check was not queued")
    if broken:
        raise CheckFailed(f"the check failed for {', '.join(broken)}; the other apps were checked")
    if sent and failed == sent:
        raise CheckFailed("every registry request failed")


def run_check(rt: Any, app: str | None = None, *, actor: str) -> int:
    """Queue ``update.check`` (one app or all) and return its id; one run at a time.

    While a check is queued or running, its id is returned instead of starting a second one.
    """
    params = {**({"app": app} if app else {}), **({"scheduled": True} if actor == "scheduler" else {})}
    try:
        return rt.runner.submit(KIND, params, app_id=app, actor=actor)
    except JobConflict:
        row = rt.db.connection().execute(
            "SELECT id FROM jobs WHERE kind = ? AND status IN ('queued','running') "
            "ORDER BY id LIMIT 1", (KIND,)).fetchone()  # fmt: skip
        if row is None:  # it finished between the two statements
            return rt.runner.submit(KIND, params, app_id=app, actor=actor)
        return int(row["id"])


def schedule_trigger(settings: Settings) -> Interval | None:
    """Return the ``updates.schedule`` interval (``None`` disables the schedule)."""
    minutes = interval_minutes(settings.updates.schedule)
    return None if minutes is None else Interval(minutes * 60, jitter=JITTER_SECONDS)


def register_schedule(scheduler: Any) -> None:
    """Schedule the digest check (every 6 hours by default); the actor is ``scheduler``."""
    scheduler.register("updates.check", schedule_trigger,
                       lambda rt: run_check(rt, actor="scheduler"))  # fmt: skip


register_kind(KIND, _job, locks=lambda params, rt: [], single_flight=True)
