"""Routing, retries, dedup, the rate limit and the never-block rule (fake clock, stub senders)."""

from __future__ import annotations

import json
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from stackhull import notify
from stackhull.core.db import Database
from stackhull.core.secrets import SecretStore
from stackhull.notify import channels, dispatch
from stackhull.notify.transport import SendResult

HOOK = "https://discord.example.com/api/webhooks/42/TEST-webhook-token-not-real"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class World:
    """A runtime with a database and secrets, a fake clock and a recording stub sender."""

    def __init__(self, state_dir, monkeypatch):
        self.db = Database(state_dir.db)
        self.db.migrate()
        self.store = SecretStore(state_dir, self.db)
        self.edge = SimpleNamespace(domain="", panel_host="cs")
        self.rt = SimpleNamespace(db=self.db, secrets=self.store, settings=SimpleNamespace(edge=self.edge))
        self.clock, self.sent, self.results = Clock(), [], []
        stub = SimpleNamespace(send=self._send)
        monkeypatch.setattr(dispatch, "SENDERS", {k: stub for k in dispatch.SENDERS})
        self.d = dispatch.Dispatcher(self.rt, clock=self.clock, threaded=False)

    def _send(self, channel, secrets, message):
        self.sent.append((channel.id, message))
        if not self.results:
            return SendResult(True)
        out = self.results[0] if len(self.results) == 1 else self.results.pop(0)
        if isinstance(out, Exception):
            raise out
        return out

    def channel(self, cid="d1", events=("cert_failed",), *, enabled=True):
        channels.save(self.db, self.store, cid, "discord", {}, events, enabled=enabled,
                      secret_values={"webhook": HOOK})  # fmt: skip

    def emit(self, event, **data):
        self.d.sink(event, data)
        return self.d.step()

    def advance(self, seconds):
        self.clock.t += seconds
        return self.d.step()

    def failed_rows(self):
        return self.db.connection().execute("SELECT * FROM activity WHERE action = 'notify.failed'").fetchall()


@pytest.fixture
def w(state_dir, monkeypatch):
    world = World(state_dir, monkeypatch)
    yield world
    world.d.stop()
    world.db.close()


def test_routes_only_to_enabled_subscribed_channels(w):
    w.channel("on", ["cert_failed"])
    w.channel("off", ["cert_failed"], enabled=False)
    w.channel("other", ["backup_failed"])
    w.emit("cert_failed", name="default", job_id=1)
    assert [cid for cid, _ in w.sent] == ["on"]
    assert w.sent[0][1].title == "Certificate failed: default"


def test_unknown_events_and_no_channels_send_nothing(w):
    w.emit("cert_failed", name="default", job_id=1)
    w.channel()
    w.emit("not_an_event", job_id=1)
    assert w.sent == []


def test_retries_shortly_then_after_30_minutes_and_2_hours_then_one_activity_row(w):
    w.channel()
    w.results = [SendResult(False, "http", 500)]
    w.emit("cert_failed", name="default", job_id=1)
    assert len(w.sent) == 1
    w.advance(9)
    assert len(w.sent) == 1
    w.advance(1)
    assert len(w.sent) == 2
    w.advance(59)
    assert len(w.sent) == 2
    w.advance(1)
    assert len(w.sent) == 3
    w.advance(299)
    assert len(w.sent) == 3 and w.failed_rows() == []
    w.advance(1)
    assert len(w.sent) == 4
    w.advance(1799)
    assert len(w.sent) == 4
    w.advance(1)
    assert len(w.sent) == 5
    w.advance(7199)
    assert len(w.sent) == 5 and w.failed_rows() == []
    w.advance(1)
    assert len(w.sent) == 6
    (row,) = w.failed_rows()
    assert (row["actor"], row["target"]) == ("system", "d1")
    assert json.loads(row["detail_json"]) == {"event": "cert_failed", "error_class": "http", "status": 500}
    w.advance(50000)
    assert len(w.sent) == 6 and len(w.failed_rows()) == 1  # nothing further, and no notification about it


def test_a_retry_that_succeeds_stops_retrying(w):
    w.channel()
    w.results = [SendResult(False, "timeout"), SendResult(True)]
    w.emit("cert_failed", name="default", job_id=1)
    w.advance(10)
    w.advance(5000)
    assert len(w.sent) == 2 and w.failed_rows() == []
    assert channels.get(w.db, "d1").last_result["ok"] is True


def test_a_config_error_is_not_retried(w):
    w.channel()
    w.results = [SendResult(False, "config")]
    w.emit("cert_failed", name="default", job_id=1)
    w.advance(5000)
    assert len(w.sent) == 1 and len(w.failed_rows()) == 1


