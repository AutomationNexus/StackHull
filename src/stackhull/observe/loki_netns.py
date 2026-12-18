"""Keep Loki's login gateway in Loki's live network namespace.

The gateway joins Loki's namespace (``netns: main``, compose ``network_mode: service:main``). A Loki that restarts on
its own (its restart policy after an out-of-memory kill, a start of Loki alone) gets a new namespace; the gateway
stays in the dead one and Loki is unreachable behind it until the gateway restarts too. Docker re-resolves
``container:<id>`` at the gateway's start, so restarting it is the repair.

``repair`` runs on the scheduler thread every ``EVERY_S`` seconds: when both run and Loki started after the gateway,
or the gateway joined a container that is not today's Loki, it restarts the gateway under ``app:loki`` (a busy lock
skips this tick: a redeploy or start of Loki brings the gateway up beside it anyway). Never raises.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any

from stackhull.core import locks, naming
from stackhull.core.scheduler import Interval

log = logging.getLogger(__name__)

APP = "loki"
MAIN = naming.PREFIX + APP
GATEWAY = f"{MAIN}-gateway"
KIND = "observe.loki_netns"
EVERY_S = 60
LOCK_WAIT_S = 1.0
_STAMP = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)")


def _started(info: dict) -> datetime | None:
    """Parse Docker's ``State.StartedAt`` (RFC 3339 with up to nine fraction digits); ``None`` when unset or odd."""
    m = _STAMP.fullmatch(str((info.get("State") or {}).get("StartedAt") or ""))
    if m is None:
        return None
    frac = (m.group(2) or "").ljust(6, "0")[:6]
    zone = "+00:00" if m.group(3) == "Z" else m.group(3)
    stamp = datetime.fromisoformat(f"{m.group(1)}.{frac}{zone}")
    return None if stamp.year < 2000 else stamp.astimezone(UTC)  # Docker writes year 1 for "never started"


def stale(docker: Any) -> bool:
    """Whether the running gateway sits in a namespace that is not the running Loki's."""
    main, gate = docker.inspect_container(MAIN), docker.inspect_container(GATEWAY)
    if not main or not gate:
        return False
    if not ((main.get("State") or {}).get("Running") and (gate.get("State") or {}).get("Running")):
        return False
    mode = str((gate.get("HostConfig") or {}).get("NetworkMode") or "")
    if mode.startswith("container:") and mode.partition(":")[2] not in (main.get("Id"), MAIN):
        return True  # it joined a Loki that was since recreated
    m_start, g_start = _started(main), _started(gate)
    return m_start is not None and g_start is not None and m_start > g_start


def repair(rt: Any) -> bool:
    """Restart the gateway when it is stranded; return whether it was restarted."""
    try:
        if not stale(rt.docker):
            return False
        with locks.acquire(f"app:{APP}", timeout=LOCK_WAIT_S, owner=KIND, paths=rt.paths):
            if not stale(rt.docker):  # a job that held the lock may have fixed it
                return False
            rt.docker.restart_container(GATEWAY)
        log.warning("loki gateway was in a namespace Loki left (Loki restarted alone); restarted it")
        return True
    except (locks.LockBusy, locks.LockOrderError):
        return False
    except Exception as exc:
        log.warning("loki gateway check failed (%s); the next tick retries", type(exc).__name__)
        return False


def register_schedule(scheduler: Any) -> None:
    """Check every ``EVERY_S`` seconds, inline on the scheduler thread (no job row; a restart is logged)."""
    scheduler.register(KIND, Interval(EVERY_S, jitter=5), repair)
