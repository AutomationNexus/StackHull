"""``hull migrate-host``: the read-only plan for a host that ran a release from before the rename.

Notes
-----
The daemon applies the plan itself, once, on the first start after the upgrade. This verb only
inspects: it opens the database read-only, never opens the runtime (which would create the state
tree), and changes nothing. Exit codes: 0 no blockers, 2 at least one action needs a decision, 1 the
host could not be inspected.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from stackhull.cli.commands import _common
from stackhull.cli.output import say, warn
from stackhull.core import hostmig
from stackhull.core.paths import StatePaths, state_dir


def run(a: Any) -> int:
    """Print the host-migration plan and its blockers; never writes."""
    paths = StatePaths(Path(state_dir()))
    try:
        settings = hostmig.read_stored_settings(paths.root)
    except Exception as exc:  # one bad settings row must not stop the report
        warn(f"the stored settings could not be read ({type(exc).__name__})")
        return 1
    db = hostmig.read_stored_db(paths.root)
    try:
        plan = hostmig.plan_host(
            _common.ReadOnlyDocker(_common.make_docker()), paths, settings, db
        )
    except Exception as exc:
        warn(f"the host could not be inspected ({type(exc).__name__}); is Docker running?")
        return 1
    finally:
        if db is not None:
            db.close()
    say(f"host rename: {plan.summary()}")
    for action in plan.actions:
        marker = "BLOCKED" if action.blocked else action.kind
        say(f"  {marker:<12} {action.detail}")
        if action.blocked:
            say(f"               {action.blocked}")
    if not plan.actions:
        say("nothing to do: every object already carries the current names")
        return 0
    if plan.blocked:
        warn("the service will not change this host until these are resolved")
        return 2
    say("the service applies this plan on its next start")
    return 0


def register(sub: argparse._SubParsersAction) -> None:
    """Add the ``hull migrate-host`` parser."""
    s = sub.add_parser("migrate-host", help="report what a pre-rename host needs; changes nothing")
    s.add_argument("--dry-run", action="store_true", help="report only (the default; kept for scripts)")


__all__ = ["register", "run"]
