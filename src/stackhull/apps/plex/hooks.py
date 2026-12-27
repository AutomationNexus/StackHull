"""Plex hooks: the token read back from ``Preferences.xml``, the first libraries and the custom certificate.

Notes
-----
Expected, unverified (not yet proven): the ``PlexOnlineToken`` attribute of ``Preferences.xml`` after a
claim, and the ``customCertificate*`` names of ``PUT /:/prefs`` (Plex support articles "Custom certificate
location" and "Server Settings: Network"; the linuxserver/plex README for the claim variable).
Expected, unverified (the Campaign D gate proves them): ``customConnections`` ("Custom server access
URLs") and ``PublishServerOnPlexOnlineKey`` (the Remote Access toggle, which drives its port mapping).
The ids ``autoEmptyTrash`` ("Empty trash automatically after every scan") and ``allowMediaDeletion`` ("Allow media
deletion"), both on by default, are in python-plexapi's settings list, and its tests write the first one through
``PUT /:/prefs``. Unverified on the pinned image: both ids, and that Plex refuses a delete sent with the owner's
token while ``allowMediaDeletion`` is off. So the hook reads both back after it wrote them.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET  # noqa: S405 - the file is the app's own, in our config dir

import stackhull.core.naming as naming
from stackhull.lifecycle.hooks import AdoptResult, HookRevoked, LinkFailed, RenewResult, vpn_on
from stackhull.links.formats import poll_until

PREFS = "Library/Application Support/Plex Media Server/Preferences.xml"
EXPIRED = "claim token expired or rejected; retry with a fresh token"
STOPPED = "the unclaimed server was stopped"
CONTAINER = naming.container("plex")
# media.libraries name -> (title, section type, agent, scanner); a fresh Plex has no sections
LIBRARIES = {"movies": ("Movies", "movie", "tv.plex.agents.movie", "Plex Movie"),
             "tvshows": ("TV Shows", "show", "tv.plex.agents.series", "Plex TV Series")}  # fmt: skip
DATA = "/homeserver/data"  # the ``data`` mount of the container
CLAIM_WAIT_S = 90.0  # the image claims after the health probe passes; the harvest phase has 120 s
SIGNIN_WAIT_S = 60.0  # right after the claim, /library/sections answers 401/403 until Plex signed in
SIGNING_IN = (401, 403)
# behind a VPN on ``domain`` Plex is reached through the edge only; the operator's own values come back
# when the VPN goes
VPN_SAVED = naming.PLEX_VPN_PREFS
# a failed remote-access step never fails the install: it is logged, kept here until a run gets through,
# and the ``vpn.notes`` doctor check reads the newest ``hook.plex.remote_access`` row
VPN_FAILED = naming.PLEX_VPN_FAILED
REMOTE_ACCESS = "plex.remote_access"
VIRTUAL = "/mnt/virtual"  # the ``virtual`` mount of the container; it is there only with ``paths.virtual_root`` set
# while Plex has that mount: a streaming mount that is away must not make a scan drop its entries, and an app that
# holds the Plex token must not delete media. The operator's own values come back when the mount goes
PROTECT = {"autoEmptyTrash": "0", "allowMediaDeletion": "0"}
LIBRARY_SAVED = naming.PLEX_LIBRARY_PREFS
LIBRARY_FAILED = naming.PLEX_LIBRARY_FAILED  # as VPN_FAILED; the ``apps.plex_library`` doctor check reads the row
LIBRARY = "plex.library_protection"


def _token(ctx):
    raw = ctx.files.read("config", PREFS)
    if not raw:
        return None
    try:
        return ET.fromstring(raw.decode("utf-8", "replace")).get("PlexOnlineToken") or None  # noqa: S314  # nosec B314
    except ET.ParseError:
        return None


def harvest(ctx):
    """Read ``PlexOnlineToken`` back once the claim went through; the claim itself is never stored here.

    The image answers ``/identity`` from a first-boot server while it waits for ``Preferences.xml``, and
    only then stops it, claims and starts the real one, so the token shows up after the health probe passed.
    A fresh install whose claim never went through is stopped before it fails (``_stop_unclaimed``).
    """
    if ctx.stage != "readback":
        return
    token = poll_until(lambda: _token(ctx), timeout=CLAIM_WAIT_S)
    if not token:
        raise LinkFailed(f"{EXPIRED}; {STOPPED}" if _stop_unclaimed(ctx) else EXPIRED)
    ctx.secrets.put("token", token)


def _stop_unclaimed(ctx):
    """Stop the server of an install whose claim failed, so nobody else can claim it; return whether it is stopped.

    A Plex that started without a valid claim is an unclaimed server: whoever reaches its web port first can sign
    in with their own Plex account and own it, and a failed first install leaves its containers running. Only a
    first install stops it: the app is not installed yet, so nothing would start it again. A reinstall of an
    installed app runs in install mode too, but its row stays installed, and the startup sweep restarts a
    stopped-but-wanted app on its next pass, so the stop would not hold. A redeploy of a claimed server has a
    working server to keep, and a read-only mode cannot stop anything. A stop that fails is logged, not raised:
    the claim failure is the answer.
    """
    already = any(view.id == ctx.app.id for view in ctx.installed.all())
    if ctx.mode != "install" or already:
        return False
    try:
        ctx.docker.stop(CONTAINER)
    except Exception as exc:  # the claim failure that follows is the result either way
        ctx.progress(f"plex: could not stop the unclaimed server ({type(exc).__name__})")
        return False
    ctx.progress("plex: the claim did not go through; the unclaimed server is stopped until the install is retried")
    return True


def adopt(ctx, v1):
    """Take over the token of the v1 server (read-only); no token means the claim stays a checklist step."""
    token = _token(ctx)
    if not token:
        return AdoptResult(checklist=["plex: claim the server (no PlexOnlineToken in Preferences.xml)"])
    ctx.secrets.adopt("token", token)
    return AdoptResult(secrets_adopted=["token"])


def on_cert_renew(ctx, cert):
    """Point Plex at the versioned PFX, then really restart it (it does not reload on its own)."""
    name = CONTAINER
    if not ((ctx.docker.inspect(name) or {}).get("State") or {}).get("Running"):
        return RenewResult(restarted=False)  # an operator-stopped plex stays stopped
    want = {"customCertificatePath": cert.container_paths["pfx"],
            "customCertificateKey": ctx.secrets.get(cert.pfx_passphrase_secret).reveal(),
            "customCertificateDomain": _host(ctx) or ""}  # fmt: skip
    ctx.http.headers["X-Plex-Token"] = ctx.secrets.get("token").reveal()
    ctx.http.headers["Accept"] = "application/json"
    _set_prefs(ctx, want, _prefs(ctx))
    res = ctx.docker.restart(name)
    return RenewResult(True, res.started_before, res.started_after)


def configure(ctx):
    """Create the ``movies``/``tvshows`` library sections on a Plex that has none; never touch an existing one.

    The preferences come after ``_sections``, which waits out a fresh claim's sign-in, so they ride the same wait.
    The library protection goes before every step that can fail, so none of them can keep it from running. A failure of either group is
    logged and shown by the doctor rather than raised: a failed ``configure`` fails the deploy job although Plex runs
    fine, and a streaming mount that hangs can make Plex slow to answer. It must not hold a deploy of Plex.
    """
    if not _sign_in(ctx):
        return
    got = _sections(ctx)
    _logged(ctx, _protect_library, "library protection", LIBRARY, LIBRARY_FAILED)
    if got.status != 200:
        raise LinkFailed(f"GET /library/sections answered {got.status}")
    if not (got.json().get("MediaContainer") or {}).get("Directory"):
        _create_libraries(ctx)
    _logged(ctx, _remote_access, "remote-access", REMOTE_ACCESS, VPN_FAILED)


def post_update(ctx, previous):
    """Set the library protection: an update renders the settings of today, so it can bring or drop the mount.

    ``configure`` does not run at an update.
    """
    if _sign_in(ctx):
        _logged(ctx, _protect_library, "library protection", LIBRARY, LIBRARY_FAILED)


def _sign_in(ctx):
    """Send the server's token from here on; False while Plex is not claimed yet."""
    try:
        token = ctx.secrets.get("token").reveal()
    except Exception:  # not claimed yet: nothing to do
        return False
    ctx.http.headers.update({"X-Plex-Token": token, "Accept": "application/json"})
    return True


