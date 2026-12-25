"""Credentials of an app: list, reveal, rotate, re-harvest, set, and forget once the app is removed.

No response, log line, job parameter or activity row carries a value, except the one reveal answer.
Every answer is ``Cache-Control: no-store`` (the API middleware does it; the reveal sets it too).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from stackhull.api.auth import require_recent_reauth
from stackhull.api.deps import get_runtime
from stackhull.api.errors import ApiError, ErrorCode
from stackhull.api.routers.apps import JobAccepted, _not_migrating, accepted, require_no_update
from stackhull.apps import custom, vpn
from stackhull.apps.manifest import ID_RE, secret_label
from stackhull.apps.registry import RegistryError
from stackhull.core import activity, naming
from stackhull.core.limitedread import read_regular
from stackhull.core.locks import LockBusy, acquire
from stackhull.core.secrets import SYSTEM_NAMESPACES
from stackhull.lifecycle import credentials_verify, options, records, rotate, switch_state
from stackhull.links import reconcile
from stackhull.links.harvest import qbit_get, qbit_verify
from stackhull.migrate import v1_probes, v1_reader
from stackhull.migrate.ledger import UNFINALIZED, Ledger, migration_root
from stackhull.migrate.reports import get_report, latest_report
from stackhull.render.compose import config_dir

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")  # the full path lives on the router; see app.ROUTERS
Runtime = Annotated[Any, Depends(get_runtime)]
SENSITIVE = {"x-sensitive": True}
QBIT_CONF = "qBittorrent/qBittorrent.conf"
QBIT_USER, QBIT_DEFAULT_USER = "Username", "admin"  # qBittorrent's own default when the conf has none
# The secrets ``_verify_current`` checks against v1's own config: the only ones ``current`` takes before the first
# apply. Any other secret of a not-installed app still needs an unfinalized run.
OFFLINE_CHECKED = {("qbittorrent", "webui_password"), ("qbittorrent", "webui_username")}


class LinkUse(BaseModel):
    """A link that carries this secret to its consumer."""

    consumer: str
    capability: str
    mode: Literal["auto", "manual", "off"]  # only an ``auto`` link gets a new value by itself


class CredentialCheckOut(BaseModel):
    """The latest ``credentials.verify`` answer for one secret: a verdict, a reason keyword and the check job."""

    verdict: Literal["accepted", "rejected", "unknown"]
    reason: str
    status: str | None = None  # the HTTP status class of the reply, e.g. ``4xx``
    at: str
    job_id: int | None = None  # #31: the check that wrote this row, so a caller can tell it from an earlier one


class CredentialOut(BaseModel):
    """One secret: its facts, never its value."""

    name: str
    label: str  # the human name (manifest ``label`` or the default for the secret name)
    kind: str
    harvest: str
    rotatable: bool
    set: bool
    rotated_at: str | None
    links: list[LinkUse]
    derived_from: str | None
    in_use: bool | None = None  # known live (true), known not (false: the app kept its own), unknown (null)
    source: str | None = None  # who wrote the value (core.secrets.SOURCES); null = unrecorded
    verified_at: str | None = None  # when a login last decided ``in_use`` (accepted or rejected)
    last_check: CredentialCheckOut | None = None  # the latest check of the stored value, whatever its verdict


class CredentialsOut(BaseModel):
    """All the secrets an app's manifest declares."""

    app: str
    credentials: list[CredentialOut]
    verifiable: bool = False  # the app can check its stored values with one login


class Revealed(BaseModel):
    """The one answer that carries a value."""

    name: str
    value: str
    in_use: bool | None = None  # false = not the app's current value (it kept its own)


class SecretIn(BaseModel):
    """``current`` stores what the app already uses; ``reset`` makes the app use this value."""

    model_config = ConfigDict(extra="forbid")
    value: SecretStr
    action: Literal["current", "reset"]


