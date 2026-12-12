"""Doctor check ``install.unit_exec``, and the rewrite the service runs once when it starts.

Notes
-----
The unit of an /opt/stackhull install starts ``EXEC_PATH``. At the same start, the command links on PATH that
still point at an earlier entry point are re-pointed (``cli_link.repoint_links``). A unit written by an earlier install can name
another entry point of the same venv; ``serve`` points it at ``EXEC_PATH`` when it starts (``ensure_at_start``)
and reloads systemd, without restarting anything. The check reports a unit that still names the earlier entry
point (the rewrite failed, or the service has not started since). A unit that starts anything else is the
operator's and is reported, never changed. ``CS_INSTALL_ROOT`` re-roots the unit path (tests only).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from types import ModuleType

from stackhull.core import naming
from stackhull.core.checks import CheckContext, CheckResult, register_check
from stackhull.core.cli_link import is_opt_install, repoint_links
from stackhull.core.systemd import SystemdError

CHECK = "install.unit_exec"
log = logging.getLogger(__name__)


def installed_unit_path() -> Path:
    """Return the unit file path, under ``CS_INSTALL_ROOT`` when that is set."""
    return Path(os.environ.get(naming.env("INSTALL_ROOT"), "") + str(_unit().UNIT_PATH))


def _unit() -> ModuleType:
    """Return the unit module, imported late: it reads the runtime's bootstrap config, and the runtime imports this."""
    from stackhull.core import unit

    return unit


def ensure_at_start() -> bool:
    """Run ``ensure_unit_exec`` and ``repoint_links`` for an /opt/stackhull install; never raises.

    Return True when the unit changed.
    """
    if not is_opt_install():
        return False
    try:
        for link in repoint_links():
            log.warning("%s now points at the current entry point", link)
    except OSError as exc:
        log.warning("could not re-point a command link: %s", type(exc).__name__)
    unit = _unit()
    try:
        changed = unit.ensure_unit_exec(installed_unit_path())
    except (OSError, SystemdError) as exc:
        log.warning("could not point the unit at %s: %s", unit.EXEC_PATH, type(exc).__name__)
        return False
    if changed:
        log.warning("the unit now starts %s (systemd reloaded; it takes effect at the next start)", unit.EXEC_PATH)
    return changed


def check_unit_exec(ctx: CheckContext) -> CheckResult | None:
    """Warn when the unit of an /opt/stackhull install still starts an earlier entry point; ``None`` elsewhere."""
    if not is_opt_install():
        return None
    path, want = installed_unit_path(), _unit().EXEC_PATH
    state, exe = _unit().unit_exec(path)
    if state == "missing":
        return None
    if state == "ok":
        return CheckResult(CHECK, "ok", f"the unit starts {want}")
    if state == "old":
        return CheckResult(CHECK, "warn", f"{path} still starts {exe}; the service points it at {want} "
                           "when it starts", "restart the service once: systemctl restart stackhull",
                           {"exec": exe, "want": want})  # fmt: skip
    return CheckResult(CHECK, "ok", f"the unit's ExecStart is customised ({exe or 'not a single plain path'}); "
                       "it is left alone", None, {"exec": exe, "want": want})  # fmt: skip


register_check(CHECK, check_unit_exec, order=11, phases=["doctor"])
