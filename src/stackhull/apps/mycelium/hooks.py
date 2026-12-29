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
* That sync starts a new series at season 1, always. ``list_newest`` (setting ``list_newest_season``) never calls it. It uses
  ``POST /ui/api/discover/add`` with JSON: ``monitor_mode`` "selected" and ``seasons`` [n] writes the row in
  ``monitored_series`` and then looks for that season. Three traps are in the way of "only the newest season":
  after a success the row is set to mode "all", and the check that runs every 6 hours then wants every season;
  a season above TMDB's ``number_of_seasons`` is dropped, and a row with no season counts as season 1; and once an old
  episode is in ``wanted_episodes`` it is looked for whatever the mode is. The same call with mode "future" looks for
  nothing, keeps the episodes that are wanted already, and adds only what airs from the day of the first add. The sync of
  its library, a minute and a half after a start, can set "all" again.
* Each ``discover/add`` leaves a row in ``user_requests`` and answers its id, so a newer row than ours means that somebody
  asked for the title. ``requests.seasons`` has the seasons that were last looked for.
* ``GET /ui/api/torbox-quota`` counts the torrents added in the last hour. A 429 of TorBox shows as ``rate_limited`` in
  ``requests`` or as ``TB_429`` in ``playability_state``.
* A title of its list goes into TorBox at the first ``GET /spore-stream/<token>``. That call checks no cache: when TorBox
  has dropped the release it would download it, or Mycelium looks for another release and adds that one too, so one call
  can be two adds. Only ``discover/add`` takes nothing but cached releases. ``GET /spore-nfs/size/<token>`` asks TorBox
  whether the release is cached and adds nothing; it says 0 when it is not, and also when that question failed. Neither
  needs a sign-in: the token is the key. After the first call Mycelium measures the title by itself, in the background.
  A 404 means that it found no stream; TorBox's own 429 is seen only in ``playability_state``, without its ``Retry-After``.
* The sign-in allows 5 tries a minute and 30 an hour, so a run with nothing to write does not sign in.

The language is a setting of StackHull (``app.yml``). A language stored inside Mycelium would win over it, so those two
settings are taken out of its database; every other setting an operator changes in Mycelium stays.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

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
ADD, DETAILS, QUOTA = "/ui/api/discover/add", "/ui/api/discover/details", "/ui/api/torbox-quota"
ADD_S = 90.0  # it asks TMDB several times first
SPARE_S = 200.0  # what must be left of the hook's time to start another title
CAP = ("MDBLIST_AUTO_REQUEST_CAP", 10)  # Mycelium's own setting for its list sync, and its default
DAY_S = 24 * 3600
OPENS = 8  # copies opened in one run
OPEN_S = 120.0  # TorBox can take most of a minute to hand out a new title
OPEN_ADDS = 2  # what opening one copy can add
SWITCHES = {"CATBOX_MODE": True, "CATBOX_LAZY_ADD": True, "CATBOX_PRELOAD": False}  # as app.yml sets them
TIMEOUTS = {"list_newest": 900, "prepare_copies": 900}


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


def _unset(key):
    what = "no list is chosen" if key else "no MDBList key is set"
    return f"{what} in Mycelium for its user {USER}; sign in there as {USER} and set it"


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
        return {"skipped": _unset(key)}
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


