"""Mycelium hooks: the first account, its keys, the language choice, the secret of its webhook, and the list sync.

Notes
-----
Read in the source of 0.6.3; the calls below are not yet proven against a running container:

* ``/data/requests.db`` holds the accounts (``users``) and every setting that was changed (``settings``: key, value). A
  value there wins over the environment, and an empty value takes it out again. So the two keys live only there, never in
  the environment, which stays readable in ``docker inspect``.
* ``POST /setup/create-admin`` makes the first account and signs it in; it needs no token and is a 409 once an account
  exists. Until then everybody who reaches the port can call it, so the install does it first.
* Every other POST needs the CSRF token of the session, in ``X-CSRFToken``. The sign-in page and ``/app`` carry it.
* ``POST /setup/save`` stores a fixed list of settings for a signed-in admin and refuses the whole call for any other
  field, so the CSRF token never goes in the form. The keys and the languages work at once, with no restart.
* ``/`` opens the setup wizard until ``SETUP_COMPLETE`` is stored. ``/setup/save`` stores it, and so does
  ``POST /setup/skip``, which changes nothing else.
* ``/webhook`` takes Seerr's requests with the secret in ``X-Webhook-Secret``. Mycelium makes that secret at its first
  start and keeps it as ``WEBHOOK_SECRET_AUTO``; its page ``/ui/api/webhook-secret`` shows the same value to an admin.
* ``POST /ui/api/mdblist/sync`` is the "Sync now" of its MDBList page: it adds new titles of the lists the signed-in user
  chose, at most 10 (``MDBLIST_AUTO_REQUEST_CAP``), and answers ``{"ok": true, "added": n}``. It reads up to 15 s for each
  list. MDBList's own errors never reach the answer: a refused key looks like 0 new titles.
* The sign-in allows 5 tries a minute and 30 an hour, so a run with nothing to write does not sign in.

The language is a setting of StackHull (``app.yml``). A language stored inside Mycelium would win over it, so those two
settings are taken out of its database; every other setting an operator changes in Mycelium stays.
"""

from __future__ import annotations

import re

import stackhull.links.verify as cv
from stackhull.lifecycle.hooks import LinkFailed, SqliteQueryError

USER = "admin"  # the account StackHull makes; its password is under Credentials
DB = "requests.db"  # below the data folder
# Mycelium's setting -> (the input asked for at an install, where StackHull keeps the value)
KEYS = {"TORBOX_API_KEY": ("torbox_input", "torbox_key"), "TMDB_API_KEY": ("tmdb_input", "tmdb_key")}
LANGUAGE = ("AUDIO_LANGUAGE_PREFERENCE", "EXCLUDE_LANGUAGES")
WIZARD, WEBHOOK = "SETUP_COMPLETE", "WEBHOOK_SECRET_AUTO"
_TAG = re.compile(r"<(?:meta|input)\b[^>]*>", re.I)
_NAME = re.compile(r"\bname=[\"']csrf[-_]token[\"']", re.I)
_VALUE = re.compile(r"\b(?:content|value)=[\"']([^\"']+)[\"']", re.I)
REDIRECTS = (301, 302, 303)
SYNC = "/ui/api/mdblist/sync"
SYNC_S = 200.0  # its answer comes after the last list was read


def _secret(ctx, name):
    try:
        return ctx.secrets.get(name).reveal() or None
    except KeyError:  # SecretNotFound
        return None


def _token(ctx, path):
    """Return the CSRF token of the page at ``path`` (it belongs to the session of this run)."""
    page = ctx.http.get(path)
    for tag in _TAG.findall(page.text) if page.status == 200 else ():
        if _NAME.search(tag) and (found := _VALUE.search(tag)):
            ctx.remember(found[1])
            return found[1]
    raise LinkFailed(f"Mycelium's page {path} has no form token (HTTP {page.status})", http_status=page.status)