class SecretSaved(BaseModel):
    """The result of a ``PUT``; ``job_id`` is the reset job for ``reset``, the queued credential check for ``current``."""

    app: str
    secret: str
    action: str
    job_id: int | None


def _refuse_owned(spec: Any, app_id: str, name: str) -> None:
    """Refuse to set or read back a secret StackHull generates and keeps itself (``backfill``): 409."""
    if rotate.owned(spec):
        raise ApiError(ErrorCode.CONFLICT, rotate.owned_message(app_id, name))


def _spec(rt: Any, app_id: str, name: str, *, installed: bool = True) -> tuple[Any, Any]:
    m = rt.registry.get(app_id)  # RegistryError -> 404
    try:
        spec = rotate.spec_of(m, name)
    except KeyError:
        raise ApiError(ErrorCode.NOT_FOUND, f"{app_id} has no secret {name}") from None
    rec = records.get_app(rt.db, app_id)
    if installed and (rec is None or not rec.installed):
        raise ApiError(ErrorCode.CONFLICT, f"{app_id} is not installed")
    if spec.kind == "derived":
        raise ApiError(ErrorCode.DERIVED_SECRET, f"{name} is derived from {spec.from_}; change that one instead",
                       {"derived_from": spec.from_})  # fmt: skip
    return m, spec


def _plan_entry(report: dict[str, Any] | None, app_id: str) -> dict[str, Any] | None:
    return next((a for a in (report or {}).get("plan", {}).get("apps", []) if a.get("app_id") == app_id), None)


def _installed(rt: Any, app_id: str) -> bool:
    rec = records.get_app(rt.db, app_id)
    return rec is not None and rec.installed


def _migrating(rt: Any, app_id: str) -> dict[str, Any] | None:
    """Return the plan entry of ``app_id`` when an unfinalized migration run is cutting it over."""
    if _installed(rt, app_id):
        return None
    led = Ledger.newest(rt.paths.root)
    if led is None or led.state not in UNFINALIZED:
        return None
    return _plan_entry(get_report(rt.db, led.data.get("report_id") or ""), app_id)


def _no_run(root: Any) -> bool:
    """Return True when no migration run exists; a run whose ledger cannot be read still counts as one."""
    try:
        return not any((p / "ledger.json").exists() for p in migration_root(root).iterdir())
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _before_apply(rt: Any, app_id: str, name: str) -> dict[str, Any] | None:
    """Return the plan entry of ``app_id`` when no migration run exists and the newest dry-run report lists it.

    Only for the secrets in ``OFFLINE_CHECKED``, whose value is then checked against v1's config.
    """
    if (app_id, name) not in OFFLINE_CHECKED or _installed(rt, app_id) or not _no_run(rt.paths.root):
        return None
    return _plan_entry(latest_report(rt.db), app_id)


def _need_rotatable(rt: Any, spec: Any, app_id: str) -> None:
    if not rotate.rotatable(spec, rotate.has_rotate_hook(rt, app_id)):
        raise ApiError(ErrorCode.NOT_ROTATABLE, f"{app_id}.{spec.name} cannot be rotated by StackHull")
    if spec.harvest == "readback":
        raise ApiError(ErrorCode.CONFLICT, f"{spec.name} is made by the app: rotate it inside the app, then Re-harvest")


def _no_pending(rt: Any, m: Any) -> None:
    """Refuse a rotation while the app is pending a redeploy: its re-render would apply the change too.

    The message names a container a StackHull update added when that is a cause, else the saved options.
    """
    if not options.has_pending(rt, m):
        return
    active = records.active_deployment(rt.db, m.id)
    new = options.new_containers(options.running_manifest(rt, m), active) if active is not None else []
    if new:
        raise ApiError(ErrorCode.CONFLICT, f"{m.id}: its new definition adds {', '.join(new)}, not deployed yet; "
                                           f"redeploy it first ({naming.cmd('redeploy', m.id)})")  # fmt: skip
    raise ApiError(ErrorCode.CONFLICT, f"{m.id} has option changes not deployed yet; redeploy it first")


