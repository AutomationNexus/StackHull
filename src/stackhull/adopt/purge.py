"""``cs adopt --purge-old``: remove the predecessor's unit, install tree and alias (WP-3).

Only after a verified adoption. The snapshot and ledger in the run directory stay as evidence;
the state and config directories must already have been moved (their old paths absent) or this
refuses — a purge running after a rollback would delete the restored predecessor.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from stackhull.adopt.apply import AdoptError
from stackhull.adopt.detect import Layout
from stackhull.adopt.ledger import ROOT, Ledger
from stackhull.core.systemd import Systemd, SystemdError

_DENY = {Path(p) for p in ("/", "/etc", "/var", "/var/lib", "/opt", "/usr", "/home", "/root", "/srv")}


def _remove_tree(path: Path) -> None:
    real = Path(os.path.realpath(path))
    if real in _DENY:
        raise AdoptError(f"refusing to remove {path}: it is a system directory")
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def purge(
    *, layout: Layout = Layout(), root: Path | str = ROOT, systemd: Systemd | None = None,
    out: Callable[[str], None] | None = None,
) -> Ledger:  # fmt: skip
    """Delete the predecessor unit, ``/opt/cognitivesystems`` and the alias (the snapshot stays)."""
    say = out or print
    led = Ledger.newest(root)
    if led is None:
        raise AdoptError("no adoption run found on this host")
    if led.state != "applied":
        raise AdoptError(
            f"the newest adoption run is {led.state}; purge only after a verified adoption "
            "(`cs adopt --apply` must finish with verify and finalize)"
        )
    if layout.state.exists() or layout.etc.exists():
        raise AdoptError(
            f"{layout.state} or {layout.etc} exists again — this host looks rolled back; "
            "refusing to purge the predecessor it is running from"
        )
    sysd = systemd or Systemd()
    with suppress(SystemdError):
        if layout.unit.is_file() and sysd.is_active(layout.unit_name):
            sysd.stop(layout.unit_name)
    with suppress(SystemdError):
        sysd.disable(layout.unit_name)
    if layout.unit.is_file():
        layout.unit.unlink()
        sysd.daemon_reload()
        say(f"removed {layout.unit}")
    if layout.opt.exists() or layout.opt.is_symlink():
        _remove_tree(layout.opt)
        say(f"removed {layout.opt}")
    if layout.alias.is_symlink() and os.readlink(layout.alias) == str(layout.exec_path):
        layout.alias.unlink()
        say(f"removed {layout.alias}")
    led.set_state("purged")
    say(f"the snapshot and ledger stay in {led.run_dir}")
    return led
