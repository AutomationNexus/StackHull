"""One handler per verb; each takes the runtime and parsed args and returns an exit code.

One module per verb group. Each has ``register(sub)``, which adds its parsers, and a ``HANDLERS``
(in-process: they take the runtime) and/or ``CLIENT_HANDLERS`` (through the local API) table.
``MODULES`` is the ``--help`` order; ``register`` and the merged tables below follow it.
``_common`` holds the shared helpers and the patch seams. A new verb group is one import here and
one line in ``MODULES``.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import Any

from stackhull.cli.client import LocalClient
from stackhull.cli.commands import (
    _common,
    adoption,
    apps,
    auth,
    backup,
    cert,
    credentials,
    custom,
    dns,
    doctor,
    edge,
    federation,
    forwards,
    links,
    migrate_host,
    migration,
    net,
    network,
    notify,
    observe,
    pack,
    program,
    routes,
    schedule,
    serve,
    settings,
    setup,
    stalwart,
    storage,
    switch,
    update,
    updates,
    vpn,
)
from stackhull.cli.commands._common import api_error, run_job, v1_guard
from stackhull.cli.commands.adoption import adopt
from stackhull.cli.commands.backup import finish_restore, restore_manager
from stackhull.cli.commands.dns import dns_old_zone
from stackhull.cli.commands.doctor import doctor_preflight
from stackhull.cli.commands.migration import migrate
from stackhull.cli.commands.migrate_host import run as migrate_host_cmd
from stackhull.cli.commands.program import install_unit, selftest, selfupdate_finish, uninstall

__all__ = [
    "CLIENT_HANDLERS",
    "HANDLERS",
    "MODULES",
    "_common",
    "adopt",
    "api_error",
    "dns_old_zone",
    "doctor_preflight",
    "install_unit",
    "migrate",
    "migrate_host_cmd",
    "register",
    "finish_restore",
    "restore_manager",
    "run_job",
    "selftest",
    "selfupdate_finish",
    "uninstall",
    "v1_guard",
]

MODULES = (  # the --help order
    setup,
    serve,
    doctor,
    forwards,
    auth,
    apps,
    custom,
    pack,
    credentials,
    cert,
    network,
    net,
    routes,
    edge,
    dns,
    vpn,
    update,
    updates,
    backup,
    links,
    notify,
    federation,
    observe,
    schedule,
    settings,
    storage,
    migration,
    migrate_host,
    adoption,
    stalwart,
    switch,
    program,
)


def register(sub: argparse._SubParsersAction) -> None:
    """Add every verb's parser, in the ``MODULES`` order."""
    for module in MODULES:
        module.register(sub)


HANDLERS: dict[str, Callable[[Any, Any], int]] = {  # in-process: they take the runtime
    verb: handler for module in MODULES for verb, handler in getattr(module, "HANDLERS", {}).items()
}
CLIENT_HANDLERS: dict[str, Callable[[LocalClient, Any], int]] = {  # through the local API
    verb: handler for module in MODULES for verb, handler in getattr(module, "CLIENT_HANDLERS", {}).items()
}