def test_a_sender_that_raises_is_contained_and_retried(w, caplog):
    w.channel()
    w.results = [RuntimeError(f"boom {HOOK}")]
    w.emit("cert_failed", name="default", job_id=1)
    assert len(w.sent) == 1
    w.advance(10)
    assert len(w.sent) == 2
    assert "TEST-webhook-token-not-real" not in repr([tuple(r) for r in w.failed_rows()])


def test_dedup_per_event_keys(w):
    w.channel("d1", ["cert_failed", "update_applied", "cert_verify_failed", "health_failed", "update_available"])
    for _ in range(2):
        w.emit("cert_failed", name="default", job_id=1)
    assert len(w.sent) == 1
    w.emit("cert_failed", name="other", job_id=2)  # another cert
    assert len(w.sent) == 2
    w.advance(6 * 3600 + 1)
    w.emit("cert_failed", name="default", job_id=3)  # the 6 h window is over
    assert len(w.sent) == 3
    n = len(w.sent)
    w.emit("update_applied", app="a", container="main", job_id=7)
    w.emit("update_applied", app="a", container="main", job_id=7)
    w.emit("update_applied", app="a", container="main", job_id=8)
    assert len(w.sent) == n + 2  # once per job id
    n = len(w.sent)
    w.emit("cert_verify_failed", name="default", endpoint="edge:443", job_id=1)  # no version: job id is the key
    w.emit("cert_verify_failed", name="default", endpoint="edge:443", job_id=1)
    w.emit("cert_verify_failed", name="default", endpoint="edge:443", job_id=2)
    assert len(w.sent) == n + 2
    n = len(w.sent)
    for _ in range(3):
        w.emit("update_available", app="a", container="main", digest="sha256:" + "ab" * 32)
    w.emit("update_available", app="a", container="main", digest="sha256:" + "cd" * 32)
    assert len(w.sent) == n + 2  # once per new digest


def test_health_failed_repeats_only_after_an_hour(w):
    w.channel("d1", ["health_failed"])
    w.emit("health_failed", app="sonarr", container="hull-sonarr")
    w.advance(1800)
    w.emit("health_failed", app="sonarr", container="hull-sonarr")
    assert len(w.sent) == 1
    w.advance(1801)
    w.emit("health_failed", app="sonarr", container="hull-sonarr")
    assert len(w.sent) == 2


def test_a_reopened_daemon_episode_notifies_again_within_the_hour(w, monkeypatch):
    from stackhull.lifecycle import docker_watch

    docker_watch.reset()
    monkeypatch.setattr(notify, "SINKS", [w.d.sink])
    w.channel("d1", ["docker_unreachable"])
    try:
        docker_watch.note_down()  # the episode opens: one notification
        w.d.step()
        assert [m.title for _, m in w.sent] == ["Docker daemon is unreachable"]
        docker_watch.note_down()  # still the same episode: deduplicated, not a second message
        w.d.step()
        assert len(w.sent) == 1
        docker_watch.note_ok()  # the daemon answers, then is lost again inside the hour
        docker_watch.note_down()
        w.d.step()
        assert len(w.sent) == 2  # a new episode has its own key
        assert w.clock.t - 1000.0 < dispatch.events.HOUR
    finally:
        docker_watch.reset()


def test_rate_limit_drops_excess_and_the_next_send_says_how_many(w):
    w.channel("d1", ["job_failed"])
    for i in range(20):
        w.emit("job_failed", job_id=i)
    assert len(w.sent) == 20
    w.emit("job_failed", job_id=100)
    w.emit("job_failed", job_id=101)
    assert len(w.sent) == 20  # dropped, not queued
    w.advance(601)
    w.emit("job_failed", job_id=102)
    assert len(w.sent) == 21 and "2 notifications suppressed" in w.sent[-1][1].body
    w.emit("job_failed", job_id=103)
    assert "suppressed" not in w.sent[-1][1].body


def test_a_run_of_drops_leaves_one_activity_row(w):
    w.channel("d1", ["job_failed"])
    for i in range(23):
        w.emit("job_failed", job_id=i)
    (row,) = w.failed_rows()
    assert json.loads(row["detail_json"]) == {"event": "job_failed", "error_class": "rate_limited", "status": None}
    w.advance(601)
    for i in range(100, 122):
        w.emit("job_failed", job_id=i)
    assert len(w.failed_rows()) == 2  # a later run of drops is told again