@router.get("/apps/{app_id}/credentials", response_model=CredentialsOut)
def list_credentials(app_id: str, rt: Runtime) -> dict[str, Any]:
    """List the app's secrets (facts only: no value characters)."""
    m = rt.registry.get(app_id)
    meta = {s.name: s for s in rt.secrets.list()}
    rows = [r for r in reconcile.rows(rt, app_id) if r["provider"] == app_id]
    checks = credentials_verify.last_checks(rt.db, app_id)
    hook = rotate.has_rotate_hook(rt, app_id)
    out = []
    for s in m.secrets:
        full = f"{app_id}.{s.name}"
        carried = {p.capability for p in m.provides if p.auth and p.auth.secret == s.name}
        out.append({
            "name": s.name, "label": secret_label(s.name, s.label), "kind": s.kind, "harvest": s.harvest,
            "rotatable": rotate.rotatable(s, hook),
            "set": full in meta, "rotated_at": meta[full].rotated_at if full in meta else None,
            "in_use": meta[full].in_use if full in meta else None,
            "source": meta[full].source if full in meta else None,
            "verified_at": meta[full].verified_at if full in meta else None,
            "last_check": _check(checks.get(s.name)) if full in meta else None,
            "links": [{"consumer": r["consumer"], "capability": r["capability"], "mode": r["mode"]}
                      for r in rows if r["capability"] in carried],
            "derived_from": s.from_,
        })  # fmt: skip
    return {"app": app_id, "credentials": out, "verifiable": credentials_verify.has_verifier(rt, app_id)}