def _signin(ctx, password):
    """Sign in as StackHull's admin; return False when Mycelium refuses the password."""
    ctx.remember(password)
    body = cv.form({"username": USER, "password": password, "next": "/app"})
    # auth=True: a sign-in changes no setting
    resp = ctx.http.post("/login", data=body, headers={**cv.FORM, "X-CSRFToken": _token(ctx, "/login")}, auth=True)
    target = resp.headers.get("location", "")
    if resp.status in REDIRECTS and "/login" not in target:
        return True
    if resp.status in REDIRECTS:
        return False
    raise LinkFailed(f"Mycelium answered {resp.status} on /login", http_status=resp.status)


def _save(ctx, values):
    """Store settings as the signed-in admin; an empty value removes the one stored in Mycelium."""
    # the token of the sign-in page is gone after the sign-in, so read the new one
    head = {**cv.FORM, "X-CSRFToken": _token(ctx, "/app")}
    resp = ctx.http.post("/setup/save", data=cv.form(values), headers=head)
    if resp.status != 200:
        raise LinkFailed(f"Mycelium answered {resp.status} on /setup/save", http_status=resp.status)


def _skip_wizard(ctx):
    """Mark the setup as done, as its own "skip" button does; no setting changes."""
    resp = ctx.http.post("/setup/skip", headers={"X-CSRFToken": _token(ctx, "/app")})
    if resp.status != 200:
        raise LinkFailed(f"Mycelium answered {resp.status} on /setup/skip", http_status=resp.status)


def _stored(ctx):
    """Return the settings in Mycelium's database that matter here (never an empty one)."""
    names = (*KEYS, *LANGUAGE, WIZARD, WEBHOOK)
    marks = ",".join("?" * len(names))
    try:
        rows = ctx.files.sqlite_query("config", DB, f"SELECT key, value FROM settings WHERE key IN ({marks})", names)  # nosec B608 - marks only
    except (FileNotFoundError, SqliteQueryError) as exc:
        raise LinkFailed(f"Mycelium's {DB} is missing or unreadable") from exc
    return {key: str(value) for key, value in rows if value not in (None, "")}


def _keep_webhook_secret(ctx, have):
    """Take over the secret Seerr has to send; read from the database, so it needs no sign-in."""
    if value := have.get(WEBHOOK):
        ctx.remember(value)
        if value != _secret(ctx, "webhook_secret"):
            ctx.secrets.put("webhook_secret", value)


def _claimed(ctx):
    """Return whether an account exists; an emptied data folder opens the setup page again."""
    try:
        return bool(ctx.files.sqlite_query("config", DB, "SELECT 1 FROM users LIMIT 1"))
    except (FileNotFoundError, SqliteQueryError):
        return False


def _claim(ctx, password):
    """Make the first account, or prove that the one that is there is ours. Leaves this run signed in."""
    ctx.remember(password)
    made = ctx.http.post("/setup/create-admin", data=cv.form({"username": USER, "password": password}), headers=cv.FORM)
    if made.status == 200:
        return
    if made.status != 409:
        raise LinkFailed(f"Mycelium answered {made.status} on /setup/create-admin", http_status=made.status)
    if not _signin(ctx, password):
        raise LinkFailed("Mycelium already has an account and refuses StackHull's password. Remove its data folder, or "
                         "set the password of its user admin to the one under Credentials")  # fmt: skip


def harvest(ctx):
    """Close the setup page with the first account, and give Mycelium the keys entered at the install."""
    if ctx.stage != "readback":
        return
    given = {}
    for setting, (entered, kept) in KEYS.items():
        if value := _secret(ctx, entered):
            ctx.remember(value)
            ctx.secrets.put(kept, value)
            given[setting] = value
    ctx.http.wait_ready("/health")
    _keep_webhook_secret(ctx, _stored(ctx))
    if ctx.mode != "install" and not given and _claimed(ctx):
        return
    _claim(ctx, ctx.secrets.get("admin_password").reveal())
    have = _stored(ctx)
    if change := {k: v for k, v in given.items() if have.get(k) != v}:
        _save(ctx, change)