def _create_libraries(ctx):
    for lib in ctx.settings.libraries:
        if lib in LIBRARIES:
            name, kind, agent, scanner = LIBRARIES[lib]
            query = {"name": name, "type": kind, "agent": agent, "scanner": scanner, "language": "en-US",
                     "location": f"{DATA}/media/{lib}"}  # fmt: skip
            _create_section(ctx, name, query)


def _create_section(ctx, name, query):
    """Create one library section, waiting out the sign-in refusals ``_sections`` also waits out.

    Right after the claim Plex serves reads a little before it accepts writes, so a create is refused for a
    moment after ``_sections`` got its 200. A refused create made nothing, so retrying it cannot duplicate a section.
    Any answer other than 200/201 once the wait is over fails the hook.
    """
    last = []

    def send():
        last[:] = [ctx.http.post("/library/sections?" + "&".join(f"{k}={_q(v)}" for k, v in query.items()))]
        return None if last[0].status in SIGNING_IN else last[0]

    poll_until(send, timeout=SIGNIN_WAIT_S)  # its answer, or the last refusal, is in ``last``
    if last[0].status not in (200, 201):
        raise LinkFailed(f"POST /library/sections ({name}) answered {last[0].status}")


def _host(ctx):
    """Return the host the edge routes Plex on (its certificate's domain, else ``domain``), or ``None``."""
    host = getattr(ctx.app, "host", None)
    if host:
        return host
    return f"plex.{ctx.settings.domain}" if ctx.settings.domain else None


