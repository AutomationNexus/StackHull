"""Doctor checks ``install.unit_exec`` and ``install.legacy_env``, and the unit rewrite run at the service start.

Notes
-----
The unit of an /opt/stackhull install starts ``EXEC_PATH``. At the same start, the command links on PATH that
still point at an earlier entry point are re-pointed (``cli_link.repoint_links``). A unit written by an earlier install can name
another entry point of the same venv; ``serve`` points it at ``EXEC_PATH`` when it starts (``ensure_at_start``)
and reloads systemd, without restarting anything. The check reports a unit that still names the earlier entry
point (the rewrite failed, or the service has not started since). A unit that starts anything else is the
operator's and is reported, never changed. ``CS_INSTALL_ROOT`` re-roots the unit path (tests only).

``install.legacy_env`` lists the variables this version reads that a drop-in of the unit sets. It only
reports: such a setting keeps working, and it is the operator's to keep or remove.
"""

from __future__ import annotations

import logging
import os
import shlex
from pathlib import Path
from types import ModuleType

from stackhull.core import naming, paths
from stackhull.core.checks import CheckContext, CheckResult, register_check
from stackhull.core.cli_link import is_opt_install, repoint_links

CHECK = "install.unit_exec"
ENV_CHECK = "install.legacy_env"
READ_ENV = (*paths.ENV_VARS, naming.env("LOG_LEVEL"))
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

    Return True when the unit changed. Each step catches every error and only logs it: the service must start
    even when a step fails (an exception here would make ``Restart=on-failure`` restart it forever).
    """
    try:
        if not is_opt_install():
            return False
    except Exception as exc:
        log.warning("could not tell whether this is an /opt/stackhull install: %s", type(exc).__name__)
        return False
    try:
        for link in repoint_links():
            log.warning("%s now points at the current entry point", link)
    except Exception as exc:
        log.warning("could not re-point a command link: %s", type(exc).__name__)
    try:
        unit = _unit()
        changed = unit.ensure_unit_exec(installed_unit_path())
    except Exception as exc:
        log.warning("could not point the unit at the current entry point: %s", type(exc).__name__)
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


def dropin_env(unit_path: Path) -> dict[str, list[str]]:
    """Map each variable of ``READ_ENV`` set by an ``Environment=`` line in ``<unit>.d/*.conf`` to its drop-ins."""
    found: dict[str, list[str]] = {}
    for conf in sorted(unit_path.with_name(unit_path.name + ".d").glob("*.conf")):
        try:
            lines = conf.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            key, _, value = line.strip().partition("=")
            if key.strip() != "Environment":
                continue
            try:
                words = shlex.split(value)
            except ValueError:
                words = value.split()
            for name in {w.partition("=")[0] for w in words} & set(READ_ENV):
                found.setdefault(name, []).append(conf.name)
    return found


def check_legacy_env(ctx: CheckContext) -> CheckResult | None:
    """Report the variables this version reads that a drop-in sets; ``None`` when there are none. Never fails."""
    if not is_opt_install():
        return None
    found = dropin_env(installed_unit_path())
    if not found:
        return None
    names = ", ".join(f"{n} ({', '.join(found[n])})" for n in sorted(found))
    return CheckResult(ENV_CHECK, "ok", f"the unit's drop-ins set {names}; this version reads them", None,
                       {"variables": {n: found[n] for n in sorted(found)}})  # fmt: skip


register_check(CHECK, check_unit_exec, order=11, phases=["doctor"])
register_check(ENV_CHECK, check_legacy_env, order=12, phases=["doctor"])