def _check(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row or row.get("verdict") not in ("accepted", "rejected", "unknown") or not isinstance(row.get("reason"), str):
        return None
    return {
        "verdict": row["verdict"],
        "reason": row["reason"],
        "status": row.get("status"),
        "at": row["ts"],
        "job_id": row.get("job_id"),
    }


@router.post("/apps/{app_id}/credentials/verify", response_model=JobAccepted)
def verify_app_credentials(app_id: str, rt: Runtime, response: Response) -> dict[str, int]:
    """Queue a check of the app's stored values: one login each against the running app.

    An equal or wider manual check already queued is reused. A manual check makes one fresh attempt even
    for a value already refused (automatic runs never retry one). Never a value in the answer, log or activity.
    """
    _not_migrating(rt)
    rt.registry.get(app_id)  # RegistryError -> 404
    if not _installed(rt, app_id):
        raise ApiError(ErrorCode.CONFLICT, f"{app_id} is not installed")
    if not credentials_verify.has_verifier(rt, app_id):
        raise ApiError(ErrorCode.CONFLICT, f"{app_id} has no credential check")
    return accepted(response, credentials_verify.request(rt, app_id, actor="operator", manual=True))


@router.post("/credentials/verify", response_model=JobAccepted)
def verify_all_credentials(rt: Runtime, response: Response) -> dict[str, int]:
    """Queue a check of every installed app's stored values; a queued one is reused."""
    _not_migrating(rt)
    return accepted(response, credentials_verify.request(rt, None, actor="operator", manual=True))


@router.post("/apps/{app_id}/credentials/{name}/reveal", response_model=Revealed,
             dependencies=[Depends(require_recent_reauth)], openapi_extra=SENSITIVE)  # fmt: skip
def reveal(app_id: str, name: str, rt: Runtime, response: Response) -> dict[str, Any]:
    """Show one value after a fresh password confirmation; the audit row names the secret only."""
    _spec(rt, app_id, name)
    if not rt.secrets.exists(f"{app_id}.{name}"):
        raise ApiError(ErrorCode.NOT_FOUND, f"{app_id}.{name} has no value yet")
    value = rt.secrets.get(f"{app_id}.{name}").reveal()
    activity.record(rt.db, actor="operator", action="secret.reveal", target=app_id, detail={"name": name})
    response.headers["Cache-Control"] = "no-store"
    meta = rt.secrets.meta(f"{app_id}.{name}")
    return {"name": name, "value": value, "in_use": meta.in_use if meta else None}


@router.post("/apps/{app_id}/credentials/{name}/rotate", response_model=JobAccepted,
             dependencies=[Depends(require_recent_reauth)], openapi_extra=SENSITIVE)  # fmt: skip
def rotate_credential(app_id: str, name: str, rt: Runtime, response: Response) -> dict[str, int]:
    """Queue a rotation: a new generated value, the app restarted and proven healthy with it."""
    m, spec = _spec(rt, app_id, name)
    _need_rotatable(rt, spec, app_id)
    _no_pending(rt, m)
    job = rt.runner.submit("secret.rotate", {"app": app_id, "secret": name}, app_id=app_id, actor="operator")
    activity.record(rt.db, actor="operator", action="secret.rotate", target=app_id, detail={"name": name})
    return accepted(response, job)


@router.post("/apps/{app_id}/credentials/{name}/reharvest", response_model=JobAccepted)
def reharvest(app_id: str, name: str, rt: Runtime, response: Response) -> dict[str, int]:
    """Queue a re-read of a ``readback`` secret from the running app."""
    _, spec = _spec(rt, app_id, name)
    _refuse_owned(spec, app_id, name)
    if spec.harvest != "readback":
        raise ApiError(ErrorCode.CONFLICT, f"{name} is not read back from the app")
    job = rt.runner.submit("secret.reharvest", {"app": app_id, "secret": name}, app_id=app_id, actor="operator")
    return accepted(response, job)


def _verify_current(rt: Any, m: Any, name: str, value: str, v1: dict[str, Any] | None = None) -> str | None:
    """Return why ``value`` is not what the app uses, for the apps whose store allows an offline check.

    ``v1`` is the migration plan entry of an app not yet cut over: its v1 config mounts are read instead.
    The username is checked against v1's config only: it must equal ``QBIT_USER``, or qBittorrent's
    default ``admin`` when the conf has none. An installed app's username has no check.
    """
    if m.id != "qbittorrent" or name not in ("webui_password", "webui_username"):
        return None
    if name == "webui_username" and v1 is None:
        return None
    what = "password" if name == "webui_password" else "username"
    if v1 is not None:
        text = v1_probes.read_text([Path(p) for p in v1.get("config_mounts", {}).values()], v1_probes.QBIT_CONF)
    else:
        cfg = config_dir(m, rt.settings.paths.config_root, records.get_app(rt.db, m.id).options)
        try:
            text = read_regular(Path(cfg) / QBIT_CONF, 16 << 20).decode("utf-8", "replace")
        except (OSError, TypeError):
            text = None
    if text is None:
        return f"qBittorrent's config is not readable, so the {what} cannot be checked"
    if name == "webui_username":  # the message never names the expected value
        return None if value == (qbit_get(text, QBIT_USER) or QBIT_DEFAULT_USER) else "that is not qBittorrent's current WebUI username"
    stored = qbit_get(text, "Password_PBKDF2")
    if stored is None:
        return "qBittorrent has no WebUI password to check against"
    return None if qbit_verify(value, stored) else "that is not qBittorrent's current WebUI password"


@router.put("/apps/{app_id}/secrets/{name}", response_model=SecretSaved,
            dependencies=[Depends(require_recent_reauth)], openapi_extra=SENSITIVE)  # fmt: skip
def put_secret(app_id: str, name: str, body: SecretIn, rt: Runtime, response: Response) -> dict[str, Any]:
    """Store the value the app already uses (``current``) or make the app use a new one (``reset``).

    ``current`` also works for an app a migration run is cutting over (not yet installed).
    """
    # also before the first apply, for qBittorrent's WebUI username and password, when no run
    # exists and the newest dry-run report lists the app. Both paths check the value against v1's config.
    v1 = (_migrating(rt, app_id) or _before_apply(rt, app_id, name)) if body.action == "current" else None
    m, spec = _spec(rt, app_id, name, installed=v1 is None)
    _refuse_owned(spec, app_id, name)  # neither its current value nor a chosen one: only a generated rotation
    require_no_update(rt, app_id)
    value = body.value.get_secret_value()
    if not value or len(value) > 512 or any(c in value for c in "\0\r\n"):
        raise ApiError(ErrorCode.VALIDATION_ERROR, "invalid secret value",
                       {"errors": [{"loc": ["value"], "msg": "must be 1-512 characters on one line", "type": "value_error"}]})  # fmt: skip
    job = None

    def audit() -> None:
        activity.record(rt.db, actor="operator", action="secret.set", target=app_id,
                        detail={"name": name, "action": body.action})  # fmt: skip

    if body.action == "current":
        if why := _verify_current(rt, m, name, value, v1):
            raise ApiError(ErrorCode.VALIDATION_ERROR, "invalid secret value",
                           {"errors": [{"loc": ["value"], "msg": why, "type": "value_error"}]})  # fmt: skip
        rotate.store_current(rt, m, name, value, audit=audit)
        # #31: check the stored value against the running app at once (one login, like the panel's Check);
        # job_id lets the caller follow it. A check that cannot be queued never undoes the store.
        if v1 is None and credentials_verify.has_verifier(rt, app_id):
            try:
                job = credentials_verify.request(rt, app_id, actor="operator", manual=True)
            except Exception:
                log.warning("credentials verify of %s after a stored value not queued", app_id, exc_info=True)
    else:
        _need_rotatable(rt, spec, app_id)
        _no_pending(rt, m)
        token = rotate.hold(value)
        try:
            job = rt.runner.submit("secret.rotate", {"app": app_id, "secret": name, "pending": token},
                                   app_id=app_id, actor="operator")  # fmt: skip
        except BaseException:
            rotate.drop(token)
            raise
        accepted(response, job)
        audit()
    return {"app": app_id, "secret": name, "action": body.action, "job_id": job}


# -- forget: the stored secrets of an app that is gone --------------------------------------

FORGET_MAX = 200  # far more secrets than one app stores
FORGET_KIND = "secret.forget"  # the activity action and the lock owner
FORGET_BLOCKING_SWITCH = (*switch_state.ACTIVE, "rolled_back")  # a rollback or finalize still needs its secrets
# Job kinds that may write or read any app's secrets under another app id (or none): an install of a plan, a switch
# (queued before its switch row exists, ``app`` is the target and ``from`` the source), a switch rollback or
# finalize (only a switch id), a v1 migration step (a dry run too) and a host rename. Any of them queued or running
# refuses a forget; an install refuses with its own message.
FORGET_BLOCKING_KINDS = frozenset({
    "app.switch", "app.switch.rollback", "app.switch.finalize", "migrate.dryrun",
    "migrate.apply", "migrate.rollback", "migrate.finalize", "migration.host_rename",
})  # fmt: skip
FORGET_PARAM_KEYS = ("app", "from", "to")  # a job's params naming an app under another job app id
# The app ids StackHull 1.x (v1) stored secrets for: a migration copies them with no owner (``s03_secrets``), so an
# app this release no longer ships keeps them under ``<id>.<name>`` with nothing else naming the app.
V1_APP_IDS = frozenset({r.new_name.split(".", 1)[0] for r in v1_reader.SECRET_MAP} | v1_probes.KEY_APPS) - SYSTEM_NAMESPACES


class ForgettableOut(BaseModel):
    """The names of the secrets a forget of ``app`` deletes now (never a value)."""

    app: str
    names: list[str]


class ForgetIn(BaseModel):
    """The names to delete: the list the operator confirmed."""

    model_config = ConfigDict(extra="forbid")

    names: list[Annotated[str, Field(max_length=128)]] = Field(min_length=1, max_length=FORGET_MAX)


class ForgottenOut(BaseModel):
    """What a forget deleted; ``skipped`` counts the names sent that are not a stored secret of the app now."""

    app: str
    removed: list[str]
    skipped: int


def _known(rt: Any, app_id: str) -> bool:
    """Return whether ``app_id`` is an app: a row in ``apps``, a definition in the registry, or a secret it owns.

    Also an app whose secrets a v1 migration copied with no owner (``V1_APP_IDS``, never a system namespace).
    """
    if app_id in V1_APP_IDS or records.get_app(rt.db, app_id) is not None:
        return True
    try:
        rt.registry.get(app_id)
    except RegistryError:
        return any(s.owner_app == app_id for s in rt.secrets.list())
    return True


def forgettable(rt: Any, app_id: str) -> list[str]:
    """Return the stored secrets of ``app_id``, sorted: owned by it, or named ``<app_id>.<name>`` with no owner.

    Empty for an id that is not an app (``_known``) or is one of StackHull's own namespaces (``SYSTEM_NAMESPACES``:
    ``auth.``, ``cloudflare.``, ``manager.`` ...), so a forget never reaches a core secret. App ids never hold a dot,
    so the name prefix never reaches another app's secrets. Works for an app this release no longer ships.
    """
    if app_id in SYSTEM_NAMESPACES or not _known(rt, app_id):
        return []
    prefix = f"{app_id}."
    return sorted(s.name for s in rt.secrets.list()
                  if s.owner_app == app_id or (s.owner_app is None and s.name.startswith(prefix)))  # fmt: skip


def _forget_refusal(rt: Any, app_id: str, *, ignore_pending_migration: bool = False) -> str | None:
    """Return why the secrets of ``app_id`` must stay, or None when nothing will read them again.

    ``ignore_pending_migration`` skips only the check for a 1.x dry run no migration has applied yet.
    """
    if app_id == vpn.SHARED_ID:
        return "these are the shared VPN tunnel's credentials, not an app's"
    if app_id in SYSTEM_NAMESPACES:
        return f"{app_id!r} names StackHull's own secrets, not an app's; they are never forgotten"
    if _installed(rt, app_id):
        return f"{app_id} is installed; remove it first ({naming.cmd('remove', app_id)})"
    if custom.row_of(rt.db, app_id) is not None:
        return f"{app_id} is a custom app whose definition still uses these secrets; delete the definition first"
    if why := _job_refusal(rt, app_id):
        return why
    if any(app_id in (sw.from_app, sw.to_app) for sw in switch_state.list_(rt.db)
           if sw.state in FORGET_BLOCKING_SWITCH):  # fmt: skip
        return f"a switch involving {app_id} can still be rolled back or finalized; finish it first"
    if _migrating(rt, app_id) is not None:
        return f"an unfinished migration is cutting {app_id} over; finalize or roll it back first"
    if (not ignore_pending_migration and _no_run(rt.paths.root)
            and _plan_entry(latest_report(rt.db), app_id) is not None):  # fmt: skip
        return (f"the pending 1.x migration (its newest dry run) lists {app_id} and still needs these secrets; "
                f"migrate first, or if you will not: {naming.cmd('credentials', 'forget', app_id)} "
                "--ignore-pending-migration")  # fmt: skip
    return None


def _named(params_json: str | None, app_id: str) -> bool:
    """Return whether a job's params name ``app_id`` under ``FORGET_PARAM_KEYS``; unreadable params count as yes."""
    try:
        params = json.loads(params_json or "{}")
    except ValueError:
        return True
    return isinstance(params, dict) and any(params.get(k) == app_id for k in FORGET_PARAM_KEYS)


def _job_refusal(rt: Any, app_id: str) -> str | None:
    """Return why a queued or running job may still bring back or read the secrets of ``app_id``, or None."""
    rows = rt.db.connection().execute(
        "SELECT kind, app_id, params_json FROM jobs WHERE status IN ('queued','running') ORDER BY id")
    for row in rows:
        if row["app_id"] == app_id or _named(row["params_json"], app_id):
            return f"a job of {app_id} is queued or running; try again when it finishes"
        if row["kind"] == "app.install":
            return "an app install is queued or running and may install this app too; try again when it finishes"
        if row["kind"] in FORGET_BLOCKING_KINDS:
            return f"a {row['kind']} job is queued or running and may still use these secrets; try again when it finishes"
    return None


def _forget_guard(rt: Any, app_id: str, ignore_pending_migration: bool = False) -> None:
    _not_migrating(rt)
    if not ID_RE.match(app_id):
        raise ApiError(ErrorCode.NOT_FOUND, f"no app {app_id!r}")
    if why := _forget_refusal(rt, app_id, ignore_pending_migration=ignore_pending_migration):
        raise ApiError(ErrorCode.CONFLICT, why, {"app": app_id})


@router.get("/apps/{app_id}/credentials/forget", response_model=ForgettableOut)
def forget_preview(app_id: str, rt: Runtime, ignore_pending_migration: bool = False) -> dict[str, Any]:
    """Name the stored secrets a forget of a removed app would delete (names only); 409 while they are still needed.

    StackHull's own secrets (panel login, DNS tokens, registry logins, ...) are never named.
    """
    _forget_guard(rt, app_id, ignore_pending_migration)
    return {"app": app_id, "names": forgettable(rt, app_id)}


@router.post("/apps/{app_id}/credentials/forget", response_model=ForgottenOut,
             dependencies=[Depends(require_recent_reauth)], openapi_extra=SENSITIVE)  # fmt: skip
def forget_credentials(app_id: str, body: ForgetIn, rt: Runtime, ignore_pending_migration: bool = False) -> dict[str, Any]:
    """Delete the stored secrets of a removed or retired app named in the body; a reinstall generates new ones.

    Refused (409) while the app is installed or anything may still read them, and for StackHull's own secrets. The
    check and the deletes run under the app's job lock (``app:<id>``), the one every install, remove and update of
    it holds, and ``secrets:<id>``, which a request storing its secrets holds, so nothing starts using the secrets
    in between; 409 while either is held. ``ignore_pending_migration`` skips only the pending 1.x dry-run check.
    Only a name that is a stored secret of the app now is deleted, so a stale or edited list never removes another app's secret. One
    activity row per deleted name; never a value.
    """
    _forget_guard(rt, app_id, ignore_pending_migration)  # before the lock: a bad id never names a lock file
    try:
        with acquire(f"app:{app_id}", f"secrets:{app_id}", timeout=0, owner=FORGET_KIND, paths=rt.paths):
            _forget_guard(rt, app_id, ignore_pending_migration)  # again under the lock: a job queued since the first check refuses
            kept, asked = set(forgettable(rt, app_id)), set(body.names)
            removed: list[str] = []
            for name in sorted(kept & asked):
                if rt.secrets.delete(name):  # one row per deletion, so a later failure never hides an earlier one
                    removed.append(name)
                    rotate.forget_marks(rt, app_id, {name})
                    activity.record(rt.db, actor="operator", action=FORGET_KIND, target=app_id,
                                    detail={"removed": [name]})  # fmt: skip
    except LockBusy:
        raise ApiError(ErrorCode.CONFLICT, f"{app_id} is busy (a job, an install or a custom app write holds it); "
                       "try again when it finishes",
                       {"app": app_id}) from None  # fmt: skip
    return {"app": app_id, "removed": removed, "skipped": len(asked - kept)}
