"""Dispatch: queue, channel routing, dedup, rate limit and retries.

``Dispatcher.sink`` is appended to ``notify.SINKS``. It only enqueues; one worker thread does the
routing and the sends, so a slow or broken channel never blocks the emitting job. Dedup state,
rate-limit counters and pending retries are in memory (a restart may repeat one message).
A final failure writes one ``notify.failed`` activity row and nothing else: never a notification
about a notification. The first message the rate limit drops for a channel writes one such row too.

What became of an event is told to the ``OUTCOMES`` listener of its name, once: ``delivered`` (a channel
took it), ``unwanted`` (no channel is subscribed) or ``failed`` (every channel that wants it failed for
good or dropped it). After ``failed`` the same event may be sent again at once.
"""

from __future__ import annotations

import heapq
import itertools
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from types import ModuleType
from typing import Any

from stackhull import notify
from stackhull.core import activity
from stackhull.core.db import now_iso
from stackhull.core.redaction import redact
from stackhull.notify import channels, discord, events, ntfy, smtp, telegram
from stackhull.notify.transport import Message, SendResult

log = logging.getLogger(__name__)

RETRY_DELAYS = (10, 60, 300, 1800, 7200)  # the two late ones outlast a mail or ntfy server's restart
RATE_MAX = 20
RATE_WINDOW = 600
NO_RETRY = ("config", "secret_missing")  # retrying cannot fix these
SENDERS: dict[str, ModuleType] = {"ntfy": ntfy, "discord": discord, "telegram": telegram, "smtp": smtp}

Listener = Callable[[Any, dict[str, Any], str], None]  # (rt, the event's data, outcome); on the worker's thread
OUTCOMES: dict[str, Listener] = {}


@dataclass
class _Occurrence:
    """One routed event and the channels whose result is still open."""

    event: str
    data: dict[str, Any]
    open: int = 1  # the routing itself, so a result during it does not settle the event early
    failed: bool = False
    told: bool = False