class _Web:
    """One session for the whole run, signed in at the first call: the sign-in allows few tries."""

    def __init__(self, ctx, budget, *, refused=False):
        """``refused``: let a refused connection through as it is, for a caller that has to know that nothing was sent."""
        self.ctx, self.budget, self.refused, self.token, self.changed = ctx, budget, refused, None, False

    def call(self, method, path, json=None):
        try:
            if self.token is None:
                self.token = self._open()
            resp = self.ctx.http.request(method, path, json=json, headers={"X-CSRFToken": self.token})
        except (OSError, LookupError) as exc:
            if self.refused and isinstance(exc, ConnectionRefusedError):
                raise
            raise LinkFailed(f"Mycelium gave no answer on {path.partition('?')[0]}") from exc
        except LinkFailed as exc:
            self._limited(exc.http_status)
            raise
        self._limited(resp.status, _wait_asked(resp))
        return resp

    def json(self, path):
        resp = self.call("GET", path)
        if resp.status != 200:
            raise LinkFailed(f"Mycelium answered {resp.status} on {path.partition('?')[0]}", http_status=resp.status)
        try:
            return resp.json()
        except ValueError:
            raise LinkFailed(f"Mycelium's answer on {path.partition('?')[0]} is not the expected one") from None

    def _open(self):
        password = _secret(self.ctx, "admin_password")
        if not (password and _signin(self.ctx, password)):
            raise LinkFailed(f"Mycelium refuses the password under Credentials; set the password of its user {USER} back to it")
        self.ctx.http.cap = ADD_S
        return _token(self.ctx, "/app")

    def _limited(self, status, wait=0.0):
        if status == 429:
            self.budget.pause("Mycelium answered 429, too many requests", wait)


@dataclass
class _Have:
    """What Mycelium's database says about its titles."""

    rows: dict = field(default_factory=dict)  # monitored series: IMDb id -> (TMDB id, title, seasons, mode)
    asked: dict = field(default_factory=dict)  # IMDb id -> the newest request somebody (or StackHull) made for it
    done: dict = field(default_factory=dict)  # IMDb id -> the seasons it last looked for
    episodes: dict = field(default_factory=dict)  # IMDb id -> the seasons it keeps looking for
    cap: int = CAP[1]
    top: int = 0  # the highest number a request ever got; only a new database starts low again
    limited: bool = False


def _have(ctx):
    """Read all of it with one query, as each one copies the database."""
    try:
        rows = ctx.files.sqlite_query("config", DB, """
            SELECT 'row', imdb_id, tmdb_id, title, seasons, monitor_mode FROM monitored_series
            UNION ALL SELECT 'asked', imdb_id, MAX(id), NULL, NULL, NULL FROM user_requests GROUP BY imdb_id
            UNION ALL SELECT 'done', imdb_id, NULL, NULL, seasons, NULL FROM requests
            UNION ALL SELECT 'episodes', imdb_id, season, NULL, NULL, NULL FROM wanted_episodes GROUP BY imdb_id, season
            UNION ALL SELECT 'top', NULL, seq, NULL, NULL, NULL FROM sqlite_sequence WHERE name = 'user_requests'
            UNION ALL SELECT 'cap', value, NULL, NULL, NULL, NULL FROM settings WHERE key = ?
            UNION ALL SELECT 'limited', NULL, NULL, NULL, NULL, NULL FROM requests
              WHERE status = 'rate_limited' AND updated_at >= strftime('%Y-%m-%d %H:%M:%S', 'now', '-1 hour')
            UNION ALL SELECT 'limited', NULL, NULL, NULL, NULL, NULL FROM playability_state
              WHERE last_fail_reason = 'TB_429' AND updated_at >= strftime('%Y-%m-%d %H:%M:%S', 'now', '-1 hour')
            """, (CAP[0],))
    except (FileNotFoundError, SqliteQueryError) as exc:
        raise LinkFailed(f"Mycelium's {DB} is missing or unreadable") from exc
    have = _Have()
    for what, imdb, number, title, seasons, mode in rows:
        if what == "row":
            have.rows[imdb] = (number, title, seasons or "", mode)
        elif what == "asked":
            have.asked[imdb] = number
        elif what == "done":
            have.done[imdb] = seasons or ""
        elif what == "episodes":
            have.episodes.setdefault(imdb, set()).add(number)
        elif what == "top":
            have.top = number or 0
        elif what == "cap" and re.fullmatch(r"\s*[0-9]{1,6}\s*", str(imdb)):
            have.cap = int(imdb)
        elif what == "limited":
            have.limited = True
    return have


