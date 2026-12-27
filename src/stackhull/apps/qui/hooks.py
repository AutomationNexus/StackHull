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
* ``hasLocalFilesystemAccess`` (``POST`` and ``PUT``, a field left out keeps its value) lets qui read, and by its own
  view write, the files at the torrents' paths. It is on only for the instance of this link, and only while the running
  container has the read-only view of the data folder (option ``data_access``). Saving it starts no scan and builds no
  hardlink index: the orphan scan has its own switch (off by default), and the index is built when an automation that
  asks for it is evaluated. A rule the operator had already enabled and that qui skipped for want of file access is
  evaluated from then on. Hardlink and reflink mode need this access, so qui refuses to switch it off while one is on:
  they are switched off with it (hardlink mode stays when the instance writes over SSH).
* qui reads a path it cannot find as "missing files", and its automations run seconds after a start: local access
  without the view would let a rule on that condition match every torrent. So ``before_start`` and ``before_update``
  turn it off through the still-running container before one without the view replaces it, and stop the job when that
  cannot be confirmed. ``naming.QUI_LOCAL_ACCESS`` beside ``qui.db`` (a backup holds both) says access may be on.
* qui prefers local access over SSH, so while there is a view, access stays as it is on an instance with SSH set up.
"""

from __future__ import annotations

import http.client
import posixpath
from dataclasses import replace

from stackhull.core import naming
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
CONTAINER = naming.container("qui")
DATA = "/homeserver/data"  # the ``data`` mount of the container, the path qBittorrent sees
LOCAL = "hasLocalFilesystemAccess"
MARK = naming.QUI_LOCAL_ACCESS  # in the config folder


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


def _managed(refs, item):
    """Return True for an entry this link made: in its refs AND under StackHull's name.

    The name is needed too: a qui that lost its database counts from 1 again, so an old ref can name an operator's entry.
    """
    return is_ours_name(item.get("name")) and any(r.kind == KIND and r.id == str(item.get("id")) for r in refs)


def _info(ctx):
    """Return the inspect of the qui container, or None when there is none."""
    if CONTAINER not in ctx.docker.containers():
        return None
    info = ctx.docker.inspect(CONTAINER)
    if info is None:
        raise LinkFailed("the container could not be inspected")
    return info


def _view(info):
    """Return the read-only data mount of a container, or None."""
    return next((m for m in (info or {}).get("Mounts") or [] if m.get("Destination") == DATA and m.get("RW") is False), None)


def _same_files(ctx, mine, theirs):
    if not (mine and theirs):
        return False
    return posixpath.normpath(mine) == posixpath.normpath(theirs) or replace(ctx.paths, data_dir=mine).same_data_dir(theirs)


def _clear(ctx, info, *, others):
    """Turn local access off on the managed instance through the running qui; raise when that cannot be confirmed.

    ``others``: also refuse while an instance StackHull does not manage has it on (it is never changed here).
    """
    how = ("start qui, then redeploy" if _view(info) else
           "turn the option data_access on and redeploy, then turn it off and redeploy again")  # fmt: skip
    stop = f"qui may have local filesystem access on and would see every torrent as missing files; {how}"
    if not ((info or {}).get("State") or {}).get("Running"):
        raise LinkFailed(f"qui is not running: {stop}")
    try:
        ctx.http.wait_ready("/health")
        if _with_key(ctx) is None and _setup_open(ctx):
            return  # no account, so no instance
        items = [i for i in _connect(ctx) if isinstance(i, dict)]
        for item in [i for i in items if _managed(ctx.own_refs, i) and i.get(LOCAL)]:
            body = {"name": item["name"], "host": item["host"], "username": item.get("username"), **_access_change(item, False)}
            _check(ctx, ctx.http.request("PUT", f"{INSTANCES}/{item['id']}", json=body), f"PUT {INSTANCES}/{item['id']}")
            ctx.progress(f"qui: local filesystem access is off for {item['name']!r}")
        left = [i for i in _connect(ctx) if isinstance(i, dict) and i.get(LOCAL)]
    except ChecklistPending:
        raise LinkFailed(f"qui refuses StackHull, so its instances cannot be checked (see the checklist): {stop}") from None
    except (OSError, LookupError, http.client.HTTPException) as exc:
        raise LinkFailed(f"qui does not answer ({type(exc).__name__}): {stop}") from None
    if any(_managed(ctx.own_refs, i) for i in left):
        raise LinkFailed(f"qui kept local filesystem access on: {stop}")
    if others and left:
        names = ", ".join(repr(i.get("name")) for i in left)
        raise LinkFailed(f"the instance(s) {names}, not managed by StackHull, have local filesystem access on; switch it off "
                         "in qui, then redeploy")  # fmt: skip


def before_start(ctx):
    """Never let qui run with local access on and no view of the files it would judge by."""
    info = _info(ctx)
    marked = ctx.files.exists("config", MARK)
    on = bool(_view(info)) if ctx.keeps_containers else ctx.app.options.get("data_access") is True
    if not on:
        if marked or _view(info):
            _clear(ctx, info, others=True)
        return
    source = _view(info).get("Source") if ctx.keeps_containers else ctx.paths.data_dir
    provider = ctx.providers.get("qbittorrent")
    if marked and any(r.kind == KIND for r in ctx.own_refs) and not _same_files(ctx, source, provider and provider.data_dir):
        _clear(ctx, info, others=False)
    ctx.files.write("config", MARK, "local filesystem access may be on in qui.db\n")


def before_update(ctx):
    """Gate an update like a redeploy: it recreates the container from the options as they are saved now."""
    before_start(ctx)


def configure(ctx):
    """Drop the note once the running qui has no view and no instance has local access on."""
    if ctx.dry_run or not ctx.files.exists("config", MARK) or _view(_info(ctx)):
        return
    try:
        items = _with_key(ctx)
    except (LinkFailed, OSError, LookupError, http.client.HTTPException):
        return  # the note stays, and the next redeploy checks again
    if items is not None and not any(i.get(LOCAL) for i in items if isinstance(i, dict)):
        ctx.files.remove("config", MARK)


def _wanted_access(ctx, provider, cur):
    """Return what local access of the managed instance should be, or None to leave it as it is.

    On only with the option AND the read-only view in the running container (the option reaches it with a redeploy),
    over the same host folder as the torrent client's, after ``before_start`` left its note.
    """
    view = _view(_info(ctx))
    if view is None:
        return False  # also with SSH set up: local access wins over it, and there is nothing to read
    if (cur or {}).get("sshHost"):
        ctx.progress("qui: SSH is set up on the StackHull instance, so local filesystem access is left as it is")
        return None
    if ctx.app.options.get("data_access") is not True:
        return False
    if not _same_files(ctx, view.get("Source"), provider.data_dir):
        ctx.progress(f"qui: local filesystem access stays off: qui sees {view.get('Source')} at {DATA}, "
                     f"{provider.name} uses {provider.data_dir}")  # fmt: skip
        return False
    if not ctx.files.exists("config", MARK):
        ctx.progress("qui: redeploy qui to switch local filesystem access on")
        return False
    return True


def _access_change(cur, local):
    """Return the fields of a ``PUT`` that move the instance to ``local``; empty when it is there or ``local`` is None."""
    if local is None or bool(cur.get(LOCAL)) == local:
        return {}
    change = {LOCAL: local}
    if not local:  # qui refuses the change while a link mode would be left without write access
        if cur.get("useReflinks"):
            change["useReflinks"] = False
        if cur.get("useHardlinks") and not (cur.get("sshHost") and cur.get("sshHostKeyPinned")):
            change["useHardlinks"] = False
    return change


def link_torrent_client(ctx, provider):
    """Ensure the one instance ``Qbittorrent (HULL)`` with the WebUI login; a second run writes nothing."""
    password = provider.secret("webui_password").reveal()
    ctx.remember(password)
    items = [i for i in _connect(ctx) if isinstance(i, dict)]
    name = with_suffix(provider.name)
    want = {"name": name, "host": provider.url, "username": provider.secret("webui_username").reveal()}
    base = strip_suffix(name)  # an entry of ours may carry an older spelling
    cur = next((i for i in items if _managed(ctx.link.managed_refs, i)), None)
    cur = cur or next((i for i in items if is_ours_name(i.get("name")) and strip_suffix(i["name"]) == base), None)
    local = _wanted_access(ctx, provider, cur)
    if cur is None:
        twin = next((i for i in items if _norm(i.get("host")) == _norm(provider.url)), None)
        if twin is not None:  # also on "Take over": an unlink would then delete the operator's entry with its rules
            raise ExistsUnmanaged(f"qui already has the instance {twin.get('name')!r} for {provider.url}. It works as it is, and "
                                  "StackHull never changes it; delete it in qui if StackHull should manage the connection")  # fmt: skip
        made = _json(_check(ctx, ctx.http.post(INSTANCES, json={**want, "password": password, **({LOCAL: True} if local else {})}),
                            f"POST {INSTANCES}"),
                     f"POST {INSTANCES}", dict)  # fmt: skip
        if made.get("id") is None:
            raise LinkFailed("qui did not return the id of the instance it was asked to create")
        return [ManagedRef(KIND, str(made["id"]), name)]
    drift = cur.get("name") != name or _norm(cur.get("host")) != _norm(provider.url) or cur.get("username") != want["username"]
    access = _access_change(cur, local)
    if drift or access or cur.get("hasApiKey") or cur.get("hasDecryptionError") or ctx.link.force_secrets:
        body = {**want, "password": password, **access}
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
        if isinstance(item, dict) and _managed(ctx.link.managed_refs, item):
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
