"""What qBittorrent's hooks and the ``apps.webhook_delivery`` doctor check agree on about webhook sinks.

Notes
-----
It lives next to ``hooks.py`` because hooks may import only their own app's helper modules, never the doctor check.
"""

from __future__ import annotations

DELIVERY_DIR = "webhook-delivery"  # under the config mount (/config in the container); the script names it too


def has_fields(row: dict) -> bool:
    """Whether a ``sinks.json`` row carries the form fields its request needs (rows from older releases have none)."""
    return isinstance(row.get("fields"), dict) and bool(row["fields"])
