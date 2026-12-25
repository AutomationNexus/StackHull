"""The event catalogue and the ``job_failed`` listener.

``emit`` is the public entry point; it rides the ``notify.SINKS`` seam earlier work packages
already call. Messages are built only from each event's allowlisted fields: a title, one
plain-language lead sentence, then the fields as ``key: value`` lines.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from stackhull import notify
from stackhull.core.jobs import JobEvent
from stackhull.core.redaction import redact
from stackhull.notify.transport import Message

log = logging.getLogger(__name__)

HOUR = 3600
FOREVER = None  # in-memory dedup lasts until the daemon restarts
_CLASS = re.compile(r"^[a-z0-9][a-z0-9_.:-]{0,39}$")
_CLASS_FIELDS = ("error", "reason")
_URL_FIELDS = ("release_notes",)  # a link: never cut at 120, kept whole up to the manifest's own cap
_URL = re.compile(r"^[\x21-\x7e]+$")
URL_CAP = 200
SPECIFIC = frozenset({"update_failed", "update_rolled_back", "cert_failed", "backup_failed"})


@dataclass(frozen=True)
class EventSpec:
    """One catalogue entry: how it reads, whether it is on by default, what it may carry."""

    name: str
    severity: str  # info | warning | error
    default_on: bool
    fields: tuple[str, ...]  # the allowlist, in body order
    title: str
    key: tuple[str, ...] = ("job_id",)  # fields that identify "the same" event
    window: float | None = FOREVER  # seconds a key stays suppressed; None = until restart
    leads: tuple[tuple[tuple[str, ...], str], ...] = ()  # the lead sentence: (fields it names, text), first match
    omit: tuple[str, ...] = ()  # allowlisted fields left out of the body: internal counters, no use to a reader


def _e(name: str, severity: str, default_on: bool, title: str, fields: str, key: str = "job_id",
       window: float | None = FOREVER, leads: tuple[tuple[str, str], ...] = (), omit: str = "") -> EventSpec:
    return EventSpec(name, severity, default_on, tuple(fields.split()), title, tuple(key.split()), window,
                     tuple((tuple(need.split()), text) for need, text in leads), tuple(omit.split()))


# Each ``leads`` entry is (the fields its sentence names, the sentence), most specific first: a message
# carries the first sentence whose fields it has, so a digest-only update never reads "from ? to ?".
EVENTS: dict[str, EventSpec] = {s.name: s for s in (
    _e("update_available", "info", False, "Update available: {app}",
       "app container image tag digest version bump release_notes", "app container digest version", leads=(
           ("app container version bump", "{app} ({container}) has a new version available: {version} ({bump} update)."),
           ("app container version", "{app} ({container}) has a new version available: {version}."),
           ("app container", "{app} ({container}) has a new image build available."),
           ("", "An app update is available."),
       )),  # fmt: skip
    _e("update_digest", "info", True, "Updates: {available} available, {safe} safe",
       "available safe manual week", "week", leads=(
           ("available safe manual week", "Update digest for the week of {week}: {available} available, "
            "{safe} safe to apply automatically, {manual} to apply by hand."),
           ("available safe manual", "Update digest: {available} available, {safe} safe to apply automatically, "
            "{manual} to apply by hand."),
           ("", "The weekly update digest is ready."),
       )),  # fmt: skip
    # {move} is the tag move (" v0.2.20 -> v0.2.21") when a version changed; empty for a digest-only update
    _e("update_applied", "info", True, "Update applied: {app}{move}",
       "app container old new old_tag new_tag release_notes job_id", leads=(
           ("app container old_tag new_tag", "{app} ({container}) was updated from {old_tag} to {new_tag}."),
           ("app container", "{app} ({container}) was updated to a new image build."),
           ("app", "{app} was updated."),
           ("", "An app was updated."),
       )),  # fmt: skip
    _e("update_failed", "error", True, "Update failed: {app}", "app error reason job_id", leads=(
        ("app error reason", "Updating {app} failed ({error}: {reason})."),
        ("app error", "Updating {app} failed ({error})."),
        ("app", "Updating {app} failed."),
        ("", "An app update failed."),
    )),
    _e("update_rolled_back", "warning", True, "Update rolled back: {app}", "app reason job_id", leads=(
        ("app reason", "The update of {app} failed ({reason}) and was rolled back to the previous version."),
        ("app", "The update of {app} failed and was rolled back to the previous version."),
        ("", "An update failed and was rolled back to the previous version."),
    )),
    _e("cert_renewed", "info", True, "Certificate renewed: {name}", "name version job_id", "name version", leads=(
        ("name version", "The certificate for {name} was renewed (certificate version {version})."),
        ("name", "The certificate for {name} was renewed."),
        ("", "A certificate was renewed."),
    )),
    _e("cert_failed", "error", True, "Certificate failed: {name}", "name job_id", "name", 6 * HOUR, leads=(
        ("name", "Renewing the certificate for {name} failed."),
        ("", "A certificate renewal failed."),
    )),
    _e("cert_verify_failed", "error", True, "Certificate not served: {name}", "name endpoint version job_id",
       "name version endpoint", leads=(
           ("name endpoint", "The certificate for {name} is not in use at {endpoint} yet."),
           ("name", "The certificate for {name} is not being served as expected."),
           ("", "A certificate is not being served as expected."),
       )),  # fmt: skip
    _e("backup_failed", "error", True, "Backup failed", "app error job_id", leads=(
        ("app error", "The backup of {app} failed: {error}."),
        ("app", "The backup of {app} failed."),
        ("error", "A backup failed: {error}."),
        ("", "A backup failed."),
    )),
    _e("backup_stale", "error", True, "Backups need attention", "since", "since", leads=(  # one per occurrence
        ("", "The newest backup failed, or no backup has completed in the last 48 hours. Open the Backups page."),
    ), omit="since"),
    _e("health_failed", "error", True, "App unhealthy: {app}", "app container", "app", HOUR, leads=(
        ("app container", "{app} ({container}) is not passing its health check."),
        ("app", "{app} is not passing its health check."),
        ("", "An app is not passing its health check."),
    )),
    _e("docker_unreachable", "error", True, "Docker daemon is unreachable", "state episode", "episode", HOUR, leads=(
        ("", "StackHull cannot reach the Docker daemon; apps cannot be checked or managed until it is back."),
    ), omit="state episode"),  # the lead says it all; the episode counter is internal dedup bookkeeping
    _e("link_error", "warning", True, "Link broken: {consumer} to {provider}",
       "consumer provider capability job_id", "consumer provider capability", HOUR, leads=(
           ("consumer provider capability", "The link from {consumer} to {provider} is broken ({capability})."),
           ("consumer provider", "The link from {consumer} to {provider} is broken."),
           ("", "A link between two apps is broken."),
       )),  # fmt: skip
    _e("app_login_off", "warning", True, "App login is off: {app}", "app", "app", HOUR, leads=(
        ("app", "{app}'s own login appears to be off, so StackHull put its sign-in guard back in front of it."),
        ("", "An app's own login appears to be off, so StackHull put its sign-in guard back in front of it."),
    )),
    _e("app_login_ready", "info", False, "App login ready: {app}", "app", "app", HOUR, leads=(
        ("app", "{app}'s own login works now, so StackHull moved it off the sign-in guard."),
        ("", "An app's own login works now, so StackHull moved it off the sign-in guard."),
    )),
    _e("vpn_ipv6_drop", "warning", True, "Tunnel drops IPv6: {tunnel}", "tunnel app", "tunnel", leads=(
        ("tunnel app", "The VPN tunnel {tunnel} is dropping IPv6 traffic (affects {app})."),
        ("tunnel", "The VPN tunnel {tunnel} is dropping IPv6 traffic."),
        ("", "A VPN tunnel is dropping IPv6 traffic."),
    )),
    _e("forward_needed", "warning", True, "Port forward needed: {app} {port}/{proto}", "app port proto need",
       "app port proto", 24 * HOUR, leads=(
           ("app port proto need", "A port forward for {app} ({port}/{proto}) is {need}."),
           ("app port proto", "A port forward for {app} ({port}/{proto}) needs attention."),
           ("", "A port forward needs attention."),
       )),  # fmt: skip
    _e("forward_broken", "warning", True, "Port forward broken: {app} {port}/{proto}", "app port proto break_id",
       "app port proto break_id", leads=(  # break_id = the forward.broken row: each break is sent once
           ("app port proto", "The port forward for {app} ({port}/{proto}) stopped working."),
           ("", "A port forward stopped working."),
       ), omit="break_id"),  # fmt: skip
    _e("job_failed", "error", True, "Job failed: {kind}", "kind app job_id changes_in", leads=(
        ("kind changes_in", "The {kind} job did not finish: the rollback was cut off, and the newer version runs on the "
         "database from before the update. The changes made since then are only in {changes_in} in StackHull's state "
         "folder."),
        ("kind app", "The {kind} job for {app} failed."),
        ("kind", "The {kind} job failed."),
        ("", "A background job failed."),
    )),
    _e("self_update", "info", True, "StackHull updated", "version", "version", leads=(
        ("version", "StackHull was updated to {version}."),
        ("", "StackHull was updated."),
    )),
    _e("self_update_available", "info", True, "StackHull {version} is available", "version current bump",
       "version", leads=(  # once per version (selfupdate/notices.state also survives a restart)
           ("version current bump", "StackHull {version} is available; you are running {current} ({bump} update)."),
           ("version current", "StackHull {version} is available; you are running {current}."),
           ("version", "StackHull {version} is available."),
           ("", "A new StackHull version is available."),
       )),  # fmt: skip
    _e("vpn_self_heal", "warning", True, "Shared VPN repair started: {tunnel}", "tunnel stuck job_id", "tunnel",
       HOUR, leads=(
           ("tunnel stuck", "Apps stuck off the shared VPN tunnel {tunnel}: {stuck}. StackHull started a repair job."),
           ("tunnel", "Apps are stuck off the shared VPN tunnel {tunnel}. StackHull started a repair job."),
           ("", "Apps are stuck off the shared VPN tunnel. StackHull started a repair job."),
       )),  # fmt: skip
    _e("vpn_self_heal_gave_up", "error", True, "Shared VPN self-heal gave up: {tunnel}", "tunnel stuck", "tunnel",
       HOUR, leads=(
           ("tunnel stuck", "Automatic repair of the shared VPN tunnel {tunnel} gave up; still stuck: {stuck}."),
           ("tunnel", "Automatic repair of the shared VPN tunnel {tunnel} gave up after repeated attempts."),
           ("", "Automatic repair of the shared VPN tunnel gave up after repeated attempts."),
       )),  # fmt: skip
    _e("vpn_outside", "error", True, "App ran outside its VPN: {app}", "app", "app", HOUR, leads=(
        ("app", "{app} ran outside its VPN although its VPN is on. StackHull stopped it. Redeploy it to start it again "
         "inside the VPN."),
        ("", "An app ran outside its VPN although its VPN is on. StackHull stopped it."),
    )),
    _e("vpn_boot_down", "error", True, "VPN apps are stopped: {tunnel} is not healthy", "tunnel stopped",
       "tunnel", HOUR, leads=(
           ("tunnel stopped", "The shared VPN tunnel {tunnel} is not healthy, so these apps stay stopped: {stopped}. "
            "They start again when the tunnel is healthy."),
           ("tunnel", "The shared VPN tunnel {tunnel} is not healthy, so its apps stay stopped."),
           ("", "The shared VPN tunnel is not healthy, so its apps stay stopped."),
       )),  # fmt: skip
    _e("switch_parked", "info", True, "Switched: {from_app} to {to_app}", "from_app to_app window_end job_id", leads=(
        ("from_app to_app window_end", "The switch from {from_app} to {to_app} is done; "
         "{from_app} is parked until {window_end}."),
        ("from_app to_app", "The switch from {from_app} to {to_app} is done; {from_app} is parked."),
        ("", "An app switch is parked."),
    )),  # fmt: skip
    _e("role_migration_failed", "warning", True, "Stalwart role permissions could not be migrated: {app}",
       "app attempts", "app", 24 * HOUR, leads=(  # one per host per day; the doctor keeps showing it
           ("app attempts", "Stalwart's role permissions for {app} could not be migrated ({attempts} attempts so far)."),
           ("app", "Stalwart's role permissions for {app} could not be migrated."),
           ("", "Stalwart's role permissions could not be migrated."),
       )),  # fmt: skip
    _e("credential_rejected", "warning", True, "Stored credential refused: {app} {name}", "app name status",
       "app name", 24 * HOUR, leads=(  # #31: an automatic credentials check; the value never travels
           ("app name status", "The stored {name} credential for {app} was refused (status {status})."),
           ("app name", "The stored {name} credential for {app} was refused."),
           ("", "A stored credential was refused."),
       )),  # fmt: skip
)}


def _value(key: str, value: Any) -> str | None:
    """Return a short, redacted scalar, or ``None`` when the value must not be sent."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    text = " ".join(redact(str(value)).split())
    if key in _URL_FIELDS:  # a link cut at 120 is useless: https, printable ASCII, at most the manifest's cap
        ok = text.startswith("https://") and len(text) <= URL_CAP and _URL.match(text) is not None
        return text if ok else None
    text = text[:120]
    if key in _CLASS_FIELDS and not _CLASS.match(text):
        return "error"  # free text from an exception or an app never goes out
    if text.startswith("sha256:") and len(text) > 19:
        text = text[:19]
    return text or None


