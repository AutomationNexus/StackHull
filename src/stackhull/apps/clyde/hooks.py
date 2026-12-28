"""Clyde hooks: the TorBox, TVDB and TMDB keys, the webhook token and the Plex server in ``config.json``.

Notes
-----
Tested on a running dev-1.0.13 without keys: ``/auth/login`` answers 200 and ``/login`` 404;
``/program_operation/api/program_status`` answers 401 without a session; ``/webhook`` answers 401 without the right
``X-Api-Key`` and 200 with it; the first start with StackHull 2.9.1's values leaves ``Scraping.versions`` empty; without
a TVDB key or Trakt a request is accepted, but Clyde finds no data for the title and adds nothing.

Only read in the source of that build, not tested, like the version `Default` now in ``app.yml``:

* ``config/config.json`` holds every setting. Clyde writes it whole from memory, so an edit beside a running Clyde can be
  lost: the hook stops it, reads the file again, writes and starts it. It does that only when a value differs.
* ``CLI_DEBRID_CONFIG_JSON`` (``app.yml``) is merged over Clyde's defaults only while the file does not exist. The secrets
  are not in it, because an environment variable stays readable in ``docker inspect``.
* ``Debrid Provider.api_key`` ships as ``demo_key``. A key entered at an install goes into the file at once. Later an
  operator may have to replace the key in Clyde (TorBox changes it after a warning), so a real key found in the file wins
  over the stored one, except after a restore: the file is then the older of the two.
* Titles come from TVDB when ``TVDB.api_key`` is set, else from Trakt; TMDB alone is not enough. Clyde's settings own both
  keys: one entered at an install is written, and a later value is only copied to the store. A key that was emptied stays
  empty at a redeploy or an update. An install or a restore writes the stored one when Clyde has none, TVDB's only
  without a Trakt client id: the checklist step is hidden then, so nobody would be told that the key is missing.
* An empty ``Webhooks.token`` accepts every call to ``/webhook``.
* ``Plex.disable_plex_library_checks``: Clyde normally counts a title as collected once Plex shows the file, and fetches it
  again when it never does. With the virtual library on, Plex does not see a title that has a local file. With this
  setting on, the file on Clyde's own mount is enough.
* The program needs ``Plex.url`` and ``Plex.token``; ``Debug.auto_run_program`` starts it with the container.

Clyde can delete from every Plex library its token reaches, and with a Seerr key it deletes requests. So this hook never
writes a Seerr key, a Prowlarr or a Jackett entry.
"""

from __future__ import annotations

import json

import stackhull.core.naming as naming
from stackhull.lifecycle.hooks import ChecklistPending, LinkFailed

CONTAINER = naming.container("clyde")
CONFIG = "config.json"
LOGIN_PAGE = "/auth/login"  # also the health path in app.yml; `/login` is a 404
DEBRID, WEBHOOKS, PLEX, DEBUG = "Debrid Provider", "Webhooks", "Plex", "Debug"
NO_CHECKS, CHECKS_SAVED = "disable_plex_library_checks", naming.CLYDE_CHECKS_SAVED
PLACEHOLDERS = ("", "demo_key")
# input at the install, stored secret, section of config.json
KEYS = (("torbox_input", "torbox_key", DEBRID), ("tvdb_input", "tvdb_key", "TVDB"), ("tmdb_input", "tmdb_key", "TMDB"))
PLEX_ONLY = "media-server-plex-only"
# a clean stop takes the mount down first (40 seconds), and Clyde needs a while to start
TIMEOUTS = {"harvest": 300, "link_media_server": 180, "unlink_media_server": 180}


def _secret(ctx, name):
    try:
        return ctx.secrets.get(name).reveal() or None
    except Exception:  # not stored
        return None


def _load(ctx):
    """Return the settings; raise when Clyde has not written them or they cannot be read (never start from nothing)."""
    raw = ctx.files.read("config", CONFIG)
    try:
        conf = json.loads(raw) if raw else None
    except ValueError:
        conf = None
    if not isinstance(conf, dict) or not conf:
        raise LinkFailed(f"Clyde's {CONFIG} is missing or unreadable")
    return conf


def _edited(conf, change):
    new = json.loads(json.dumps(conf))
    change(new)
    return new


def _section(conf, name):
    if not isinstance(conf.get(name), dict):
        conf[name] = {}
    return conf[name]


def _apply(ctx, change):
    """Apply ``change(conf)`` with Clyde stopped; do nothing when it changes nothing. A stopped Clyde stays stopped.

    Return True when Clyde was started again.
    """
    conf = _load(ctx)
    if _edited(conf, change) == conf:
        return False
    running = bool(((ctx.docker.inspect(CONTAINER) or {}).get("State") or {}).get("Running"))
    if running:
        with ctx.docker.stopped(CONTAINER):
            _write(ctx, _edited(_load(ctx), change))  # read again: Clyde may have saved something since
    else:
        _write(ctx, _edited(conf, change))
    return running


