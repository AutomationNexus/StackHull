"""Seerr hooks: key readback, and the Sonarr/Radarr entries and the webhook in its settings API.

Notes
-----
Expected, unverified (not yet proven): ``main.apiKey`` in ``config/settings.json``, ``GET
/api/v1/settings/public`` -> ``initialized``, and ``/api/v1/settings/{sonarr,radarr}`` with the body shape
below (Seerr ``server/routes/settings/{sonarr,radarr}.ts``, ``server/interfaces/api/settingsInterfaces.ts``).
``/api/v1/settings/notifications/webhook`` is read in the source of v3.5.2: one slot, ``options.jsonPayload`` is a JSON
string both ways, and a POST replaces the whole entry.
Until the first media-server sign-in finishes the setup wizard, every link waits on the ``plex-signin`` checklist item
(the id predates Jellyfin and Emby sign-ins and is kept, because stored checklist ticks are keyed by it).
"""

from __future__ import annotations

import json

from stackhull.lifecycle.hooks import ChecklistPending, LinkFailed, ManagedRef, SlotConflict
from stackhull.links.formats import wait_for_config
from stackhull.links.markers import is_ours_name, strip_suffix, with_suffix

SETTINGS = "settings.json"  # relative to the /app/config mount (config_dir already ends in config/)
MEDIA = "/homeserver/data/media"


def _ours(value, base):
    """Return True when ``value`` is one of our display names for ``base`` (either suffix spelling)."""
    return is_ours_name(value) and strip_suffix(value) == base


def harvest(ctx):
    """Read ``api_key`` back from ``settings.json`` (``main.apiKey``)."""
    if ctx.stage != "readback":
        return
    raw = wait_for_config(ctx, SETTINGS)
    try:
        key = (json.loads(raw.decode("utf-8", "replace")).get("main") or {}).get("apiKey")
    except ValueError:
        key = None
    if not key:
        raise LinkFailed(f"{SETTINGS} has no main.apiKey yet")
    ctx.secrets.put("api_key", str(key))


def _initialized(ctx):
    r = ctx.http.get("/api/v1/settings/public")
    if r.status != 200:
        raise LinkFailed(f"seerr /api/v1/settings/public returned {r.status}", r.status)
    return bool(r.json().get("initialized"))


def setup_check(ctx):
    """Return "on" once the first account exists (``initialized``), "off" while the wizard is open, else "unknown"."""
    r = ctx.http.get("/api/v1/settings/public")
    if r.status != 200:
        return "unknown"
    body = r.json()
    return "on" if isinstance(body, dict) and body.get("initialized") is True else "off"


def _gate(ctx):
    if not _initialized(ctx):
        raise ChecklistPending("plex-signin")


def link_media_server(ctx, provider):
    """Seerr's media server is set during its first sign-in; wait for it, then there is nothing to write."""
    _gate(ctx)
    return []


def unlink_media_server(ctx, provider):
    """Nothing to undo: the media server belongs to the operator's sign-in."""


def _get(ctx, path, what):
    r = ctx.http.get(path)
    if r.status != 200:
        raise LinkFailed(f"{what} returned {r.status}", r.status)
    return r.json()


def _defaults(ctx, provider):
    """Return the provider's first quality profile and its root folder under the media tree."""
    provider.http.headers["X-Api-Key"] = provider.secret("api_key").reveal()
    profiles = _get_p(provider, "/api/v3/qualityprofile")
    roots = _get_p(provider, "/api/v3/rootfolder")
    if not profiles or not roots:
        raise LinkFailed(f"{provider.name} has no quality profile or root folder yet")
    path = next((r["path"] for r in roots if str(r.get("path", "")).startswith(MEDIA)), roots[0]["path"])
    return profiles[0]["id"], profiles[0]["name"], path


def _get_p(provider, path):
    r = provider.http.get(path)
    if r.status != 200:
        raise LinkFailed(f"{provider.name} {path} returned {r.status}", r.status)
    return r.json()


def _link(ctx, provider, kind, label):
    _gate(ctx)
    ctx.http.headers["X-Api-Key"] = ctx.secrets.get("api_key").reveal()
    key = provider.secret("api_key").reveal()
    ctx.remember(key)
    name, path = with_suffix(label), f"/api/v1/settings/{kind}"
    items = _get(ctx, path, f"GET {path}")
    ids = {r.id for r in ctx.link.managed_refs if r.kind == kind}
    cur = next((i for i in items if str(i.get("id")) in ids), None)
    cur = cur or next((i for i in items if _ours(i.get("name"), label)), None)
    want = {"hostname": provider.alias, "port": provider.port, "apiKey": key, "useSsl": False, "baseUrl": ""}
    if cur is not None and all(cur.get(k) == v for k, v in want.items()) and _ours(cur.get("name"), label):
        return [ManagedRef(kind, str(cur["id"]), name)]
    if cur is None:
        pid, pname, root = _defaults(ctx, provider)
        body = {"name": name, **want, "activeProfileId": pid, "activeProfileName": pname, "activeDirectory": root,
                "is4k": False, "isDefault": not any(i.get("isDefault") and not i.get("is4k") for i in items)}  # fmt: skip
        body.update({"enableSeasonFolders": True} if kind == "sonarr" else {"minimumAvailability": "released"})
        r = ctx.http.post(path, json=body)
    else:
        keep = {k: v for k, v in cur.items() if k != "id"}  # Seerr 400s on a body with ``id`` (read-only)
        r = ctx.http.request("PUT", f"{path}/{cur['id']}", json={**keep, "name": name, **want})
    if r.status >= 400:
        raise LinkFailed(f"seerr {path} returned {r.status}", r.status)
    return [ManagedRef(kind, str(r.json().get("id", cur and cur["id"])), name)]


