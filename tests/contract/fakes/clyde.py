"""A Clyde that keeps its settings in ``config/config.json`` and answers its login page (build dev-1.0.13)."""

from __future__ import annotations

import json

DEFAULTS = {
    "Plex": {"url": "", "token": "", "mounted_file_location": "/mnt/virtual/clyde/__all__"},
    "Debrid Provider": {"provider": "Torbox", "api_key": "demo_key"},
    "Webhooks": {"token": ""},
    "Debug": {"auto_run_program": False},
    "Overseerr": {"url": "", "api_key": ""},
}


class FakeClyde:
    """Holds the file and records whether it was written while the container ran."""

    def __init__(self, folder):
        self.path = folder / "config.json"  # the source of ``/user/config``
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(DEFAULTS), encoding="utf-8")

    @property
    def conf(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def set(self, section, **values):
        conf = self.conf
        conf[section].update(values)
        self.path.write_text(json.dumps(conf), encoding="utf-8")

    def handle(self, method, path, headers, body):
        if (method, path) == ("GET", "/login"):
            return 200, {}, b"<form>login</form>"
        return 401, {}, b'{"error": "Authentication required"}'