@pytest.fixture
def told(monkeypatch):
    got = []
    monkeypatch.setitem(dispatch.OUTCOMES, "health_failed", lambda rt, data, outcome: got.append(outcome))
    return got


def sick(w):
    return w.emit("health_failed", app="sonarr", container="hull-sonarr")


def test_the_outcome_is_told_once_when_the_first_channel_delivers(w, told):
    w.channel("d1", ["health_failed"])
    w.channel("d2", ["health_failed"])
    w.results = [SendResult(False, "http", 500), SendResult(True), SendResult(False, "http", 500)]
    sick(w)
    assert told == ["delivered"]
    for delay in dispatch.RETRY_DELAYS:
        w.advance(delay)
    assert told == ["delivered"] and len(w.failed_rows()) == 1


def test_no_subscribed_channel_is_unwanted(w, told):
    w.channel("d1", ["cert_failed"])
    sick(w)
    assert told == ["unwanted"]


def test_a_channel_switched_off_during_the_waits_no_longer_counts(w, told):
    w.channel("d1", ["health_failed"])
    w.results = [SendResult(False, "timeout")]
    sick(w)
    w.channel("d1", ["health_failed"], enabled=False)
    w.advance(10)
    assert told == ["unwanted"]


def test_after_a_final_failure_the_same_event_is_sent_again_at_once(w, told):
    w.channel("d1", ["health_failed"])
    w.results = [SendResult(False, "config"), SendResult(True)]
    sick(w)
    assert told == ["failed"]
    sick(w)  # inside the hour in which a delivered message is not repeated
    assert told == ["failed", "delivered"] and len(w.sent) == 2


def test_a_dropped_message_is_failed(w, told):
    w.channel("d1", ["job_failed", "health_failed"])
    for i in range(20):
        w.emit("job_failed", job_id=i)
    sick(w)
    assert told == ["failed"] and len(w.failed_rows()) == 1


def test_an_error_while_routing_is_failed_not_silence(w, told, monkeypatch):
    def broken(_db):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(channels, "all_channels", broken)
    sick(w)
    assert told == ["failed"]


def locked(*a, **kw):
    raise sqlite3.OperationalError("database is locked")


def test_a_result_that_cannot_be_recorded_neither_stops_the_others_nor_hides_the_delivery(w, told, monkeypatch):
    w.channel("a", ["health_failed"])
    w.channel("b", ["health_failed"])
    monkeypatch.setattr(channels, "record_result", locked)
    w.emit("health_failed", app="sonarr")
    assert [cid for cid, _ in w.sent] == ["a", "b"] and told == ["delivered"]


def test_a_failure_that_cannot_be_recorded_is_still_retried_and_told(w, told, monkeypatch):
    w.channel("a", ["health_failed"])
    w.results = [SendResult(False, "http", 500)]
    monkeypatch.setattr(channels, "record_result", locked)
    monkeypatch.setattr(dispatch.activity, "record", locked)
    w.emit("health_failed", app="sonarr")
    for delay in dispatch.RETRY_DELAYS:
        assert told == []
        w.advance(delay)
    assert len(w.sent) == 1 + len(dispatch.RETRY_DELAYS) and told == ["failed"]


def test_an_error_at_one_channel_leaves_the_others_and_the_outcome_alone(w, told, monkeypatch):
    w.channel("a", ["health_failed"])
    w.channel("b", ["health_failed"])
    real = channels.get
    monkeypatch.setattr(channels, "get", lambda db, cid: locked() if cid == "a" else real(db, cid))
    w.emit("health_failed", app="sonarr")
    assert [cid for cid, _ in w.sent] == ["b"] and told == ["delivered"]


def test_retries_do_not_count_against_the_rate_limit(w):
    w.channel("d1", ["job_failed"])
    w.results = [SendResult(False, "timeout"), SendResult(True)]
    w.emit("job_failed", job_id=1)
    w.advance(10)
    assert len(w.sent) == 2 and len(w.d._sent["d1"]) == 1


def test_send_test_is_synchronous_exempt_from_dedup_and_limited(w):
    w.channel()
    assert w.d.send_test("d1") == {"ok": True, "error_class": None, "status": None}
    assert w.d.send_test("d1")["ok"] is True  # no dedup
    row = w.db.connection().execute("SELECT * FROM activity WHERE action = 'notify.test'").fetchone()
    assert (row["actor"], row["target"]) == ("operator", "d1")
    for _ in range(18):
        w.d.send_test("d1")
    assert w.d.send_test("d1")["error_class"] == "rate_limited"
    with pytest.raises(channels.ChannelError):
        w.d.send_test("nope")