def _unlink(ctx, kind):
    if not _initialized(ctx):
        return
    ctx.http.headers["X-Api-Key"] = ctx.secrets.get("api_key").reveal()
    for ref in ctx.link.managed_refs:
        if ref.kind == kind:
            r = ctx.http.request("DELETE", f"/api/v1/settings/{kind}/{ref.id}")
            if r.status >= 400 and r.status != 404:
                raise LinkFailed(f"seerr DELETE {kind}/{ref.id} returned {r.status}", r.status)


def link_arr_tv(ctx, provider):
    """Ensure the managed ``Sonarr (HULL)`` server; an operator's own servers are never edited."""
    return _link(ctx, provider, "sonarr", "Sonarr")


def unlink_arr_tv(ctx, provider):
    """Delete the managed Sonarr server only."""
    _unlink(ctx, "sonarr")


def link_arr_movies(ctx, provider):
    """Ensure the managed ``Radarr (HULL)`` server."""
    return _link(ctx, provider, "radarr", "Radarr")


def unlink_arr_movies(ctx, provider):
    """Delete the managed Radarr server only."""
    _unlink(ctx, "radarr")


WEBHOOK = "/api/v1/settings/notifications/webhook"
APPROVED = 4 | 128  # Seerr's Notification.MEDIA_APPROVED and MEDIA_AUTO_APPROVED: never a request that still waits
# what the receiver needs and no more: it logs every payload, so no name, e-mail address or avatar goes in
PAYLOAD = {
    "notification_type": "{{notification_type}}",
    "subject": "{{subject}}",
    "{{media}}": {"media_type": "{{media_type}}", "tmdbId": "{{media_tmdbid}}", "tvdbId": "{{media_tvdbid}}"},
    "{{request}}": {"request_id": "{{request_id}}"},
    "{{extra}}": [],
}
BY_IMDB = ("mycelium",)  # it goes by the IMDb id; Seerr knows that one only for a title its library scan has seen


def _webhook(ctx):
    """Return Seerr's webhook entry and its options."""
    ctx.http.headers["X-Api-Key"] = ctx.secrets.get("api_key").reveal()
    cur = _get(ctx, WEBHOOK, f"GET {WEBHOOK}")
    if not isinstance(cur, dict):
        raise LinkFailed(f"seerr GET {WEBHOOK} returned no settings", 200)
    options = cur.get("options")
    return cur, options if isinstance(options, dict) else {}


def _post_webhook(ctx, body):
    r = ctx.http.post(WEBHOOK, json=body)
    if r.status >= 400:
        raise LinkFailed(f"seerr POST {WEBHOOK} returned {r.status}", r.status)


def _payload(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _template(provider):
    """Return the payload for this receiver; ``extra`` carries the requested seasons."""
    if provider.id not in BY_IMDB:
        return PAYLOAD
    return {**PAYLOAD, "{{media}}": {**PAYLOAD["{{media}}"], "imdbId": "{{media_imdbid}}"}}


def link_request_sink(ctx, provider):
    """Send approved requests to the provider. Seerr has one webhook: another address in it is the operator's."""
    _gate(ctx)
    auth, payload = provider.provides.auth, _template(provider)
    token = provider.secret(auth.secret).reveal()
    ctx.remember(token)
    cur, options = _webhook(ctx)
    url, have = f"{provider.url}/webhook", str(options.get("webhookUrl") or "").strip()
    if have and have != url and not ctx.link.takeover:
        raise SlotConflict("seerr's webhook already sends to another address")  # the address may hold a token
    want = {"webhookUrl": url, "authHeader": "", "customHeaders": [{"key": auth.header, "value": token}],
            "supportVariables": False}  # fmt: skip
    same = all((options.get(k) or type(v)()) == v for k, v in want.items())
    if not (same and cur.get("enabled") is True and cur.get("types") == APPROVED
            and _payload(options.get("jsonPayload")) == payload):  # fmt: skip
        _post_webhook(ctx, {**cur, "enabled": True, "types": APPROVED,
                            "options": {**options, **want, "jsonPayload": json.dumps(payload)}})  # fmt: skip
    return [ManagedRef("config", "webhook", "Webhook")]


def unlink_request_sink(ctx, provider):
    """Switch the webhook off and empty it, only while it still names the provider."""
    if not _initialized(ctx):
        return
    cur, options = _webhook(ctx)
    if str(options.get("webhookUrl") or "").strip() == f"{provider.url}/webhook":
        _post_webhook(ctx, {**cur, "enabled": False, "types": 0,
                            "options": {**options, "webhookUrl": "", "customHeaders": []}})  # fmt: skip
