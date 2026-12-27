"""Mycelium hooks: the first account, the TorBox and TMDB keys, and the language choice StackHull keeps.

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
_TAG = re.compile(r"<(?:meta|input)\b[^>]*>", re.I)
_NAME = re.compile(r"\bname=[\"']csrf[-_]token[\"']", re.I)
_VALUE = re.compile(r"\b(?:content|value)=[\"']([^\"']+)[\"']", re.I)
REDIRECTS = (301, 302, 303)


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


def _stored(ctx):
    """Return the settings in Mycelium's database that matter here (never an empty one)."""
    names = (*KEYS, *LANGUAGE)
    marks = ",".join("?" * len(names))
    try:
        rows = ctx.files.sqlite_query("config", DB, f"SELECT key, value FROM settings WHERE key IN ({marks})", names)  # nosec B608 - marks only
    except (FileNotFoundError, SqliteQueryError) as exc:
        raise LinkFailed(f"Mycelium's {DB} is missing or unreadable") from exc
    return {key: str(value) for key, value in rows if value not in (None, "")}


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
    if ctx.mode != "install" and not given and _claimed(ctx):
        return
    _claim(ctx, ctx.secrets.get("admin_password").reveal())
    have = _stored(ctx)
    if change := {k: v for k, v in given.items() if have.get(k) != v}:
        _save(ctx, change)


def configure(ctx):
    """Keep the keys in step and take a language stored inside Mycelium out; do nothing when all is as it should be."""
    ctx.http.wait_ready("/health")
    have, change = _stored(ctx), {}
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
    if not change:
        return
    if not _signin(ctx, ctx.secrets.get("admin_password").reveal()):
        what = [text for text, names in (("the keys", KEYS), ("the audio language", LANGUAGE)) if set(names) & set(change)]
        ctx.progress(f"Mycelium refuses the password under Credentials, so {' and '.join(what)} stayed as they are in "
                     "Mycelium. Change them there, or set the password of its user admin back")  # fmt: skip
        return
    _save(ctx, change)


def login_check(ctx):
    """Return "on" when the settings need a sign-in and the setup page is closed, "off" when one of them is open."""
    api, setup = ctx.http.get("/ui/api/settings"), ctx.http.get("/setup")
    if 200 in (api.status, setup.status):
        return "off"
    closed = setup.status in REDIRECTS and "/login" in setup.headers.get("location", "")
    return "on" if api.status == 401 and closed else "unknown"
