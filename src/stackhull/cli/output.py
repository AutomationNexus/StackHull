"""CLI output: everything is redacted and ASCII-only; the job printer streams live lines."""

from __future__ import annotations

import json
import sys
from typing import Any

from stackhull.core.jobs import JobEvent
from stackhull.core.redaction import redact, redact_leaves


def clean(text: object) -> str:
    """Redact ``text`` and replace anything that is not ASCII."""
    return redact(str(text)).encode("ascii", "replace").decode("ascii")


def say(text: object = "") -> None:
    """Print a line to stdout."""
    print(clean(text), file=sys.stdout, flush=True)


def warn(text: object) -> None:
    """Print a line to stderr."""
    print(clean(text), file=sys.stderr, flush=True)


def say_json(obj: Any) -> None:
    """Print ``obj`` as indented JSON: the values are redacted, then encoded, so the output always parses."""
    plain = json.loads(json.dumps(obj, default=str))  # a value printed through ``str`` is redacted like any text
    print(json.dumps(redact_leaves(plain), indent=2), file=sys.stdout, flush=True)


def ask_text(prompt: str) -> str:
    """Ask for a line of text and return it stripped; no input is empty."""
    try:
        return input(clean(prompt)).strip()
    except EOFError:
        return ""


def ask(prompt: str) -> bool:
    """Ask a yes/no question; anything but y/yes (or no input) is no."""
    return ask_text(prompt).lower() in ("y", "yes")


class JobPrinter:
    """Print ``job <id>: <kind> <app>`` once, then each log line as it happens."""

    def __init__(self, kind: str, app: str | None = None) -> None:
        self.kind, self.app, self.job_id = kind, app, None

    def header(self, job_id: int) -> None:
        """Print the header on the first event (or at the end for a silent job)."""
        if self.job_id is None:
            self.job_id = job_id
            say(f"job {job_id}: {self.kind}" + (f" {self.app}" if self.app else ""))

    def __call__(self, event: JobEvent) -> None:
        """Handle one event; only log lines are shown."""
        self.header(event.job_id)
        if event.type == "log":
            say(event.data["line"])
