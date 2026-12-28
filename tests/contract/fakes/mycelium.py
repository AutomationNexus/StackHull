"""An in-process Mycelium: first account, form sign-in with a CSRF token, and settings in ``requests.db``.

The shapes are read from the source of 0.6.3 (``app.py``, ``auth.py``, ``db.py``, ``settings.py``), not from a running
container: a token belongs to its session and a sign-in starts a new one, ``/setup/save`` refuses the whole call for a
field it does not know, and an empty value removes a stored setting. The secret of ``/webhook`` is made at the start.

``discover/add`` writes its rows and starts the search in a thread. Here ``search`` is that thread's work: a test calls it
(or sets ``quick``) to say when it succeeded, and it resets the mode to "all" as ``monitor.add_series`` does.
"""

from __future__ import annotations

import json
import re
import sqlite3
from urllib.parse import parse_qsl, urlsplit

COOKIE = "session"
WEBHOOK_SECRET = "fake-webhook-secret-1"  # noqa: S105 - not a real one
TABLES = """
CREATE TABLE requests (id INTEGER PRIMARY KEY, title TEXT, imdb_id TEXT UNIQUE, media_type TEXT, seasons TEXT,
  status TEXT DEFAULT 'pending', updated_at TEXT DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now')));
CREATE TABLE monitored_series (id INTEGER PRIMARY KEY, imdb_id TEXT UNIQUE, tmdb_id INTEGER, title TEXT, seasons TEXT,
  monitor_mode TEXT DEFAULT 'all');
CREATE TABLE wanted_episodes (id INTEGER PRIMARY KEY, imdb_id TEXT, season INTEGER, episode INTEGER,
  UNIQUE(imdb_id, season, episode));
CREATE TABLE user_requests (id INTEGER PRIMARY KEY AUTOINCREMENT, imdb_id TEXT, tmdb_id INTEGER, title TEXT);
CREATE TABLE playability_state (content_key TEXT PRIMARY KEY, last_fail_reason TEXT,
  updated_at TEXT DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now')));
"""
ALLOWED = {"TORBOX_API_KEY", "TMDB_API_KEY", "AUDIO_LANGUAGE_PREFERENCE", "EXCLUDE_LANGUAGES", "MIN_SEEDERS"}


