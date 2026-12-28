"""``hull settings show``."""

from __future__ import annotations

import argparse
import json
from typing import Any

from stackhull.cli.output import say, say_json, warn
from stackhull.core.settings import GROUPS


def _flat(group: str, data: dict[str, Any]) -> list[str]:
    return [
        f"{group}.{k} = {v if isinstance(v, str) and '\n' not in v else json.dumps(v, separators=(',', ':'))}"
        for k, v in sorted(data.items())
    ]


def settings_show(rt: Any, a: Any) -> int:
    """``hull settings show [group] [--json]``."""
    if a.group and a.group not in GROUPS:
        warn(f"unknown settings group {a.group!r}; one of: {', '.join(sorted(GROUPS))}")
        return 2
    dump = rt.settings.model_dump(mode="json")
    groups = {g: dump[g] for g in sorted(GROUPS) if not a.group or g == a.group}
    if a.json:
        say_json(groups)
    else:
        for g, data in groups.items():
            for line in _flat(g, data):
                say(line)
    return 0


def register(sub: argparse._SubParsersAction) -> None:
    """Add the ``hull settings`` parser."""
    s = sub.add_parser("settings", help="show settings")
    show = s.add_subparsers(dest="action", required=True).add_parser("show")
    show.add_argument("group", nargs="?")
    show.add_argument("--json", action="store_true")


HANDLERS = {"settings": settings_show}