def _logged(ctx, step, what, action, failed):
    """Run ``step``; a failure is logged and recorded for the doctor (``action``), never raised."""
    try:
        changed = step(ctx)
    except HookRevoked:
        raise
    except Exception as exc:  # Plex runs; its libraries matter more
        msg = f"the {what} preferences were not set: {exc}"
        ctx.progress(f"plex: {msg}; the next configure retries")
        try:
            ctx.activity.log(action, {"ok": False, "error": str(exc)})
            ctx.files.write("config", failed, msg)
        except HookRevoked:
            raise
        except Exception as again:  # nothing else to report it through
            ctx.progress(f"plex: the failure could not be recorded: {again}")
        return
    if ctx.files.read("config", failed) is not None:
        ctx.files.remove("config", failed)
        changed = True
    if changed:
        ctx.activity.log(action, {"ok": True})


def _protect_library(ctx):
    """While Plex has the virtual mount: no automatic trash emptying, no media deletion; restore both after.

    What counts is the running container, not the setting: a changed ``virtual_root`` reaches Plex with its next
    redeploy or update only. Without the setting and without saved values it asks Plex nothing. True when it wrote.
    """
    saved = ctx.files.read("config", LIBRARY_SAVED)
    if not ctx.settings.virtual_root and saved is None:
        return False
    info = ctx.docker.inspect(CONTAINER)
    if info is None:  # unknown is not "gone": never put deletion back on a guess
        raise LinkFailed("the container could not be inspected")
    if not any(m.get("Destination") == VIRTUAL for m in info.get("Mounts") or []):
        return _put_back(ctx, LIBRARY_SAVED, saved)
    changed = _hold(ctx, LIBRARY_SAVED, saved, PROTECT)
    if changed:
        have = _prefs(ctx)
        if left := sorted(k for k, v in PROTECT.items() if have.get(k) != v):
            raise LinkFailed(f"Plex did not take {', '.join(left)}")
    return changed