class Dispatcher:
    """Routes events to subscribed channels on its own thread; ``clock`` is injectable."""

    def __init__(self, rt: Any, *, clock: Callable[[], float] = time.monotonic, threaded: bool = True) -> None:
        self.rt, self.clock = rt, clock
        self._cv = threading.Condition()
        self._rate = threading.Lock()  # the worker and a test send share the counters
        self._inbox: deque[tuple[str, dict[str, Any]]] = deque()
        self._timers: list[tuple[float, int, tuple[Any, ...]]] = []
        self._seq = itertools.count()
        self._seen: dict[str, float] = {}
        self._sent: dict[str, deque[float]] = {}
        self._suppressed: dict[str, int] = {}
        self._dropping: set[str] = set()  # channels whose present run of drops has its activity row
        self._stop = False
        self._thread: threading.Thread | None = None
        if threaded:
            self._thread = threading.Thread(target=self._run, name="hull-notify", daemon=True)
            self._thread.start()

    # -- entry points ------------------------------------------------------------------------

    def sink(self, event: str, data: dict[str, Any]) -> None:
        """Enqueue as a ``notify.SINKS`` callable and return; never raises."""
        try:
            with self._cv:
                self._inbox.append((event, dict(data)))
                self._cv.notify()
        except Exception:
            log.exception("notification %s could not be queued", event)
            self._tell(event, data, "failed")

    def stop(self) -> None:
        """Stop the worker thread; queued work and pending retries are dropped."""
        with self._cv:
            self._stop = True
            self._cv.notify()
        if self._thread:
            self._thread.join(timeout=5)

    def step(self) -> int:
        """Handle everything queued and every retry that is due; return how many items."""
        done = 0
        while True:
            with self._cv:
                if self._inbox:
                    item: tuple[Any, ...] = ("event", *self._inbox.popleft())
                elif self._timers and self._timers[0][0] <= self.clock():
                    item = heapq.heappop(self._timers)[2]
                else:
                    return done
            done += 1
            try:
                self._handle(item)
            except Exception:
                log.exception("notification dispatch failed")
                if item[0] == "event":
                    self._tell(item[1], item[2], "failed")
                else:
                    self._settle(item[5], "failed")

    def send_test(self, channel_id: str, *, actor: str = "operator") -> dict[str, Any]:
        """One synchronous attempt: exempt from dedup, not from the rate limit."""
        ch = channels.get(self.rt.db, channel_id)
        if ch is None:
            raise channels.ChannelError("no such channel")
        if not self._allow(ch.id):
            result = SendResult(False, "rate_limited")
        else:
            msg = self._labelled(
                Message("StackHull test notification", "This is a test message.", "info", self._panel_url())
            )
            result = self._send(ch, msg)
            channels.record_result(self.rt.db, ch.id, now_iso(), result.ok, result.error_class, result.status)
        out = {"ok": result.ok, "error_class": result.error_class, "status": result.status}
        activity.record(self.rt.db, actor=actor, action="notify.test", target=ch.id, detail=out)
        return out

    # -- worker ------------------------------------------------------------------------------

    def _run(self) -> None:
        while True:
            with self._cv:
                if self._stop:
                    return
                if not self._inbox and not (self._timers and self._timers[0][0] <= self.clock()):
                    wait = self._timers[0][0] - self.clock() if self._timers else None
                    self._cv.wait(timeout=None if wait is None else max(0.05, min(wait, 30)))
                    continue
            self.step()

    def _handle(self, item: tuple[Any, ...]) -> None:
        if item[0] == "event":
            self._route(item[1], item[2])
        else:
            self._attempt(*item[1:])

    def _panel_url(self) -> str | None:
        edge = self.rt.settings.edge
        if edge.domain:
            return f"https://{edge.panel_host}.{edge.domain}/"
        # No domain of its own (a site behind another site's edge): the first configured public panel host is the URL.
        hosts = getattr(edge, "panel_hosts", None) or ()
        return f"https://{hosts[0]}/" if hosts else None

    def _labelled(self, msg: Message) -> Message:
        """Prefix the title with this install's site identity (name, else id), so an operator knows which site sent it."""
        site = getattr(self.rt.settings, "site", None)
        label = (getattr(site, "name", None) or getattr(site, "id", None) or "").strip()
        if not label:
            return msg
        return replace(msg, title=f"[{redact(label)}] {msg.title}")

    @staticmethod
    def _key(event: str, fields: dict[str, str]) -> str:
        return f"{event}|{events.dedup_key(event, fields)}"

    def _fresh(self, event: str, fields: dict[str, str]) -> bool:
        spec, now = events.EVENTS[event], self.clock()
        key = self._key(event, fields)
        if len(self._seen) > 2000:  # expired windows go; of the permanent keys the oldest half
            live = {k: t for k, t in self._seen.items() if t > now}
            self._seen = dict(list(live.items())[len(live) // 2:]) if len(live) > 1500 else live
        if self._seen.get(key, 0) > now:
            return False
        self._seen[key] = float("inf") if spec.window is None else now + spec.window
        return True

    def _route(self, event: str, data: dict[str, Any]) -> None:
        if event not in events.EVENTS:
            return
        if not self._fresh(event, events.payload(event, data)):
            self._tell(event, data, "delivered")  # the first message speaks for this one; it still may report "failed"
            return
        msg = self._labelled(events.build(event, data, self._panel_url()))
        occ = _Occurrence(event, data)
        for ch in channels.all_channels(self.rt.db):
            if ch.enabled and event in ch.events:
                occ.open += 1
                try:
                    self._attempt(ch.id, event, msg, 0, occ)
                except Exception:  # one channel's trouble must not keep the message from the others
                    log.exception("notification %s could not be handed to channel %s", event, ch.id)
                    self._settle(occ, "failed")
        self._settle(occ)

    def _settle(self, occ: _Occurrence, result: str | None = None) -> None:
        """Close one open result (``None``: the channel no longer wants it) and tell the outcome once it is known."""
        occ.open -= 1
        occ.failed = occ.failed or result == "failed"
        if occ.told or (result != "delivered" and occ.open > 0):
            return
        occ.told = True
        outcome = "delivered" if result == "delivered" else "failed" if occ.failed else "unwanted"
        self._tell(occ.event, occ.data, outcome)

    def _tell(self, event: str, data: dict[str, Any], outcome: str) -> None:
        listener = OUTCOMES.get(event)
        if listener is None:
            return
        try:
            if outcome == "failed":
                self._seen.pop(self._key(event, events.payload(event, data)), None)
            listener(self.rt, data, outcome)
        except Exception:
            log.exception("the outcome of notification %s could not be handled", event)

    def _allow(self, channel_id: str) -> bool:
        with self._rate:
            now, sent = self.clock(), self._sent.setdefault(channel_id, deque())
            while sent and sent[0] <= now - RATE_WINDOW:
                sent.popleft()
            if len(sent) >= RATE_MAX:
                self._suppressed[channel_id] = self._suppressed.get(channel_id, 0) + 1
                return False
            sent.append(now)
            return True

    def _send(self, ch: channels.Channel, msg: Message) -> SendResult:
        try:
            result = SENDERS[ch.kind].send(ch, channels.secret_values(self.rt.secrets, ch), msg)
            return result if isinstance(result, SendResult) else SendResult(False, "sender_error")
        except channels.ChannelError:
            return SendResult(False, "secret_missing")
        except Exception:
            log.exception("%s sender raised", ch.kind)  # redaction covers the log; no str(exc) kept
            return SendResult(False, "sender_error")

    def _give_up(self, channel_id: str, event: str, error_class: str | None, status: int | None) -> None:
        try:
            activity.record(self.rt.db, actor="system", action="notify.failed", target=channel_id,
                            detail={"event": event, "error_class": error_class, "status": status})  # fmt: skip
        except Exception:
            log.exception("the failure of channel %s could not be recorded", channel_id)

    def _note_result(self, channel_id: str, result: SendResult) -> None:
        """Remember the result for the channel list; a database that cannot be written changes nothing else."""
        try:
            channels.record_result(self.rt.db, channel_id, now_iso(), result.ok, result.error_class, result.status)
        except Exception:
            log.exception("the last result of channel %s could not be recorded", channel_id)

    def _attempt(self, channel_id: str, event: str, msg: Message, attempt: int, occ: _Occurrence) -> None:
        ch = channels.get(self.rt.db, channel_id)
        if ch is None or not ch.enabled:
            self._settle(occ)
            return
        if attempt == 0:  # retries of an accepted message do not count again
            if not self._allow(ch.id):
                if ch.id not in self._dropping:  # one row per run of drops, not one per message of a flood
                    self._dropping.add(ch.id)
                    self._give_up(ch.id, event, "rate_limited", None)
                self._settle(occ, "failed")
                return
            self._dropping.discard(ch.id)
            with self._rate:
                n = self._suppressed.pop(ch.id, 0)
            if n:
                msg = replace(msg, body=f"{msg.body}\n{n} notifications suppressed")
        result = self._send(ch, msg)
        self._note_result(ch.id, result)
        if result.ok:
            self._settle(occ, "delivered")
            return
        if result.error_class in NO_RETRY or attempt >= len(RETRY_DELAYS):
            self._give_up(ch.id, event, result.error_class, result.status)
            self._settle(occ, "failed")
            return
        with self._cv:
            due = self.clock() + RETRY_DELAYS[attempt]
            heapq.heappush(self._timers, (due, next(self._seq), ("send", ch.id, event, msg, attempt + 1, occ)))
            self._cv.notify()


_current: Dispatcher | None = None


def start(rt: Any) -> None:
    """Startup hook: register the dispatcher as a sink and the ``job_failed`` listener."""
    global _current
    old, _current = _current, Dispatcher(rt)
    notify.SINKS[:] = [s for s in notify.SINKS if getattr(s, "__self__", None) is not old]
    notify.SINKS.append(_current.sink)
    rt.runner.add_listener(events.job_listener(rt.runner))
    if old:
        old.stop()


def running(rt: Any) -> bool:
    """Return whether a dispatcher serves ``rt``, so an emitted event will get an outcome."""
    return _current is not None and _current.rt is rt


def stop() -> None:
    """Shutdown hook: stop the worker and retry thread and leave ``notify.SINKS``."""
    global _current
    old, _current = _current, None
    if old:
        notify.SINKS[:] = [s for s in notify.SINKS if getattr(s, "__self__", None) is not old]
        old.stop()


def send_test(rt: Any, channel_id: str, *, actor: str = "operator") -> dict[str, Any]:
    """Test one channel through the running dispatcher (its rate limit), or a throwaway one."""
    d = _current if _current is not None and _current.rt is rt else Dispatcher(rt, threaded=False)
    return d.send_test(channel_id, actor=actor)