def configure(ctx):
    """Keep the keys in step, take a language stored inside Mycelium out and end its setup wizard.

    Does nothing, not even a sign-in, when all is as it should be.
    """
    ctx.http.wait_ready("/health")
    have, change = _stored(ctx), {}
    _keep_webhook_secret(ctx, have)
    for setting, (_, kept) in KEYS.items():
        ours, theirs = _secret(ctx, kept), have.get(setting)
        for value in (ours, theirs):
            if value:
                ctx.remember(value)
        if theirs and theirs != ours and not (ours and ctx.mode == "restore"):  # changed in Mycelium
            ctx.secrets.put(kept, theirs)
        elif ours and theirs != ours:
            change[setting] = ours
    change.update({name: "" for name in LANGUAGE if name in have})
    # without a TorBox key the wizard is not ended for its own sake; saving a setting ends it all the same
    wizard = have.get(WIZARD) != "true" and bool(have.get("TORBOX_API_KEY"))
    if not (change or wizard):
        return
    if not _signin(ctx, ctx.secrets.get("admin_password").reveal()):
        what = [text for text, names in (("the keys", KEYS), ("the audio language", LANGUAGE)) if set(names) & set(change)]
        what += ["the setup page"] if wizard else []
        ctx.progress(f"Mycelium refuses the password under Credentials, so {' and '.join(what)} stayed as they are in "
                     "Mycelium. Change them there, or set the password of its user admin back")  # fmt: skip
        return
    if change:
        _save(ctx, change)  # ends the wizard as well
        return
    try:
        _skip_wizard(ctx)
    except LinkFailed as exc:  # only a welcome page: the next run tries again
        ctx.progress(f"The setup page of Mycelium stays open for now: {exc}")


def list_sync(ctx):
    """Ask Mycelium once to add new titles from the MDBList lists of StackHull's admin.

    Returns ``{"added": n}``, or ``{"skipped": why}`` when nothing was asked: not even a sign-in was tried then. The request
    is never repeated here, whatever the answer.
    """
    try:  # only whether they are set: the key itself is not read
        rows = ctx.files.sqlite_query("config", DB, "SELECT mdblist_api_key != '', mdblist_list_ids != '' FROM users "
                                      "WHERE username = ?", (USER,))  # fmt: skip
    except (FileNotFoundError, SqliteQueryError):
        return {"skipped": f"Mycelium's {DB} is missing or unreadable"}
    key, lists = rows[0] if rows else (False, False)
    if not (key and lists):
        what = "no list is chosen" if key else "no MDBList key is set"
        return {"skipped": f"{what} in Mycelium for its user {USER}; sign in there as {USER} and set it"}
    try:
        ctx.http.wait_ready("/health", wait=30)
    except (OSError, LookupError):
        return {"skipped": "Mycelium does not answer"}
    password = _secret(ctx, "admin_password")
    if not (password and _signin(ctx, password)):
        raise LinkFailed(f"Mycelium refuses the password under Credentials; set the password of its user {USER} back to it")
    token, ctx.http.cap = _token(ctx, "/app"), SYNC_S
    try:
        resp = ctx.http.post(SYNC, headers={"X-CSRFToken": token})
    except OSError as exc:
        raise LinkFailed("Mycelium gave no answer to the list sync; it may have added titles all the same") from exc
    if resp.status != 200:
        raise LinkFailed(f"Mycelium answered {resp.status} on {SYNC}", http_status=resp.status)
    try:
        return {"added": int(resp.json()["added"])}
    except (ValueError, KeyError, TypeError):
        raise LinkFailed(f"Mycelium's answer on {SYNC} is not the expected one") from None


def login_check(ctx):
    """Return "on" when the settings need a sign-in and the setup page is closed, "off" when one of them is open."""
    api, setup = ctx.http.get("/ui/api/settings"), ctx.http.get("/setup")
    if 200 in (api.status, setup.status):
        return "off"
    closed = setup.status in REDIRECTS and "/login" in setup.headers.get("location", "")
    return "on" if api.status == 401 and closed else "unknown"
