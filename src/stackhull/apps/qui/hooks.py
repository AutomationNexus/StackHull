"""qui hooks: claim the first account, make a small API key once, and manage the one qBittorrent instance of the link.

Notes
-----
Read in the source and docs of the pinned release (v1.40.0), not measured on a running container:

* A fresh qui has no account. ``GET /api/auth/check-setup`` answers ``{"setupRequired": bool}``, and ``POST
  /api/auth/setup`` with ``{"username", "password"}`` makes the only account (201 and a session cookie, 400 once there
  is one). Until then every other ``/api`` route answers 428.
* ``POST /api/auth/login`` answers 200 and a session cookie. Five wrong ones within a minute lock the login for
  everybody (429), so a hook signs in at most once per run, and only when it needs a new key.
* API keys can be made with a session only: ``POST /api/api-keys`` with ``{"name", "permissions", "instanceIds"}``
  answers 201 with the clear ``key``, in that one answer only (qui stores a hash). A call with the session cookie that
  changes something needs an ``X-Requested-With`` header. ``X-API-Key`` is looked at before the cookie, and a bad one is
  a 401.
* The key gets the one permission ``instances: write``: it cannot reach torrents, automations, the orphan scan or
  cross-seeding, so nothing here can turn one of them on. That permission also covers
  ``PATCH /api/instances/{id}/preferences``, which changes qBittorrent's own preferences (share limits that remove
  torrents, the run-a-program setting). Nothing here calls it, and qui has no narrower permission.
* ``GET /api/instances`` is a list without the passwords; ``POST`` creates (201 and the object), ``PUT /{id}`` changes,
  ``DELETE /{id}`` removes (404 when it is gone). A field left out of a ``PUT`` keeps its value, an ``apiKey`` of ``""``
  clears that one. ``hasDecryptionError`` says qui can no longer read the stored password.
* Deleting an instance deletes what qui keeps for it (rules, backups list), never a torrent. So only an entry that is
  both in this link's refs and still under StackHull's name is changed or deleted, and an operator's own entry for the
  same address is never taken over.
"""

from __future__ import annotations

from stackhull.lifecycle.hooks import ChecklistPending, ExistsUnmanaged, LinkFailed, ManagedRef
from stackhull.links.markers import CURRENT, NAMES, is_ours_name, strip_suffix, with_suffix
from stackhull.links.servarr import _check

ITEM = "api-key"  # declared in app.yml's checklist
USER = "admin"
KEY_NAME = CURRENT  # the API key's name in qui
KEYS = "/api/api-keys"
INSTANCES = "/api/instances"
HEADER = "X-API-Key"
BROWSER = {"X-Requested-With": "XMLHttpRequest"}  # qui's CSRF guard for a call with the session cookie
PERMISSIONS = [{"area": "instances", "level": "write"}]
KEY_REFUSED = (401, 403, 428)  # an unknown key, one without the permission, a qui without an account
SIGNIN_REFUSED = (400, 401, 403, 428)
KIND = "instance"


def _json(resp, what, kind):
    """Return the JSON body when it is a ``kind``, else raise ``LinkFailed`` (never quoting the body: it may hold a key)."""
    try:
        body = resp.json()
    except ValueError:
        body = None
    if not isinstance(body, kind):
        raise LinkFailed(f"qui's answer on {what} is not what was expected")
    return body


def _secret(ctx, name):
    try:
        return ctx.secrets.get(name).reveal() or None
    except KeyError:  # SecretNotFound
        return None


def _with_key(ctx):
    """Return the instances the stored API key lists, or None when there is no key or qui refuses it."""
    key = _secret(ctx, "api_key")
    if not key:
        return None
    ctx.remember(key)
    ctx.http.headers[HEADER] = key
    listed = ctx.http.get(INSTANCES)
    if listed.status in KEY_REFUSED:
        ctx.http.headers.pop(HEADER, None)  # it would be looked at before the session cookie
        return None
    return _json(_check(ctx, listed, f"GET {INSTANCES}"), f"GET {INSTANCES}", list)


def _setup_open(ctx):
    what = "GET /api/auth/check-setup"
    return _json(_check(ctx, ctx.http.get("/api/auth/check-setup"), what), what, dict).get("setupRequired") is True


def _session(ctx):
    """Claim the setup when it is open, else sign in once; return whether StackHull's account has a session now."""
    password = _secret(ctx, "admin_password")
    if password is None:
        return False
    ctx.remember(password)
    login = {"username": USER, "password": password}
    if _setup_open(ctx):
        made = ctx.http.post("/api/auth/setup", json=login)
        if made.status != 400:  # 400: somebody was first; the sign-in below tells whose account it is
            _check(ctx, made, "POST /api/auth/setup")
            ctx.progress("qui: the first account is made by StackHull")
            ctx.secrets.applied("admin_password")
            return True
    resp = ctx.http.post("/api/auth/login", json=login, auth=True)
    if resp.status in SIGNIN_REFUSED:
        ctx.secrets.kept("admin_password")  # the stored password is not the app's
        ctx.progress("qui: it has an account StackHull cannot sign in to; see the checklist for the API key")
        return False
    _check(ctx, resp, "POST /api/auth/login")
    ctx.secrets.applied("admin_password")
    return True


def _drop_stale(ctx, keep):
    """Delete the keys StackHull made earlier except ``keep``: their clear values are gone, so nothing uses them."""
    listed = ctx.http.get(KEYS)
    if listed.status != 200:
        ctx.progress(f"qui: could not list the API keys (HTTP {listed.status}); old StackHull keys stay")
        return
    for item in _json(listed, f"GET {KEYS}", list):
        if isinstance(item, dict) and item.get("name") in NAMES and item.get("id") != keep:
            gone = ctx.http.request("DELETE", f"{KEYS}/{item['id']}", headers=BROWSER)
            if gone.status not in (200, 204, 404):
                ctx.progress(f"qui: an old StackHull API key was not deleted (HTTP {gone.status})")


