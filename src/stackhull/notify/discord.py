"""Discord sender: a webhook POST (the whole URL is the secret)."""

from __future__ import annotations

import json
from typing import Any

from stackhull.notify import transport
from stackhull.notify.transport import Message, SendResult

TIMEOUT = 10
LIMIT = 2000


def send(channel: Any, secrets: dict[str, str], message: Message) -> SendResult:
    """Send ``message``; ``secrets["webhook"]`` is the webhook URL."""
    url = secrets.get("webhook")
    if not url:
        return SendResult(False, "config")
    text = f"**{message.title}**\n{message.body}" + (f"\n{message.url}" if message.url else "")
    payload = {"content": text[:LIMIT], "allowed_mentions": {"parse": []}}  # never ping anyone
    return transport.post(url, json.dumps(payload).encode(), {"Content-Type": "application/json"}, TIMEOUT)