def _ask(web, desk, imdb, title, mode, seasons=()):
    """Send one "add" for a series of ours. It is noted first, so one without an answer is found again by its row."""
    ours = desk.series[imdb]
    desk.keep(imdb, open=True, settled=False)
    web.changed = True
    body = {"tmdb_id": ours["tmdb"], "media_type": "tv", "title": title, "monitor_mode": mode}
    resp = web.call("POST", ADD, {**body, "seasons": list(seasons)} if seasons else body)
    number = None
    if resp.status == 200:
        try:
            number = resp.json().get("request_id")
        except (ValueError, AttributeError):
            pass
        if type(number) is int:
            desk.keep(imdb, open=False, request=max(number, ours["request"]))
        return
    if resp.status < 500:  # after an error of its own Mycelium may have taken it, so its row still counts as ours
        desk.keep(imdb, open=False)
    raise LinkFailed(f"Mycelium answered {resp.status} on {ADD}", http_status=resp.status)


def _look_after(web, desk, have, imdb, notes):
    """Keep one series of ours at its newest season and later ones; leave it alone once somebody else decided about it."""
    ctx, ours = web.ctx, desk.series[imdb]
    season, newest = ours["season"], have.asked.get(imdb, 0)
    if ours.get("open"):  # the last call got no answer; a newer row is that call
        desk.keep(imdb, open=False, request=max(newest, ours["request"]))
    elif newest > ours["request"]:
        ctx.progress(f"{ours['title']}: asked for in Mycelium since, so StackHull leaves its seasons alone")
        desk.forget(imdb)
        return
    if imdb not in have.rows:  # taken out in Mycelium, or never arrived; a first try can still be busy
        if not 0 <= desk.now - ours["at"] < DAY_S:
            desk.forget(imdb)
        return
    _, title, seasons, mode = have.rows[imdb]
    if have.done.get(imdb, "") not in ("", str(season)) or mode not in ("all", "future", "selected") or (
            mode == "selected" and seasons not in ("", str(season))):  # fmt: skip
        ctx.progress(f"{title}: other seasons were chosen in Mycelium, so StackHull leaves it alone")
        desk.forget(imdb)
        return
    if mode == "future":
        if not ours.get("settled"):
            desk.keep(imdb, settled=True, hold=None)
        return
    if mode == "selected" and seasons and season not in have.episodes.get(imdb, ()):
        return  # still being looked for: Mycelium only keeps looking for the episodes it has written down
    if mode == "selected" and not seasons:
        notes.append(f"{title}: Mycelium did not take season {season}; choose it there by hand")
    if mode == "all" and (old := sorted(n for n in have.episodes.get(imdb, ()) if 0 < n < season)):
        notes.append(f"{title}: Mycelium already looks for older seasons ({', '.join(map(str, old))}) and goes on with them")
    _ask(web, desk, imdb, title, "future")  # with the title it has now: a sync of its library cleans titles up
    ctx.progress(f"{title}: set to season {season} and later ones")


def _look(web, desk, have, notes):
    """Look after every series of ours. One that Mycelium refuses to change waits an hour, the others go on."""
    for imdb in list(desk.series):
        if desk.held(imdb):
            continue
        if web.ctx.remaining() < SPARE_S / 2:
            return
        try:
            _look_after(web, desk, have, imdb, notes)
        except LinkFailed as exc:
            if web.token is None:  # no session: that is not about this series
                raise
            desk.refused(imdb)
            web.ctx.progress(f"{desk.series[imdb]['title']}: not set to its later seasons: {exc}")
            if exc.http_status == 429:  # the others would get the same answer; they are looked at again in some minutes
                return


def _check_reset(ctx, desk, have, notes):
    """Give up the series when Mycelium has a new or older database: its requests cannot be told from ours then."""
    noted = max((s["request"] for s in desk.series.values()), default=0)
    if have.top >= noted or (have := _have(ctx)).top >= noted:  # twice: a copy made during a write can be behind
        return have
    notes.append(f"Mycelium has a new or an older database, so StackHull no longer looks after the {len(desk.series)} series it added "
                 "before")  # fmt: skip
    for imdb in list(desk.series):
        desk.forget(imdb)
    return have