def _make_key(ctx):
    """Make the API key with the session, store it at once (it is shown only in this answer), then drop older ones."""
    body = {"name": KEY_NAME, "permissions": PERMISSIONS, "instanceIds": []}
    made = _json(_check(ctx, ctx.http.post(KEYS, json=body, headers=BROWSER), f"POST {KEYS}"), f"POST {KEYS}", dict)
    if not made.get("key") or made.get("id") is None:
        raise LinkFailed("qui did not return the API key it was asked to create")
    ctx.secrets.put("api_key", made["key"])
    ctx.progress("qui: the StackHull API key is created")
    _drop_stale(ctx, made["id"])


def _connect(ctx):
    """Return the instances, with a key qui accepts set for the next calls; a lost or refused key is replaced first."""
    items = _with_key(ctx)
    if items is None and not ctx.dry_run and _session(ctx):
        _make_key(ctx)
        items = _with_key(ctx)
    if items is None:
        raise ChecklistPending(ITEM)
    return items


def harvest(ctx):
    """Close the first-run setup with StackHull's password and make the API key. With a working key nothing is written."""
    if ctx.stage != "readback" or ctx.dry_run:
        return
    if _with_key(ctx) is not None:
        return
    try:
        signed_in = _session(ctx)
    except LinkFailed as exc:
        if exc.http_status != 429 or _setup_open(ctx):  # an open setup is worth failing for: a visitor could claim it
            raise
        ctx.progress("qui: sign-ins are paused after too many wrong ones; the next link sync makes the API key")
        return
    if signed_in:
        _make_key(ctx)


def _norm(url):
    return str(url or "").strip().rstrip("/").lower()


def _managed(ctx, item):
    """Return True for an entry this link made: in its refs AND under StackHull's name.

    The name is needed too: a qui that lost its database counts from 1 again, so an old ref can name an operator's entry.
    """
    return is_ours_name(item.get("name")) and any(r.kind == KIND and r.id == str(item.get("id")) for r in ctx.link.managed_refs)


def link_torrent_client(ctx, provider):
    """Ensure the one instance ``Qbittorrent (HULL)`` with the WebUI login; a second run writes nothing."""
    password = provider.secret("webui_password").reveal()
    ctx.remember(password)
    items = [i for i in _connect(ctx) if isinstance(i, dict)]
    name = with_suffix(provider.name)
    want = {"name": name, "host": provider.url, "username": provider.secret("webui_username").reveal()}
    base = strip_suffix(name)  # an entry of ours may carry an older spelling
    cur = next((i for i in items if _managed(ctx, i)), None)
    cur = cur or next((i for i in items if is_ours_name(i.get("name")) and strip_suffix(i["name"]) == base), None)
    if cur is None:
        twin = next((i for i in items if _norm(i.get("host")) == _norm(provider.url)), None)
        if twin is not None:  # also on "Take over": an unlink would then delete the operator's entry with its rules
            raise ExistsUnmanaged(f"qui already has the instance {twin.get('name')!r} for {provider.url}. It works as it is, and "
                                  "StackHull never changes it; delete it in qui if StackHull should manage the connection")  # fmt: skip
        made = _json(_check(ctx, ctx.http.post(INSTANCES, json={**want, "password": password}), f"POST {INSTANCES}"),
                     f"POST {INSTANCES}", dict)  # fmt: skip
        if made.get("id") is None:
            raise LinkFailed("qui did not return the id of the instance it was asked to create")
        return [ManagedRef(KIND, str(made["id"]), name)]
    drift = cur.get("name") != name or _norm(cur.get("host")) != _norm(provider.url) or cur.get("username") != want["username"]
    if drift or cur.get("hasApiKey") or cur.get("hasDecryptionError") or ctx.link.force_secrets:
        body = {**want, "password": password}
        if cur.get("hasApiKey"):
            body["apiKey"] = ""  # with one set, qui ignores the username and password
        _check(ctx, ctx.http.request("PUT", f"{INSTANCES}/{cur['id']}", json=body), f"PUT {INSTANCES}/{cur['id']}")
    return [ManagedRef(KIND, str(cur["id"]), name)]


def unlink_torrent_client(ctx, provider):
    """Delete the instance this link made; one the operator renamed is theirs and stays. Torrents are not touched."""
    if not any(r.kind == KIND for r in ctx.link.managed_refs):
        return
    if _with_key(ctx) is None and _setup_open(ctx):
        return  # a qui without an account has no instance, and an unlink does not claim it
    for item in _connect(ctx):
        if isinstance(item, dict) and _managed(ctx, item):
            gone = ctx.http.request("DELETE", f"{INSTANCES}/{item['id']}")
            if gone.status != 404:
                _check(ctx, gone, f"DELETE {INSTANCES}/{item['id']}")


def login_check(ctx):
    """``on`` when qui refuses an anonymous call for want of a login, ``off`` while the setup is open or auth is off.

    ``GET /api/auth/me`` without a session: 428 before the first account, 403 ``Unauthorized`` with one, 200 when the
    operator turned authentication off, 403 ``Forbidden`` when that mode's IP allowlist refuses this caller. No login is
    attempted: wrong ones lock the login for everybody.
    """
    try:
        resp = ctx.http.get("/api/auth/me")
        if resp.status in (200, 428):
            return "off"
        if resp.status == 403:
            return {"Unauthorized": "on", "Forbidden": "off"}.get(resp.text.strip(), "unknown")
    except Exception:  # no answer is "unknown", never a claim that the login is on
        pass
    return "unknown"