def _behind_vpn(ctx):
    return vpn_on(ctx.app.options.get("vpn")) and ctx.app.exposure == "domain"


def _remote_access(ctx):
    """Behind a VPN on ``domain``: advertise the edge URL and stop the port mapping; restore both after.

    The tunnel's exit IP is not the operator's, so Plex's own mapping can never work there. The values
    the operator had are kept in the config dir until the VPN goes, then put back. True when it wrote.
    """
    saved = ctx.files.read("config", VPN_SAVED)
    host = _behind_vpn(ctx) and _host(ctx)
    if host:
        want = {"customConnections": f"https://{host}:443", "PublishServerOnPlexOnlineKey": "0"}
        return _hold(ctx, VPN_SAVED, saved, want)
    return _put_back(ctx, VPN_SAVED, saved)


def _hold(ctx, name, saved, want):
    """Set ``want``, after keeping the operator's values in the file ``name`` once; True when it wrote.

    A preference Plex did not list is not saved, so nothing is put back for it (never an empty value).
    """
    have = _prefs(ctx)
    if saved is None:
        ctx.files.write("config", name, json.dumps({k: have[k] for k in want if k in have}, sort_keys=True))
    return _set_prefs(ctx, want, have) or saved is None


def _put_back(ctx, name, saved):
    """Put the values of ``_hold`` back and drop their file; True when there was one."""
    if saved is None:
        return False
    try:
        old = {str(k): str(v) for k, v in json.loads(saved).items()}
    except (ValueError, AttributeError):
        old = {}
    if old:
        _set_prefs(ctx, old, _prefs(ctx))
    ctx.files.remove("config", name)
    return True


def _prefs(ctx):
    """``GET /:/prefs`` as ``{id: value}`` (values as strings); waits out the sign-in refusals after a start."""
    got = _signed_in_get(ctx, "/:/prefs")
    if got.status != 200:
        raise LinkFailed(f"GET /:/prefs answered {got.status}")
    return {s.get("id"): _str(s.get("value")) for s in (got.json().get("MediaContainer") or {}).get("Setting", [])}


def _set_prefs(ctx, want, have):
    """``PUT /:/prefs`` with only the values that differ from ``have``; True when it sent one."""
    diff = {k: v for k, v in want.items() if have.get(k) != v}
    if diff:
        last = []

        def send():  # the same sign-in window the library create waits out; a refused PUT changed nothing
            last[:] = [ctx.http.request("PUT", "/:/prefs?" + "&".join(f"{k}={_q(v)}" for k, v in diff.items()))]
            return None if last[0].status in SIGNING_IN else last[0]

        poll_until(send, timeout=SIGNIN_WAIT_S)  # its answer, or the last refusal, is in ``last``
        if last[0].status not in (200, 204):
            raise LinkFailed(f"PUT /:/prefs answered {last[0].status}")
    return bool(diff)


def _str(value):
    if isinstance(value, bool):
        return "1" if value else "0"
    return "" if value is None else str(value)


def _sections(ctx):
    return _signed_in_get(ctx, "/library/sections")


def _signed_in_get(ctx, path):
    """``GET path``, polled while it answers 401/403 (Plex still signing in); the last answer."""
    last = []

    def fetch():
        last[:] = [ctx.http.get(path)]
        return None if last[0].status in SIGNING_IN else last[0]

    got = poll_until(fetch, timeout=SIGNIN_WAIT_S)
    return last[0] if got is None else got


def _q(value):
    return "".join(c if c.isalnum() or c in "-._~/" else f"%{ord(c):02X}" for c in value)
