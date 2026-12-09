"""Doctor check ``install.cli_link`` and its fix: the ``stackhull`` command on PATH for an /opt/stackhull install.

Notes
-----
install.sh links ``/usr/local/bin/stackhull`` -> ``/opt/stackhull/current/bin/cs`` unless something else already
provides that name. A host installed before that rule changed can lack the link; ``cs doctor --fix install.cli_link``
adds it with the same guard: a foreign file or link is never replaced. The link goes through ``current``, so it
survives self-updates. The service's own PATH may lack ``/usr/local/bin``, so the check also looks in the standard
directories, not only the process PATH. ``CS_INSTALL_ROOT`` re-roots every path (tests, as in ``v1_guard``).
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from stackhull.core.checks import CheckContext, CheckResult, register_check

CHECK = "install.cli_link"
_OPT = "/opt/stackhull"
_LINK = "/usr/local/bin/stackhull"
_TARGET = "/opt/stackhull/current/bin/cs"
_STD_DIRS = ("/usr/local/sbin", "/usr/local/bin", "/usr/sbin", "/usr/bin", "/sbin", "/bin")


def _root() -> str:
    return os.environ.get("CS_INSTALL_ROOT", "")


def is_opt_install() -> bool:
    """Return True when this process runs from the /opt/stackhull install (``sys.prefix`` or the binary)."""
    opt = Path(_root() + _OPT).resolve()
    for p in (Path(sys.prefix), Path(sys.argv[0]) if sys.argv and sys.argv[0] else None):
        if p is None:
            continue
        try:
            r = p.resolve()
        except OSError:
            continue
        if r == opt or opt in r.parents:
            return True
    return False


def _provider() -> Path | None:
    """Return what provides ``stackhull``: the standard link location, else any standard directory or the PATH."""
    root = _root()
    link = Path(root + _LINK)
    if link.exists() or link.is_symlink():
        return link
    dirs = [root + d for d in _STD_DIRS] + os.environ.get("PATH", "").split(os.pathsep)
    found = shutil.which("stackhull", path=os.pathsep.join(d for d in dirs if d))
    return Path(found) if found else None


def check_cli_link(ctx: CheckContext) -> CheckResult | None:
    """Warn when an /opt/stackhull install has no ``stackhull`` command; ``None`` on a dev or pip install."""
    if not is_opt_install():
        return None
    found = _provider()
    if found is not None:
        return CheckResult(CHECK, "ok", f"the stackhull command is provided ({found})")
    return CheckResult(CHECK, "warn", "no stackhull command is on this host's PATH (cs works)",
                       f"run `sudo cs doctor --fix {CHECK}` to link {_LINK}")  # fmt: skip


def fix_cli_link(*, euid: int) -> str:
    """Create ``/usr/local/bin/stackhull`` -> ``/opt/stackhull/current/bin/cs``; return what was done.

    Raises ``PermissionError`` when not root and ``RuntimeError`` when something else already has the name. Running
    it again, or after install.sh linked it, changes nothing.
    """
    if euid != 0:
        raise PermissionError("run as root")
    root = _root()
    link = Path(root + _LINK)
    if link.is_symlink() and os.readlink(link) == _TARGET:
        return "already linked"
    if link.exists() or link.is_symlink():
        raise RuntimeError(f"{_LINK} exists and is not Stackhull's link; it was left alone")
    other = _provider()
    if other is not None:
        raise RuntimeError(f"{other} already provides stackhull; it was left alone")
    link.parent.mkdir(parents=True, exist_ok=True)
    tmp = link.with_name(link.name + ".new")
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    tmp.symlink_to(_TARGET)
    os.replace(tmp, link)
    return f"linked {_LINK} -> {_TARGET}"


register_check(CHECK, check_cli_link, order=11, phases=["doctor"])