def _limited(desk, have):
    """Pause the gate for a rate limit that Mycelium noted; one that is known already does not make the pause longer."""
    if have.limited and not desk.budget.paused():
        desk.budget.pause("Mycelium noted a rate limit of TorBox in the last hour")


def _details(web, item):
    """Return ``(what TMDB says about a title, why it cannot be used)``."""
    kind, imdb, tmdb, _ = item
    resp = web.call("GET", f"{DETAILS}?type={kind}&id={tmdb}")
    if resp.status == 404:
        return None, "Mycelium found nothing about it"
    if resp.status != 200:
        raise LinkFailed(f"Mycelium answered {resp.status} on {DETAILS}", http_status=resp.status)
    try:
        detail = resp.json()
    except ValueError:
        detail = None
    if not isinstance(detail, dict):
        return None, "Mycelium's answer about it is not the expected one"
    if detail.get("imdb_id") != imdb:  # Mycelium would keep it under the other id, maybe that of a title that is there
        return None, "TMDB has another title under its number"
    return detail, ""


def _newest(detail, today):
    """Return ``(season, episodes)`` of the newest season that has started, or why there is none to take."""
    best = None
    for one in detail.get("seasons") or ():
        number, aired = one.get("season_number"), one.get("air_date")
        try:
            started = date.fromisoformat(aired or "").isoformat() <= today
        except (TypeError, ValueError):
            continue
        if started and type(number) is int and number > 0 and (best is None or number > best[0]):
            best = (number, one.get("episode_count"))
    if best is None:
        return None, "no season is known to have started"
    total = detail.get("number_of_seasons")
    if type(total) is not int or best[0] > total:  # Mycelium would drop it and take season 1
        return None, f"Mycelium cannot choose its season {best[0]}"
    if type(best[1]) is not int or best[1] < 1:
        return None, f"the number of episodes of season {best[0]} is not known"
    return best, ""


def _add_series(web, desk, have, item, notes):
    """Add one series with its newest season. Returns ``(added, why the gate is closed)``."""
    _, imdb, tmdb, title = item
    (detail, why), found = _details(web, item), None
    if detail:
        title = str(detail.get("title") or title)[:200]
        try:
            found, why = _newest(detail, desk.today)
        except (AttributeError, TypeError):
            why = "Mycelium's answer about it is not the expected one"
    if found and found[1] > desk.budget.limit:
        found, why = None, f"season {found[0]} has {found[1]} episodes, more than StackHull starts in an hour"
    if not found:
        notes.append(f"{title}: left out, {why}")
        return False, ""
    season, episodes = found
    if closed := desk.budget.ask(episodes, lambda: web.json(QUOTA)):
        return False, closed
    desk.start()
    desk.keep(imdb, tmdb=tmdb, title=title, season=season, at=desk.now, request=have.asked.get(imdb, 0))
    for _ in range(2):  # Mycelium drops the season when TMDB does not answer it just then
        try:
            _ask(web, desk, imdb, title, "selected", [season])
        except LinkFailed as exc:
            if exc.http_status != 400:
                raise
            desk.forget(imdb)
            notes.append(f"{title}: Mycelium could not add it")
            return False, ""
        try:
            row = _have(web.ctx).rows.get(imdb)
        except LinkFailed:  # it was added; the next look, some minutes from now, sees to it
            row = None
        if row is None or row[2]:
            web.ctx.progress(f"{title}: added with season {season}")
            return True, ""
    _ask(web, desk, imdb, title, "future")  # a row without a season counts as season 1
    notes.append(f"{title}: Mycelium did not take season {season}; choose it there by hand")
    return False, ""


