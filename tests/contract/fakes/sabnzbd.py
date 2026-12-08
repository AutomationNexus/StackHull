"""An in-process SABnzbd 5.1: ``/api`` (version, queue, get_cats, set_config) and the ``/login/`` form.

The answers are the ones the WP-265 WSL smoke saw on the pinned image: ``mode=version`` needs no key, any other mode
answers 403 ``API Key Required`` / ``API Key Incorrect`` (plain text, not JSON), ``get_cats`` is ``{"categories": [..]}``
with the stock ``*, movies, tv, audio, software`` first, a good login is a 303 to ``/`` with a session cookie and a
bad one is the login page again (200). ``set_config`` on the ``categories`` section adds a category and counts a write.
"""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

STOCK = ["*", "movies", "tv", "audio", "software"]


class FakeSab:
    """``key`` is the API key, ``creds`` the ``(username, password)`` of the web login (``None``: no login set)."""

    def __init__(self, key, creds=None, categories=None):
        self.key, self.creds = key, creds
        self.categories = list(STOCK if categories is None else categories)
        self.writes, self.requests, self.logins, self.set_configs = 0, [], [], []

    def handle(self, method, path, headers, body):
        u = urlsplit(path)
        self.requests.append((method, path))  # the raw target, query and all
        form = {k: v[0] for k, v in parse_qs(u.query + "&" + (body or b"").decode()).items()}
        if u.path == "/login/" and method == "POST":
            return self._login(form)
        if u.path == "/api":
            return self._api(form)
        if u.path == "/" and self.creds:
            return 303, [("Location", "/login/")], b""
        return 404, [], b"Not Found"

    def _login(self, form):
        self.logins.append((form.get("username"), form.get("password")))
        if self.creds and (form.get("username"), form.get("password")) == tuple(self.creds):
            return 303, [("Location", "/"), ("Set-Cookie", "login_salt=abc; path=/"), ("Set-Cookie", "session=s1; path=/")], b""
        return 200, [], b"<html><form action='/login/' method='post'>login</form></html>"

    def _api(self, q):
        mode = q.get("mode")
        if mode == "version":  # the health probe: no key
            return self._json({"version": "5.1.3"})
        if not q.get("apikey"):
            return 403, [], b"API Key Required"
        if q["apikey"] != self.key:
            return 403, [], b"API Key Incorrect"
        if mode == "queue":
            return self._json({"queue": {"status": "Idle", "slots": [], "noofslots": 0, "paused": False}})
        if mode == "get_cats":
            return self._json({"categories": self.categories})
        if mode == "set_config" and q.get("section") == "categories":
            name = q.get("name")
            if not name:
                return self._json({"status": False, "error": "Missing name"})
            self.set_configs.append(dict(q, apikey="<key>"))
            if name not in self.categories:
                self.categories.append(name)
                self.writes += 1
            return self._json({"config": {"categories": [{"name": name, "dir": q.get("dir", "")}]}})
        return self._json({"status": False, "error": f"not implemented: {mode}"})

    @staticmethod
    def _json(obj):
        return 200, [("Content-Type", "application/json")], json.dumps(obj).encode()
