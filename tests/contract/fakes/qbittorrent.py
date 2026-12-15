"""An in-process qBittorrent WebUI API: login (against the conf's PBKDF2 hash), version, categories."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from stackhull.links.harvest import qbit_conf, qbit_verify


class FakeQbit:
    """``creds=(user, password)`` or ``conf=callable -> conf text`` (login checks the stored hash).

    Login answers like 5.2 (204 no body, a bad login 401 "Fails."); ``legacy=True`` like 4.x (200 "Ok."/"Fails.").
    """

    def __init__(self, creds=None, conf=None, categories=None, legacy=False):
        self.creds, self.conf, self.legacy = creds, conf, legacy
        self.categories = dict(categories or {})  # name -> savePath
        self.logins, self.writes, self.sessions = [], 0, set()
        self.prefs = {"autorun_enabled": False, "autorun_program": ""}

    def _ok(self, user, password):
        self.logins.append((user, password))
        if self.creds:
            return (user, password) == tuple(self.creds)
        text = self.conf()
        if text is None:
            return False
        conf, pfx = qbit_conf(text)
        stored = conf.get(pfx + "Password_PBKDF2")
        return conf.get(pfx + "Username") == user and stored is not None and qbit_verify(password, stored)

    def handle(self, method, path, headers, body):
        route = urlsplit(path).path
        form = {k: v[0] for k, v in parse_qs((body or b"").decode()).items()}
        if route == "/api/v2/auth/login":
            if self._ok(form.get("username"), form.get("password")):
                self.sessions.add("sid1")
                cookie = [("Set-Cookie", "SID=sid1; HttpOnly; path=/")]
                return (200, cookie, b"Ok.") if self.legacy else (204, cookie, b"")
            return (200 if self.legacy else 401), [], b"Fails."
        if "sid1" not in headers.get("Cookie", ""):
            return 403, [], b"Forbidden"
        if route == "/api/v2/app/version":
            return 200, [], b"v5.2.2"
        if route == "/api/v2/app/preferences":
            import json

            return 200, [], json.dumps(self.prefs).encode()
        if route == "/api/v2/app/setPreferences":
            import json

            self.writes += 1
            self.prefs.update(json.loads(form["json"]))
            return 200, [], b""
        if route == "/api/v2/torrents/categories":
            import json

            return 200, [], json.dumps({n: {"name": n, "savePath": p} for n, p in self.categories.items()}).encode()
        if route == "/api/v2/torrents/createCategory":
            self.writes += 1
            if form["category"] in self.categories:
                return 409, [], b"Category name is already in use"
            self.categories[form["category"]] = form.get("savePath", "")
            return 200, [], b""
        return 404, [], b""