def _add_film(web, desk, item, notes):
    """Add one film. Returns ``(added, why the gate is closed)``."""
    _, _, tmdb, title = item
    detail, why = _details(web, item)
    if not detail:
        notes.append(f"{title}: left out, {why}")
        return False, ""
    if closed := desk.budget.ask(1, lambda: web.json(QUOTA)):
        return False, closed
    desk.start()
    resp = web.call("POST", ADD, {"tmdb_id": tmdb, "media_type": "movie", "title": title})
    if resp.status == 400:
        notes.append(f"{title}: Mycelium could not add it")
        return False, ""
    if resp.status != 200:
        raise LinkFailed(f"Mycelium answered {resp.status} on {ADD}", http_status=resp.status)
    web.ctx.progress(f"{title}: added")
    return True, ""


def _wanted(ctx, desk, have, notes):
    """Read the chosen lists; return ``(titles Mycelium does not know, why nothing was read)``."""
    try:
        rows = ctx.files.sqlite_query("config", DB, "SELECT mdblist_api_key, mdblist_list_ids FROM users WHERE username = ?",
                                      (USER,))  # fmt: skip
    except (FileNotFoundError, SqliteQueryError) as exc:
        raise LinkFailed(f"Mycelium's {DB} is missing or unreadable") from exc
    key, chosen = (str(value or "").strip() for value in rows[0]) if rows else ("", "")
    ctx.remember(key)
    lists = [one.strip() for one in chosen.split(",") if one.strip()]
    if not (key and lists):
        return [], _unset(key)
    known, out, broken = {*have.rows, *have.asked, *have.done, *desk.series}, [], []
    for one in lists:
        items, problem = desk.items(one, key)
        if problem:
            broken.append(problem)
        for item in items:
            if item[1] not in known:
                known.add(item[1])
                out.append(item)
    if len(broken) == len(lists):
        raise LinkFailed(broken[0])
    notes += broken
    return out, ""


def list_newest(ctx, desk):
    """Look after the series StackHull added, and add new titles of the MDBList lists when ``desk.adding``.

    A series gets its newest season that has started, never season 1 of a longer one. Returns ``added``, ``notes`` (what a
    person should know) and ``again`` (the gate closed before the lists were done), or ``skipped`` as ``list_sync`` does;
    a run that only looks after the series returns no ``added``. An error with one title or series is a note, and the next one
    follows; only without a session or without Mycelium's database the run fails.
    """
    try:
        have = _have(ctx)
    except LinkFailed as exc:
        if desk.adding and not desk.series:
            return {"skipped": str(exc)}
        raise
    web, notes = _Web(ctx, desk.budget), []
    try:  # first, so an app that is still starting does not cost the day
        ctx.http.wait_ready("/health", wait=30)
    except (OSError, LookupError):
        return {"skipped": "Mycelium does not answer"}
    have = _check_reset(ctx, desk, have, notes)
    _limited(desk, have)
    _look(web, desk, have, notes)
    if not desk.adding:
        return {"notes": notes, "changed": web.changed}
    items, unset = _wanted(ctx, desk, have, notes)
    if unset:
        return {"skipped": unset, "notes": notes}
    added, closed, again = 0, "", False
    for item in items:
        if desk.started >= have.cap:
            break
        if ctx.remaining() < SPARE_S:
            again = True
            break
        if closed and item[0] != "movie":  # a film may still fit where a season did not
            continue
        try:  # what happened during the last title: a rate limit, a series that was found, a title somebody added
            have = _have(ctx)
        except LinkFailed as exc:
            closed, again = str(exc), True
            break
        _limited(desk, have)
        _look(web, desk, have, notes)
        if why := desk.budget.paused():
            closed, again = why, True
            break
        if item[1] in {*have.rows, *have.asked, *have.done}:
            continue
        try:
            done, why = _add_film(web, desk, item, notes) if item[0] == "movie" else _add_series(web, desk, have, item, notes)
        except LinkFailed as exc:
            if web.token is None:
                raise
            notes.append(f"{item[3]}: {exc}")
            continue
        added += done
        if why:
            closed, again = why, True
            if item[0] == "movie":
                break
    if closed:
        ctx.progress(f"no more titles for now: {closed}")
    try:  # a search that is done by now; the others are looked at again in some minutes
        _look(web, desk, _have(ctx), notes)
    except LinkFailed as exc:
        ctx.progress(f"the last look at the series failed: {exc}")
    return {"added": added, "notes": notes, "again": again, "changed": web.changed}


