"""``hull vpn``: the VPN leak self-test (through the local API)."""

from __future__ import annotations

import argparse
from typing import Any

from stackhull.cli.client import LocalClient
from stackhull.cli.commands._common import _show_job


def vpn(client: LocalClient, a: Any) -> int:
    """``hull vpn verify``: queue ``vpn.verify`` and follow it; exit 1 when any check fails."""
    a.app = None
    body = {"target": a.target} if a.target else None
    return _show_job(client, client.post("/api/vpn/verify", body), "vpn.verify", a)


def register(sub: argparse._SubParsersAction) -> None:
    """Add the ``hull vpn`` parser."""
    s = sub.add_parser("vpn", help="VPN checks: prove every VPN app is tunnelled and leak-free")
    act = s.add_subparsers(dest="action", required=True)
    v = act.add_parser("verify", help="check route, bypass, DNS, public IP and sidecars of every VPN app")
    v.add_argument("--target", metavar="HOST:PORT",
                   help="the bypass probe's target (default: gluetun's own health target)")  # fmt: skip
    v.add_argument("--no-wait", action="store_true", help="print the job id and return")


CLIENT_HANDLERS = {"vpn": vpn}