def payload(event: str, data: dict[str, Any]) -> dict[str, str]:
    """Return the allowlisted, cleaned fields of ``data`` for ``event``."""
    spec = EVENTS[event]
    out = {}
    for key in spec.fields:
        if key in data and (v := _value(key, data[key])) is not None:
            out[key] = v
    return out


def dedup_key(event: str, fields: dict[str, str]) -> str:
    """Return the identity of one occurrence; a missing ``version`` falls back to the job id."""
    spec = EVENTS[event]
    parts = [fields.get(k) or (f"job:{fields.get('job_id', '')}" if k == "version" else "") for k in spec.key]
    return "|".join(parts)


class _Blank(dict):
    """Format map for a title or a lead sentence: a field it names but the event lacks renders as nothing."""

    def __missing__(self, key: str) -> str:
        return ""


def _title_fields(fields: dict[str, str]) -> dict[str, str]:
    """Return what a title template may use: the allowlisted fields, "?" for an absent name, and the optional tag move."""
    out = _Blank({k: "?" for k in ("app", "name", "kind", "consumer", "provider", "tunnel", "port", "proto")})
    out.update(fields)
    old, new = fields.get("old_tag"), fields.get("new_tag")
    out["move"] = f" {old} -> {new}" if old and new else ""  # only a version move has both tags
    return out