def _switched(ctx):
    """Fail when a setting inside Mycelium makes it add titles to TorBox by itself, before anybody opens them."""
    names = tuple(SWITCHES)
    try:
        rows = ctx.files.sqlite_query("config", DB, "SELECT key, value FROM settings WHERE key IN (?, ?, ?)", names)
    except (FileNotFoundError, SqliteQueryError) as exc:
        raise LinkFailed(f"Mycelium's {DB} is missing or unreadable") from exc
    for key, value in rows:
        if value is not None and (str(value).strip().lower() in ("1", "true", "yes", "on")) is not SWITCHES[key]:
            raise LinkFailed(f"the setting {key} was changed inside Mycelium, so it adds titles to TorBox by itself")


def _wait_asked(resp):
    """Return the seconds of a ``Retry-After``; 0 without one that is a plain number."""
    value = str(resp.headers.get("retry-after") or "").strip()
    return float(value) if re.fullmatch(r"[0-9]{1,9}", value) else 0.0


def _again(ctx, desk):
    """Look again right before an add or an opening. Returns ``(Mycelium's titles, why nothing more may start)``."""
    if off := desk.off():
        return None, off
    have = _have(ctx)
    if have.limited:
        desk.pause("Mycelium noted a rate limit of TorBox in the last hour")
    return have, desk.stopped


def _add_copy(web, desk, have, title):
    """Let Mycelium make a streamed copy of a title. Returns why the gate is closed, or ""."""
    if title.imdb in {*have.rows, *have.asked, *have.done}:
        desk.leave(title.id, title.name, "Mycelium knows it already, but has no copy of all of it")
        return ""
    detail, why = _details(web, (title.kind, title.imdb, title.tmdb, title.name))
    if not detail:
        desk.leave(title.id, title.name, why)
        return ""
    if closed := desk.ask(1, web.json(QUOTA)):
        return closed
    desk.begin(title)
    body = {"tmdb_id": title.tmdb, "media_type": title.kind, "title": str(detail.get("title") or title.name)[:200]}
    try:
        resp = web.call("POST", ADD, body if title.kind == "movie" else {**body, "monitor_mode": "all"})
    except ConnectionRefusedError:
        desk.unbegun(title)
        raise
    if resp.status == 400:
        desk.leave(title.id, title.name, "Mycelium could not add it")
    elif resp.status != 200:
        raise LinkFailed(f"Mycelium answered {resp.status} on {ADD}", http_status=resp.status)
    else:
        web.ctx.progress(f"{title.name}: Mycelium looks for a cached copy")
    return ""


def _stream(ctx, desk, method, path, token, headers=None):
    """Ask for one title by its token, which must not get into an error; return the answer, or None after a rate limit."""
    try:
        resp = ctx.http.request(method, f"{path}/{token}", headers=headers)
    except ConnectionRefusedError:  # Mycelium is restarting, and got nothing of it
        raise
    except (OSError, LookupError):
        raise LinkFailed(f"Mycelium gave no answer on {path}") from None
    if resp.status == 429:
        desk.pause("Mycelium answered 429, too many requests", _wait_asked(resp))
        return None
    return resp