class FakeMycelium:
    """``handle(method, path, headers, body)`` -> ``(status, headers, body)``."""

    def __init__(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        self.db = folder / "requests.db"
        self.calls: list[tuple[str, str]] = []
        self.requests: list[tuple[str, str, list[int]]] = []  # what /webhook took: (type, IMDb id, seasons)
        self.sync_answer = (200, b'{"ok": true, "added": 3}')  # of "Sync now"; an exception is raised instead
        self.sessions: dict[str, dict] = {}  # cookie -> {"token", "user"}
        self.titles: dict[int, dict] = {}  # TMDB id -> what discover/details answers
        self.quota_answer = (200, b'{"count": 0, "limit": 60, "by_reason": {}, "resets_in_sec": 0}')
        self.added: list[dict] = []  # the bodies discover/add took
        self.add_answers: list = []  # answers (or exceptions) given before the normal one; None is the normal one
        self.tmdb_down = 0  # so many adds find no number of seasons, and Mycelium then takes season 1 for the whole show
        self.quick = False  # a search succeeds before the answer is sent
        with self._open() as con:
            con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, password_hash TEXT, "
                        "mdblist_api_key TEXT NOT NULL DEFAULT '', mdblist_list_ids TEXT NOT NULL DEFAULT '')")
            con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
            con.executescript(TABLES)
        self.set(WEBHOOK_SECRET_AUTO=WEBHOOK_SECRET)

    def _open(self):
        return _Closing(self.db)

    @property
    def settings(self):
        with self._open() as con:
            return {k: v for k, v in con.execute("SELECT key, value FROM settings") if v is not None}

    @property
    def users(self):
        with self._open() as con:
            return dict(con.execute("SELECT username, password_hash FROM users").fetchall())

    def set(self, **values):
        with self._open() as con:
            con.executemany("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", list(values.items()))

    def set_user(self, name, password):
        with self._open() as con:
            con.execute("DELETE FROM users WHERE username=?", (name,))
            con.execute("INSERT INTO users (username, password_hash) VALUES (?, ?)", (name, password))

    def set_lists(self, key, lists, user="admin"):
        with self._open() as con:
            con.execute("UPDATE users SET mdblist_api_key=?, mdblist_list_ids=? WHERE username=?", (key, lists, user))

    def execute(self, sql, *params):
        with self._open() as con:
            return con.execute(sql, params).fetchall()

    def series(self, imdb):
        """The monitored row of a series as ``(seasons, mode)``, or None."""
        return next(iter(self.execute("SELECT seasons, monitor_mode FROM monitored_series WHERE imdb_id=?", imdb)), None)

    def add_title(self, tmdb, imdb, title, seasons=None, total=None):
        """Let TMDB know a title; ``seasons`` is ``[(number, air date, episodes), ...]`` for a series."""
        self.titles[tmdb] = {"tmdb_id": tmdb, "imdb_id": imdb, "title": title}
        if seasons is not None:
            shown = [{"season_number": n, "air_date": day, "episode_count": count} for n, day, count in seasons]
            total = max([n for n, _, _ in seasons], default=0) if total is None else total
            self.titles[tmdb].update(seasons=shown, number_of_seasons=total)

    def _monitor(self, imdb, tmdb, title, seasons, mode):
        self.execute("INSERT INTO monitored_series (imdb_id, tmdb_id, title, seasons, monitor_mode) VALUES (?, ?, ?, ?, ?) "
                     "ON CONFLICT(imdb_id) DO UPDATE SET title=excluded.title, seasons=excluded.seasons, "
                     "monitor_mode=excluded.monitor_mode", imdb, tmdb, title, ",".join(map(str, seasons)), mode)  # fmt: skip

    def discover_add(self, body):
        """``ui_api_discover_add`` and ``_kick_off_processing`` for an admin."""
        known = self.titles.get(body.get("tmdb_id"))
        if not known or not body.get("title"):
            return 400, [], b'{"error": "could not resolve imdb_id"}'
        imdb, tv = known["imdb_id"], body.get("media_type") == "tv"
        self.execute("INSERT INTO user_requests (imdb_id, tmdb_id, title) VALUES (?, ?, ?)", imdb, body["tmdb_id"], body["title"])
        ((number,),) = self.execute("SELECT MAX(id) FROM user_requests")
        seasons, mode = [], body.get("monitor_mode") or "all"
        if tv:
            total = 1 if self.tmdb_down > 0 else known.get("number_of_seasons") or 1
            self.tmdb_down -= 1
            every = list(range(1, total + 1))
            seasons = [n for n in body["seasons"] if n in every] if mode == "selected" and body.get("seasons") else every
            self._monitor(imdb, body["tmdb_id"], body["title"], seasons, mode)
            seasons = [] if mode == "future" else seasons
        if seasons or not tv:
            self.execute("INSERT INTO requests (title, imdb_id, media_type, seasons) VALUES (?, ?, ?, ?) ON CONFLICT(imdb_id) "
                         "DO UPDATE SET seasons=COALESCE(excluded.seasons, seasons)", body["title"], imdb,
                         "series" if tv else "movie", ",".join(map(str, seasons)) or None)  # fmt: skip
            if tv and self.quick:
                self.search(imdb)
        return 200, [], json.dumps({"status": "approved", "request_id": number, "imdb_id": imdb}).encode()

    def search(self, imdb):
        """The search of ``processor.process`` found something: the mode is "all" again and its episodes are wanted."""
        ((title, seasons),) = self.execute("SELECT title, seasons FROM requests WHERE imdb_id=?", imdb)
        numbers = [int(n) for n in seasons.split(",")]
        self._monitor(imdb, None, title, numbers, "all")
        self.want(imdb, *numbers)

    def want(self, imdb, *seasons):
        for n in seasons:
            self.execute("INSERT OR IGNORE INTO wanted_episodes (imdb_id, season, episode) VALUES (?, ?, 1)", imdb, n)

    def posts(self):
        return [path for method, path in self.calls if method == "POST"]

    def _session(self, headers, *, user=None, fresh=False):
        cookie = headers.get("Cookie", "").partition(f"{COOKIE}=")[2].split(";")[0]
        if fresh or cookie not in self.sessions:
            cookie = f"fake-cookie-{len(self.sessions) + 1}"
            self.sessions[cookie] = {"token": f"fake-token-{len(self.sessions) + 1}", "user": user}
        return self.sessions[cookie], [("Set-Cookie", f"{COOKIE}={cookie}; HttpOnly; Path=/; SameSite=Lax")]

    def _webhook(self, headers, payload):
        """``webhook_parser.parse``, without the call to Seerr it makes when it has Seerr's address and key."""
        if headers.get("X-Webhook-Secret") != self.settings["WEBHOOK_SECRET_AUTO"]:
            return 401, [], b""
        if payload.get("notification_type") not in ("MEDIA_APPROVED", "MEDIA_AUTO_APPROVED", "MEDIA_PENDING"):
            return 200, [], b'{"status": "ignored"}'
        media = payload.get("media") or {}
        if not media.get("imdbId"):
            return 400, [], b'{"status": "error", "error": "No IMDB id found in webhook payload or Seerr API"}'
        named = [x["value"] for x in payload.get("extra") or [] if "season" in x["name"].lower()]
        seasons = [int(n) for value in named for n in re.findall(r"\d+", value)]
        kind = {"movie": "movie", "tv": "series"}[media["media_type"]]
        self.requests.append((kind, media["imdbId"], seasons or ([1] if kind == "series" else [])))
        return 202, [], b'{"status": "accepted"}'

    def handle(self, method, path, headers, body):
        route = urlsplit(path).path
        self.calls.append((method, route))
        session, cookie = self._session(headers)
        if (method, route) == ("POST", "/webhook"):
            return self._webhook(headers, json.loads(body))
        if (method, route) != ("POST", "/ui/api/discover/add"):  # the only one that takes JSON
            form = dict(parse_qsl((body or b"").decode(), keep_blank_values=True))
        if (method, route) == ("GET", "/health"):
            return 200, [], b'{"status": "ok"}'
        if (method, route) == ("GET", "/login"):
            page = f'<form method="post"><input type="hidden" name="csrf_token" value="{session["token"]}"/></form>'
            return 200, cookie, page.encode()
        if (method, route) == ("POST", "/setup/create-admin"):
            if self.users:
                return 409, [], b'{"error": "admin already exists"}'
            if len(form.get("password", "")) < 8:
                return 400, [], b'{"error": "password must be at least 8 characters"}'
            self.set_user(form["username"], form["password"])
            session["user"] = form["username"]
            return 200, cookie, b'{"ok": true, "user_id": 1}'
        if method == "POST" and headers.get("X-CSRFToken") != session["token"]:
            return 400, [], b"The CSRF token is missing."
        if (method, route) == ("POST", "/login"):
            if self.users.get(form["username"]) != form["password"]:
                return 302, [("Location", "/login?error=1&next=/app")], b""
            _, cookie = self._session(headers, user=form["username"], fresh=True)
            return 302, [("Location", form.get("next") or "/"), *cookie], b""
        if route.startswith("/setup") and not self.users and method == "GET":
            return 200, cookie, b"<h1>Set up</h1>"
        if not session["user"]:
            if route.startswith("/ui/api/"):
                return 401, [], b'{"error": "unauthorized"}'
            return 302, [("Location", f"/login?next={route}")], b""
        if (method, route) == ("GET", "/app"):
            return 200, cookie, f'<head><meta name="csrf-token" content="{session["token"]}" /></head>'.encode()
        if (method, route) == ("POST", "/ui/api/mdblist/sync"):
            if isinstance(self.sync_answer, Exception):
                raise self.sync_answer
            return self.sync_answer[0], [], self.sync_answer[1]
        if (method, route) == ("GET", "/ui/api/torbox-quota"):
            return self.quota_answer[0], [], self.quota_answer[1]
        if (method, route) == ("GET", "/ui/api/discover/details"):
            found = self.titles.get(int(dict(parse_qsl(urlsplit(path).query))["id"]))
            return (200, [], json.dumps(found).encode()) if found else (404, [], b'{"error": "not found"}')
        if (method, route) == ("POST", "/ui/api/discover/add"):
            self.added.append(json.loads(body))
            answer = self.add_answers.pop(0) if self.add_answers else None
            if isinstance(answer, Exception):  # it did the work, but the answer was lost
                self.discover_add(self.added[-1])
                raise answer
            return (answer[0], [], answer[1]) if answer else self.discover_add(self.added[-1])
        if (method, route) == ("POST", "/setup/save"):
            if set(form) - ALLOWED:
                return 400, [], b'{"error": "non-whitelisted keys rejected"}'
            self.set(**{k: v or None for k, v in form.items()}, SETUP_COMPLETE="true")
            return 200, [], b'{"ok": true}'
        if (method, route) == ("POST", "/setup/skip"):
            self.set(SETUP_COMPLETE="true")
            return 200, [], b'{"ok": true}'
        return 200, [], b"{}"


class _Closing:
    """A connection that commits and closes (a bare ``with`` leaves it open, and Windows then keeps the file)."""

    def __init__(self, path):
        self.con = sqlite3.connect(path)

    def __enter__(self):
        return self.con

    def __exit__(self, *exc):
        self.con.commit()
        self.con.close()
