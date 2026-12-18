"""Per-agent push quotas of the observe ingest: an in-memory token bucket per agent and measure.

Each bucket holds at most one minute's allowance (``Limits.quota_*_per_min``) and refills continuously at that rate,
so an agent may burst up to a minute's worth and then push at the rate. A push the bucket cannot cover takes
nothing and raises ``OverQuota`` with the seconds until it could (the ingest answers 429 with ``Retry-After``).
A push the hub then could not take (busy, or its store failed) is given back with ``give``, so a retry is not
charged twice. The state lives in this process only: a restart starts every agent with a full bucket.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable

MAX_RETRY_S = 60


class OverQuota(Exception):
    """A push over the agent's per-minute allowance of ``what``; ``retry_after`` is in whole seconds (1-60)."""

    def __init__(self, what: str, retry_after: int) -> None:
        super().__init__(f"over the per-minute {what} quota")
        self.what, self.retry_after = what, retry_after


class Buckets:
    """Token buckets keyed by ``(agent, what)``; thread-safe."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._state: dict[tuple[str, str], tuple[float, float]] = {}  # -> (tokens, at)

    def take(self, agent: str, what: str, amount: int, per_minute: int) -> None:
        """Take ``amount`` from the agent's ``what`` bucket, or raise ``OverQuota`` and take nothing."""
        if per_minute <= 0 or amount <= 0:
            return
        rate = per_minute / 60.0
        now = self._clock()
        with self._lock:
            tokens, at = self._state.get((agent, what), (float(per_minute), now))
            tokens = min(float(per_minute), tokens + (now - at) * rate)
            if amount > tokens:
                self._state[(agent, what)] = (tokens, now)
                wait = math.ceil((min(amount, per_minute) - tokens) / rate) if amount <= per_minute else MAX_RETRY_S
                raise OverQuota(what, max(1, min(MAX_RETRY_S, wait)))
            self._state[(agent, what)] = (tokens - amount, now)

    def give(self, agent: str, what: str, amount: int, per_minute: int) -> None:
        """Give back ``amount`` taken by ``take`` (the push it paid for was not taken); never above a full bucket."""
        if per_minute <= 0 or amount <= 0:
            return
        rate = per_minute / 60.0
        now = self._clock()
        with self._lock:
            tokens, at = self._state.get((agent, what), (float(per_minute), now))
            self._state[(agent, what)] = (min(float(per_minute), tokens + (now - at) * rate + amount), now)