def _open_copy(web, desk, title, key, row):
    """Open one copy once. Returns ``(opened, why nothing more is opened in this run)``."""
    ctx = web.ctx
    try:
        found = ctx.files.sqlite_query("config", DB, "SELECT token FROM virtual_items WHERE id = ?", (row,))
    except (FileNotFoundError, SqliteQueryError) as exc:
        raise LinkFailed(f"Mycelium's {DB} is missing or unreadable") from exc
    token = str(found[0][0]) if found else ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", token):
        raise LinkFailed(f"Mycelium's {DB} is not as expected: a title has no usable token")
    ctx.remember(token)
    quota = web.json(QUOTA)  # before the size: that one has to be the last thing asked
    resp = _stream(ctx, desk, "GET", "/spore-nfs/size", token)
    if resp is None:
        return False, desk.stopped
    if resp.status not in (200, 404):
        raise LinkFailed(f"Mycelium answered {resp.status} on /spore-nfs/size", http_status=resp.status)
    try:
        size = resp.json()["size"] if resp.status == 200 else 0
    except (ValueError, KeyError, TypeError):
        size = None
    if type(size) is not int:
        raise LinkFailed("Mycelium's answer on /spore-nfs/size is not the expected one")
    if size <= 0:
        desk.begin(title)
        desk.later(title.id, "TorBox does not have its release cached any more")
        return False, ""
    if closed := desk.ask(OPEN_ADDS, quota):
        return False, closed
    desk.opening(title, key)
    before, ctx.http.cap = ctx.http.cap, OPEN_S
    # HEAD sends nothing of the film. The Range makes Mycelium open it: without one it can answer from a size it remembers.
    try:
        resp = _stream(ctx, desk, "HEAD", "/spore-stream", token, {"Range": "bytes=0-0"})
    except ConnectionRefusedError:
        desk.unopened(title, key)
        raise
    finally:
        ctx.http.cap = before
    if resp is None:
        return False, desk.stopped
    if resp.status in (200, 206, 302):  # 302 points to TorBox and is not followed
        ctx.progress(f"{title.name}: opened once")
        return True, ""
    if resp.status != 404:
        raise LinkFailed(f"Mycelium answered {resp.status} on /spore-stream", http_status=resp.status)
    if _have(ctx).limited:
        desk.pause("Mycelium noted a rate limit of TorBox in the last hour")
        return False, desk.stopped
    desk.leave(title.id, title.name, "Mycelium found no stream for it")
    return False, "Mycelium found no stream for a title"


def prepare_copies(ctx, desk):
    """Add the titles of the desk that Mycelium does not know, and open the copies of the others, each one once.

    Returns ``closed``, why the rest waits for a later run, or ``skipped``: nothing was asked. An error means that Mycelium
    did something unexpected, and the caller then stops for a day.
    """
    try:
        ctx.http.wait_ready("/health", wait=30)
    except (OSError, LookupError):
        return {"skipped": "Mycelium does not answer"}
    _switched(ctx)
    try:
        return _prepare(ctx, desk)
    except ConnectionRefusedError:
        return {"skipped": "Mycelium does not answer"}


def _prepare(ctx, desk):
    web, left = _Web(ctx, desk, refused=True), OPENS
    for title in desk.titles:
        if ctx.remaining() < SPARE_S:
            return {"closed": "this run has no time left"}
        if not title.opens:
            have, closed = _again(ctx, desk)
            if closed := closed or _add_copy(web, desk, have, title):
                return {"closed": closed}
        for key, row in title.opens:
            if left < 1 or ctx.remaining() < SPARE_S:
                return {"closed": f"a run opens no more than {OPENS} copies"}
            if left < OPENS:
                desk.sleep()
            left -= 1
            opened, closed = False, _again(ctx, desk)[1]
            if not closed:
                opened, closed = _open_copy(web, desk, title, key, row)
            if closed:
                return {"closed": closed}
            if not opened:
                break
    return {}


def login_check(ctx):
    """Return "on" when the settings need a sign-in and the setup page is closed, "off" when one of them is open."""
    api, setup = ctx.http.get("/ui/api/settings"), ctx.http.get("/setup")
    if 200 in (api.status, setup.status):
        return "off"
    closed = setup.status in REDIRECTS and "/login" in setup.headers.get("location", "")
    return "on" if api.status == 401 and closed else "unknown"
