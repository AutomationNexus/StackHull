"""An in-process qui API: first-run setup, session login, API keys and the instance list.

The shapes are read from the source of qui v1.40.0 (``internal/api``), not from a running container: every ``/api`` route
but the setup ones is a 428 until the first account exists; ``X-API-Key`` is looked at before the session cookie and a
bad one is a 401; no session is a 403 with the text ``Unauthorized``; a cookie call that changes something needs
``X-Requested-With``; ``/api/api-keys`` takes a session only and shows a key once; a list of instances never holds a password.
"""

from __future__ import annotations

import json
from urllib.parse import urlsplit

COOKIE = "qui_user_session"


class FakeQui:
    """``handle(method, path, headers, body)`` -> ``(status, headers, body)``."""

    def __init__(self):
        self.requests, self.writes = [], 0
        self.user: tuple[str, str] | None = None
        self.auth_disabled = self.login_locked = self.ip_refused = False
        self.keys: dict[int, dict] = {}
        self.instances: dict[int, dict] = {}
        self.next_id = 1
        self.sessions: set[str] = set()

    def add_instance(self, name, host, **extra) -> int:
        iid, self.next_id = self.next_id, self.next_id + 1
        self.instances[iid] = {"id": iid, "name": name, "host": host, "username": "someone", "password": "theirs", "apiKey": "",
                               "hasDecryptionError": False, "isActive": True, "hasLocalFilesystemAccess": False, **extra}  # fmt: skip
        return iid

    def mutations(self):
        return [(m, p) for m, p, _h, _b in self.requests if m != "GET"]

    @staticmethod
    def _r(status, payload=None, headers=()):
        body = payload.encode() if isinstance(payload, str) else b"" if payload is None else json.dumps(payload).encode()
        return status, list(headers), body

    def _session(self, status):
        token = f"fake-session-{len(self.sessions) + 1}"
        self.sessions.add(token)
        return self._r(status, {"message": "ok"}, [("Set-Cookie", f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax")])

    def _show(self, item):
        return {**{k: v for k, v in item.items() if k not in ("password", "apiKey")}, "hasApiKey": bool(item["apiKey"])}

    def handle(self, method, path, headers, body):
        self.requests.append((method, path, dict(headers), body))
        route = urlsplit(path).path.strip("/").split("/")
        head = {k.lower(): v for k, v in headers.items()}
        data = json.loads(body) if body else None
        if route == ["health"]:
            return self._r(200, {"status": "ok"})
        if self.auth_disabled and self.ip_refused:
            return self._r(403, "Forbidden\n")
        if route == ["api", "auth", "check-setup"]:
            return self._r(200, {"setupRequired": self.user is None and not self.auth_disabled})
        if route == ["api", "auth", "setup"] and method == "POST":
            if self.user:
                return self._r(400, {"error": "Setup already completed"})
            if len(data.get("password", "")) < 8:
                return self._r(400, {"error": "Password must be at least 8 characters"})
            self.writes += 1
            self.user = (data["username"], data["password"])
            return self._session(201)
        if self.user is None and not self.auth_disabled:
            return self._r(428, {"error": "Initial setup required"})
        if route == ["api", "auth", "login"] and method == "POST":
            if self.auth_disabled:
                return self._r(403, {"error": "Authentication is disabled"})
            if self.login_locked:
                return self._r(429, {"error": "Too many failed login attempts"})
            return self._session(200) if (data["username"], data["password"]) == self.user else self._r(401, {"error": "Invalid credentials"})
        key = None
        if not self.auth_disabled:
            if "x-api-key" in head:
                key = next((k for k in self.keys.values() if k["key"] == head["x-api-key"]), None)
                if key is None:
                    return self._r(401, "Unauthorized\n")
            elif (not any(f"{COOKIE}={s}" in head.get("cookie", "") for s in self.sessions)
                  or (method != "GET" and "x-requested-with" not in head)):  # fmt: skip
                return self._r(403, "Unauthorized\n")
        if route == ["api", "auth", "me"]:
            return self._r(200, {"username": "admin"})
        if route[:2] == ["api", "api-keys"]:
            return self._r(403, {"error": "browser only"}) if key else self._keys(method, route[2:], data)
        if route[:2] == ["api", "instances"]:
            if key and {"area": "instances", "level": "write"} not in key["permissions"]:
                return self._r(403, {"error": "API key needs Instances: write"})
            return self._instances(method, route[2:], data)
        return self._r(403 if key else 404, {"error": "not for this key"})

    def _keys(self, method, rest, data):
        if method == "GET":
            return self._r(200, [{k: v for k, v in item.items() if k != "key"} for item in self.keys.values()])
        self.writes += 1
        if method == "POST":
            if not data.get("permissions"):
                return self._r(400, {"error": "permissions required"})
            kid, self.next_id = self.next_id, self.next_id + 1
            self.keys[kid] = {"id": kid, "key": f"fake-qui-key-{kid}", **data}
            return self._r(201, self.keys[kid])
        return self._r(200, {"message": "deleted"}) if self.keys.pop(int(rest[0]), None) else self._r(404, {"error": "not found"})

    def _instances(self, method, rest, data):
        if method == "GET":
            return self._r(200, [self._show(i) for i in self.instances.values()])
        self.writes += 1
        if method == "POST":
            return self._r(201, self._show(self.instances[self.add_instance(**data)]))
        cur = self.instances.get(int(rest[0]))
        if cur is None:
            return self._r(404, {"error": "Instance not found"})
        if method == "DELETE":
            del self.instances[cur["id"]]
            return self._r(200, {"message": "deleted"})
        after = {**cur, **data}
        ssh = after.get("sshHost") and after.get("sshHostKeyPinned")
        if not after["hasLocalFilesystemAccess"] and (after.get("useReflinks") or (after.get("useHardlinks") and not ssh)):
            return self._r(400, {"error": "Cannot enable hardlink mode without filesystem write access"})
        cur.update({k: v for k, v in data.items() if not (k == "password" and not v)}, hasDecryptionError=False)
        return self._r(200, self._show(cur))
