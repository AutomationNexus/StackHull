"""Telegram sender: Bot API ``sendMessage`` as plain text with link previews off."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import quote

from stackhull.notify import transport
from stackhull.notify.transport import Message, SendResult

TIMEOUT = 10
LIMIT = 4096
API = "https://api.telegram.org"


def send(channel: Any, secrets: dict[str, str], message: Message) -> SendResult:
    """Send ``message``; ``secrets["token"]`` is the bot token, ``chat_id`` is channel config."""
    token, chat = secrets.get("token"), channel.config.get("chat_id")
    if not token or not chat:
        return SendResult(False, "config")
    text = f"{message.title}\n{message.body}" + (f"\n{message.url}" if message.url else "")
    payload = {"chat_id": chat, "text": text[:LIMIT], "disable_web_page_preview": True}
    return transport.post(f"{API}/bot{quote(token, safe=':')}/sendMessage", json.dumps(payload).encode(),
                          {"Content-Type": "application/json"}, TIMEOUT)