def test_a_test_send_failure_is_one_attempt_with_an_error_class(w):
    w.channel()
    w.results = [SendResult(False, "http", 404)]
    assert w.d.send_test("d1") == {"ok": False, "error_class": "http", "status": 404}
    w.advance(5000)
    assert len(w.sent) == 1 and w.failed_rows() == []


def test_panel_link_only_with_a_domain(w):
    w.channel()
    w.emit("cert_failed", name="a", job_id=1)
    w.edge.domain = "example.com"
    w.emit("cert_failed", name="b", job_id=2)
    assert w.sent[0][1].url is None and w.sent[1][1].url == "https://cs.example.com/"


def test_panel_link_falls_back_to_the_first_configured_panel_host(w):
    w.channel()
    w.edge.panel_hosts = []
    w.emit("cert_failed", name="a", job_id=1)
    w.edge.panel_hosts = ["observers.example.net", "other.example.net"]
    w.emit("cert_failed", name="b", job_id=2)
    w.edge.domain = "example.com"
    w.edge.panel_host = "panel"
    w.emit("cert_failed", name="c", job_id=3)
    assert w.sent[0][1].url is None
    assert w.sent[1][1].url == "https://observers.example.net/"
    assert w.sent[2][1].url == "https://panel.example.com/"  # the site's own edge domain wins


def test_emit_returns_at_once_and_a_blocked_sender_never_blocks_the_caller(state_dir, monkeypatch):
    world = World(state_dir, monkeypatch)
    release, entered = threading.Event(), threading.Event()

    def slow(channel, secrets, message):
        entered.set()
        release.wait(10)
        return SendResult(True)

    monkeypatch.setattr(dispatch, "SENDERS", {k: SimpleNamespace(send=slow) for k in dispatch.SENDERS})
    d = dispatch.Dispatcher(world.rt)  # a real worker thread
    monkeypatch.setattr(notify, "SINKS", [d.sink])
    try:
        world.channel()
        notify.emit("cert_failed", name="default", job_id=1)
        assert entered.wait(5)
        notify.emit("cert_failed", name="other", job_id=2)  # the worker is stuck in the sender; still returns
        notify.emit("cert_failed", name="third", job_id=3)
    finally:
        release.set()
        d.stop()
        world.db.close()
    assert not d._thread.is_alive()


def test_a_broken_queue_never_raises(w):
    w.d._inbox = None  # any failure inside sink must stay inside
    w.d.sink("cert_failed", {"name": "x"})


def test_start_registers_the_sink_and_the_listener_and_stop_removes_them(state_dir, monkeypatch):
    world = World(state_dir, monkeypatch)
    listeners = []
    rt = SimpleNamespace(**vars(world.rt), runner=SimpleNamespace(add_listener=listeners.append))
    monkeypatch.setattr(notify, "SINKS", [])
    dispatch.start(rt)
    dispatch.start(rt)  # a restart replaces, it does not stack
    try:
        assert len(notify.SINKS) == 1 and len(listeners) == 2
        thread = dispatch._current._thread
    finally:
        dispatch.stop()
    assert notify.SINKS == [] and dispatch._current is None
    thread.join(5)
    assert not thread.is_alive()
    world.db.close()


def test_title_carries_the_site_name(w):
    w.rt.settings = SimpleNamespace(edge=w.edge, site=SimpleNamespace(id="node-b", name="HomeServer"))
    w.channel()
    w.emit("cert_failed", name="default", job_id=1)
    assert w.sent[-1][1].title == "[HomeServer] Certificate failed: default"


def test_title_falls_back_to_the_site_id_and_is_plain_when_unset(w):
    w.channel("both", events=("cert_failed", "backup_failed"))
    w.rt.settings = SimpleNamespace(edge=w.edge, site=SimpleNamespace(id="node-b", name=None))
    w.emit("cert_failed", name="default", job_id=1)
    assert w.sent[-1][1].title == "[node-b] Certificate failed: default"
    w.rt.settings = SimpleNamespace(edge=w.edge, site=SimpleNamespace(id=None, name=None))
    w.emit("backup_failed", app="web", error="x", job_id=2)
    assert w.sent[-1][1].title == "Backup failed"


def test_test_notification_title_carries_the_site_name(w):
    w.rt.settings = SimpleNamespace(edge=w.edge, site=SimpleNamespace(id="hub", name="Observers"))
    w.channel("mail", events=())
    out = w.d.send_test("mail")
    assert out["ok"] and w.sent[-1][1].title == "[Observers] StackHull test notification"
