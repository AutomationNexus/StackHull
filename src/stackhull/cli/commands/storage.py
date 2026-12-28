"""``hull storage``: the virtual library by hand, and the report about local files and streamed copies."""

from __future__ import annotations

import argparse
from typing import Any

from stackhull.cli.client import LocalClient
from stackhull.cli.commands._common import _show_job


def storage(client: LocalClient, a: Any) -> int:
    """``hull storage library``: one run of the virtual library, or a preview of it; ``report``: a new library report."""
    if a.action == "report":
        out = client.post("/api/system/library-report", {})
        a.no_wait, a.app = False, None
        return _show_job(client, out, "storage.library_report", a)
    out = client.post("/api/settings/storage/virtual-library", {"preview": a.preview, "accept": a.accept})
    a.no_wait, a.app = False, None
    return _show_job(client, out, "storage.virtual_library", a)


def register(sub: argparse._SubParsersAction) -> None:
    """Add the ``hull storage`` parser and its actions."""
    s = sub.add_parser("storage", help="the virtual library: streamed titles in Plex while there is no local file")
    act = s.add_subparsers(dest="action", required=True)
    lib = act.add_parser("library", help="bring the virtual library up to date now")
    how = lib.add_mutually_exclusive_group()
    how.add_argument("--preview", action="store_true", help="show what a run would do; change nothing")
    how.add_argument("--accept", action="store_true", help="let one unusually large change pass")
    act.add_parser("report", help="compare the local files in Radarr and Sonarr with the streamed copies in Mycelium; change nothing")


CLIENT_HANDLERS = {"storage": storage}
