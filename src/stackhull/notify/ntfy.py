"""ntfy sender: one POST of the body to ``<server>/<topic>`` (the topic is a secret)."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from stackhull.notify import transport
from stackhull.notify.transport import Message, SendResult

TIMEOUT = 10
PRIORITY = {"info": "3", "warning": "4", "error": "5"}
DEFAULT_SERVER = "https://ntfy.sh"


def send(channel: Any, secrets: dict[str, str], message: Message) -> SendResult:
    """Send ``message``; ``secrets`` holds ``topic`` and an optional ``token``."""
    topic = secrets.get("topic")
    if not topic:
        return SendResult(False, "config")
    server = str(channel.config.get("server") or DEFAULT_SERVER).rstrip("/")
    headers = {
        "Title": message.title.encode("ascii", "replace").decode(),
        "Priority": PRIORITY.get(message.severity, "3"),
        "Content-Type": "text/plain; charset=utf-8",
    }
    if message.url:
        headers["Click"] = message.url
    if secrets.get("token"):
        if not server.lower().startswith("https://"):  # an access token is never sent in clear
            return SendResult(False, "config")
        headers["Authorization"] = f"Bearer {secrets['token']}"
    return transport.post(f"{server}/{quote(topic, safe='')}", message.body.encode(), headers, TIMEOUT)