def _plex_checks(ctx):
    """Return the edit that makes Clyde look at its own mount, or puts the operator's value back; and what to do after.

    The value Clyde had is kept in a file of ours, so a value the operator chose is never lost and one he sets himself
    is never taken for ours.
    """
    saved = ctx.files.read("config", CHECKS_SAVED)
    if getattr(ctx.settings, "virtual_library", False):
        have = bool((_load(ctx).get(PLEX) or {}).get(NO_CHECKS))
        if saved is None and not have:
            ctx.files.write("config", CHECKS_SAVED, json.dumps({NO_CHECKS: have}))
        return (lambda conf: _section(conf, PLEX).update({NO_CHECKS: True})), (lambda: None)
    if saved is None:
        return (lambda conf: None), (lambda: None)
    try:
        old = bool(json.loads(saved)[NO_CHECKS])
    except (ValueError, KeyError, TypeError):
        old = False  # Clyde's own default
    return (lambda conf: _section(conf, PLEX).update({NO_CHECKS: old})), (
        lambda: ctx.files.remove("config", CHECKS_SAVED))


def _write(ctx, conf):
    ctx.files.write("config", CONFIG, json.dumps(conf, indent=4), secret=True)


def harvest(ctx):
    """Keep the keys given at install and write them over any older ones; the inputs are deleted after the install."""
    if ctx.stage != "readback":
        return
    given = {}
    for entered, name, section in KEYS:
        if key := (_secret(ctx, entered) or "").strip():
            ctx.remember(key)
            ctx.secrets.put(name, key)
            given[section] = key

    def change(conf):
        for section, key in given.items():
            _section(conf, section)["api_key"] = key

    if given and _apply(ctx, change):
        ctx.http.wait_ready(LOGIN_PAGE)


def _key_in(conf, section, field="api_key"):
    found = conf.get(section)
    return str((found.get(field) if isinstance(found, dict) else "") or "").strip()


def _metadata_keys(ctx, conf):
    """Copy the TVDB and TMDB keys Clyde has to the store; return the stored ones an install or a restore has to write."""
    missing = {}
    for _, name, section in KEYS[1:]:
        current, stored = _key_in(conf, section), _secret(ctx, name)
        if current:
            ctx.remember(current)
            if current != stored:
                ctx.secrets.put(name, current)
        elif stored and ctx.mode in ("install", "restore") and not (section == "TVDB" and _key_in(conf, "Trakt", "client_id")):
            missing[section] = stored  # a kept key is not asked for again, and a backup may be older than it
    return missing


def configure(ctx):
    """Write the keys Clyde lacks (TVDB and TMDB only at an install or a restore), and always the webhook token."""
    key, token = _secret(ctx, "torbox_key"), ctx.secrets.get("webhook_token").reveal()
    ctx.remember(token)
    conf = _load(ctx)
    current, metadata = _key_in(conf, DEBRID), _metadata_keys(ctx, conf)
    if current not in PLACEHOLDERS and current != key and not (key and ctx.mode == "restore"):  # changed in Clyde
        ctx.remember(current)
        ctx.secrets.put("torbox_key", current)
        key = current
    elif key:
        ctx.remember(key)
    checks, done = _plex_checks(ctx)

    def change(conf):
        checks(conf)
        if key:
            _section(conf, DEBRID)["api_key"] = key
        for section, value in metadata.items():
            if not _key_in(conf, section):  # Clyde may have saved one since
                _section(conf, section)["api_key"] = value
        _section(conf, WEBHOOKS)["token"] = token

    restarted = _apply(ctx, change)
    done()
    if restarted:
        ctx.http.wait_ready(LOGIN_PAGE)


def link_media_server(ctx, provider):
    """Give Clyde the Plex server and let its program start with the container."""
    if provider.id != "plex":  # Clyde signs in with a Plex token; Jellyfin has none
        raise ChecklistPending(PLEX_ONLY, f"Clyde works with Plex only, so {provider.name} is not connected")
    token = provider.secret("token").reveal()
    ctx.remember(token)
    url = f"http://{provider.alias}:{provider.port}"
    checks, done = _plex_checks(ctx)

    def change(conf):
        checks(conf)
        plex = _section(conf, PLEX)
        if (plex.get("url"), plex.get("token")) != (url, token):  # an operator who stops the program later keeps it so
            _section(conf, DEBUG)["auto_run_program"] = True
        plex.update(url=url, token=token)

    _apply(ctx, change)
    done()
    return []


def unlink_media_server(ctx, provider):
    """Take the Plex server out again, if it is still the linked one, and stop the program from starting."""
    url = f"http://{provider.alias}:{provider.port}"

    def change(conf):
        plex = _section(conf, PLEX)
        if plex.get("url") == url:
            plex.update(url="", token="")
            _section(conf, DEBUG)["auto_run_program"] = False

    if ctx.files.exists("config", CONFIG):
        _apply(ctx, change)
