"""``hull serve``: the parser only; ``cli/__init__`` runs the listeners itself."""

from __future__ import annotations

import argparse


def register(sub: argparse._SubParsersAction) -> None:
    """Add the ``hull serve`` parser."""
    s = sub.add_parser("serve", help="run the API and web panel (loopback, plus the bridge gateway once it exists)")
    s.add_argument("--port", type=int, default=None, help="default: the hull.toml port")