def _lead(spec: EventSpec, fields: dict[str, str]) -> tuple[str, tuple[str, ...]]:
    """Return the first lead sentence whose fields the message all has, and the fields that sentence names."""
    for need, text in spec.leads:
        if all(k in fields for k in need):
            return text.format_map(_Blank(fields)), need
    return "", ()


def build(event: str, data: dict[str, Any], panel_url: str | None = None) -> Message:
    """Title, a plain-language lead sentence and the remaining allowlisted fields, run through the redactor.

    A field the lead sentence already names is not repeated below it; ``omit`` fields are never shown.
    """
    spec = EVENTS[event]
    fields = payload(event, data)
    title = spec.title.format_map(_title_fields(fields))
    lead, named = _lead(spec, fields)
    detail = "\n".join(f"{k}: {v}" for k, v in fields.items() if k not in named and k not in spec.omit)
    body = "\n\n".join(part for part in (lead, detail) if part)
    return Message(redact(title), redact(body), spec.severity, panel_url)


def emit(event: str, **fields: Any) -> None:
    """Send ``event`` to the registered sinks; returns at once and never raises."""
    try:
        if event not in EVENTS:
            log.warning("unknown notification event %r dropped", event)
            return
        notify.emit(event, **fields)
    except Exception:
        log.exception("emitting %s failed", event)


def job_listener(runner: Any) -> Callable[[JobEvent], None]:
    """Return a ``JobRunner`` listener: one ``job_failed`` per failed job that had no specific event."""

    def listen(ev: JobEvent) -> None:
        if ev.type != "status" or ev.data.get("status") != "failed":
            return  # cancelled and interrupted jobs are not failures to report
        if SPECIFIC & set(ev.data.get("emitted") or ()):
            return
        extra: dict[str, Any] = {}
        try:
            rec = runner.get(ev.job_id)
            extra = {"kind": rec.kind, "app": rec.app_id}
        except Exception:
            log.debug("job %s: record unavailable for job_failed", ev.job_id)
        emit("job_failed", job_id=ev.job_id, **{k: v for k, v in extra.items() if v})

    return listen
