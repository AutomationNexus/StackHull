"""The event catalogue, one source-emits-it test per event, the job_failed listener, the sweep."""

from __future__ import annotations

import string
import time

import pytest
from _links_helpers import LinkCtx, healthy, link_runtime
from _swap_helpers import NAMES, Ctx, build, first_version, renewal
from _update_helpers import NEW, OLD
from test_backups import go, spy_acquire, world  # noqa: F401  (the backup fixtures)
from test_updates_check import FakeClient, deploy

from stackhull import notify
from stackhull.certs import jobs as cert_jobs
from stackhull.certs import swap
from stackhull.core import runtime_state
from stackhull.core.jobs import JobEvent, JobRunner
from stackhull.docker.controller import ComposeResult
from stackhull.lifecycle.health import ProbeResult
from stackhull.links import reconcile
from stackhull.links.reconcile import sync
from stackhull.notify import channels, dispatch, events, sweep
from stackhull.notify.transport import SendResult
from stackhull.updates import check

TABLE = ("update_available", "update_digest", "update_applied", "update_failed", "update_rolled_back", "cert_renewed",
         "cert_failed", "cert_verify_failed", "backup_failed", "backup_stale", "health_failed", "docker_unreachable",
         "link_error", "app_login_off", "app_login_ready", "vpn_ipv6_drop", "forward_needed", "forward_broken", "job_failed",
         "self_update", "self_update_available", "vpn_self_heal", "vpn_self_heal_gave_up", "vpn_outside", "vpn_boot_down",
         "switch_parked", "role_migration_failed", "credential_rejected")  # fmt: skip


@pytest.fixture
def sunk(monkeypatch):
    got = []
    monkeypatch.setattr(notify, "SINKS", [lambda event, data: got.append((event, data))])
    return got


def names(got):
    return [e for e, _ in got]


# -- the catalogue ------------------------------------------------------------------------------


def test_the_catalogue_is_the_arch_17_table():
    assert tuple(events.EVENTS) == TABLE
    for spec in events.EVENTS.values():
        assert spec.severity in ("info", "warning", "error") and spec.fields and spec.key
        assert set(spec.key) <= set(spec.fields)


def test_payload_keeps_allowlisted_fields_only():
    data = {"app": "sonarr", "container": "main", "old": "sha256:" + "ab" * 32, "new": "sha256:" + "cd" * 32,
            "job_id": 7, "message": "pull denied for registry.example.com/x", "digests": {"main": "x"},
            "secret": "TEST-secret-not-real", "token": "TEST-token-not-real", "served": "abc"}  # fmt: skip
    out = events.payload("update_applied", data)
    assert set(out) == {"app", "container", "old", "new", "job_id"}  # the extra keys are not allowlisted
    move = events.payload("update_applied", {**data, "old_tag": "v1.2.3", "new_tag": "v1.2.4",
                                             "release_notes": "https://example.com/notes/{tag}"})
    assert (move["old_tag"], move["new_tag"]) == ("v1.2.3", "v1.2.4")
    assert move["release_notes"] == "https://example.com/notes/{tag}"
    assert out["old"] == "sha256:" + "ab" * 6 and out["job_id"] == "7"
    assert events.payload("update_failed", {"app": "a", "error": "pull", "message": "boom"}) == {
        "app": "a", "error": "pull"}  # the message field is not allowlisted


def test_free_text_in_an_error_class_is_replaced():
    out = events.payload("update_failed", {"app": "a", "error": "denied: token=TEST-abc for host.example.com"})
    assert out["error"] == "error"
    assert events.payload("update_failed", {"app": "a", "error": "health", "reason": "probe_failed"}) == {
        "app": "a", "error": "health", "reason": "probe_failed"}  # fmt: skip


def test_build_redacts_and_cannot_be_given_a_url(state_dir):
    from stackhull.core import redaction

    redaction.register_secret_value("TEST-registered-secret-value")
    msg = events.build("cert_failed", {"name": "TEST-registered-secret-value", "job_id": 3}, "https://cs.example.com/")
    assert "TEST-registered-secret-value" not in msg.title + msg.body
    assert msg.severity == "error" and msg.url == "https://cs.example.com/"


# -- how a message reads: a title, a lead sentence, then only the fields worth printing -----------


def test_a_release_notes_link_must_be_a_plain_https_url_within_the_cap():
    ok = "https://example.com/releases/" + "a" * 150  # longer than the 120-char field cap: kept whole
    assert events.payload("update_applied", {"release_notes": ok})["release_notes"] == ok
    at_cap = "https://example.com/" + "a" * (events.URL_CAP - len("https://example.com/"))
    assert len(at_cap) == events.URL_CAP
    assert events.payload("update_applied", {"release_notes": at_cap})["release_notes"] == at_cap
    for bad in ("http://example.com/r/v1", "javascript:alert(1)", "https://example.com/a b",
                "https://example.com/caf\u00e9", at_cap + "a", "  "):
        assert "release_notes" not in events.payload("update_applied", {"release_notes": bad}), bad


def test_update_applied_names_the_version_move_and_the_link():
    link = "https://github.com/example/sonarr/releases/tag/v4.0.15"
    msg = events.build("update_applied", {"app": "sonarr", "container": "main", "old": "sha256:" + "a" * 64,
                                          "new": "sha256:" + "b" * 64, "old_tag": "v4.0.14", "new_tag": "v4.0.15",
                                          "release_notes": link, "job_id": 31068}, "https://panel.example.com/")  # fmt: skip
    assert msg.title == "Update applied: sonarr v4.0.14 -> v4.0.15"
    assert msg.body == "sonarr (main) was updated from v4.0.14 to v4.0.15.\n\n" + "\n".join([
        "old: sha256:" + "a" * 12, "new: sha256:" + "b" * 12, f"release_notes: {link}", "job_id: 31068"])
    assert msg.url == "https://panel.example.com/" and msg.severity == "info"


def test_a_digest_only_update_applied_does_not_claim_a_version_move():
    msg = events.build("update_applied", {"app": "sonarr", "container": "main", "old": "sha256:" + "a" * 64,
                                          "new": "sha256:" + "b" * 64, "job_id": 7})
    assert msg.title == "Update applied: sonarr"
    assert msg.body == "sonarr (main) was updated to a new image build.\n\n" + "\n".join([
        "old: sha256:" + "a" * 12, "new: sha256:" + "b" * 12, "job_id: 7"])


def test_an_update_available_message_names_the_version_or_the_new_build():
    link = "https://github.com/example/sonarr/releases/tag/v4.0.15"
    versioned = events.build("update_available", {"app": "sonarr", "container": "main", "image": "ghcr.io/example/sonarr",
                                                   "tag": "4.0.15", "version": "4.0.15", "bump": "patch",
                                                   "release_notes": link})
    assert versioned.title == "Update available: sonarr"
    assert versioned.body == ("sonarr (main) has a new version available: 4.0.15 (patch update).\n\n"
                              "image: ghcr.io/example/sonarr\ntag: 4.0.15\nrelease_notes: " + link)
    digest = events.build("update_available", {"app": "sonarr", "container": "main", "image": "ghcr.io/example/sonarr",
                                               "tag": "latest", "digest": "sha256:" + "c" * 64})
    assert digest.body.startswith("sonarr (main) has a new image build available.\n\nimage: ghcr.io/example/sonarr")
    assert "digest: sha256:" + "c" * 12 in digest.body


def test_a_field_the_lead_names_is_not_repeated_below_it():
    msg = events.build("cert_renewed", {"name": "edge.example.com", "version": 7, "job_id": 3})
    assert msg.body == "The certificate for edge.example.com was renewed (certificate version 7).\n\njob_id: 3"
    failed = events.build("update_failed", {"app": "sonarr", "error": "health", "job_id": 4})
    assert failed.body == "Updating sonarr failed (health).\n\njob_id: 4"


def test_internal_counters_stay_out_of_the_body():
    unreachable = events.build("docker_unreachable", {"state": "unreachable", "episode": 4})
    assert unreachable.body.startswith("StackHull cannot reach the Docker daemon")
    assert "episode" not in unreachable.body and "state" not in unreachable.body
    broken = events.build("forward_broken", {"app": "sonarr", "port": 8999, "proto": "tcp", "break_id": 88})
    assert broken.body == "The port forward for sonarr (8999/tcp) stopped working."


def test_every_event_leads_with_a_sentence_built_only_from_its_allowlisted_fields():
    for name, spec in events.EVENTS.items():
        assert spec.leads and spec.leads[-1][0] == (), name  # a fallback sentence with no fields needed
        for need, text in spec.leads:
            names = {f for _, f, _, _ in string.Formatter().parse(text) if f}
            assert names == set(need), (name, text)  # the sentence needs exactly what it names
            assert names <= set(spec.fields), (name, text)
        msg = events.build(name, {})
        assert msg.body and msg.body[0].isupper() and msg.body.endswith("."), name
        assert "{" not in msg.body and "}" not in msg.body, name


def test_emit_drops_unknown_events_and_never_raises(sunk, monkeypatch):
    events.emit("made_up_event", a=1)
    assert sunk == []

    def bad(event, data):
        raise RuntimeError("sink down")

    monkeypatch.setattr(notify, "SINKS", [bad])
    events.emit("cert_failed", name="x")  # must not raise


def test_dedup_key_falls_back_to_the_job_id():
    assert events.dedup_key("cert_verify_failed", {"name": "d", "endpoint": "e", "job_id": "4"}) == "d|job:4|e"
    assert events.dedup_key("cert_verify_failed", {"name": "d", "endpoint": "e", "version": "2"}) == "d|2|e"


# -- one test per event: the source emits it ---------------------------------------------------


def test_update_available_is_emitted_once_per_new_digest(life, tmp_path, sunk):
    (tmp_path / "apps").mkdir()
    rt = life.build()
    rt.runner = JobRunner(rt)
    try:
        deploy(rt, "a", {"main": ("example.test/a", "1", OLD)})
        check.check_app(rt, "a", client=FakeClient({"example.test/a:1": NEW}))
        check.check_app(rt, "a", client=FakeClient({"example.test/a:1": NEW}))
    finally:
        rt.runner.stop(timeout=5)
    assert sunk == [("update_available", {"app": "a", "container": "main", "image": "example.test/a",
                                           "tag": "1", "digest": NEW})]  # fmt: skip
    assert set(events.payload("update_available", sunk[0][1])) == {"app", "container", "image", "tag", "digest"}


def test_update_applied_is_emitted_by_the_apply(upd):
    assert upd.run().status == "succeeded"
    assert names(upd.events) == ["update_applied"]


def test_update_failed_is_emitted_by_the_apply(upd):
    upd.rt.docker.fail_next("pull_image", ComposeResult(False, 1, ("denied: token",), 0.0))
    assert upd.run(manual=False, actor="scheduler").status == "failed"
    assert names(upd.events) == ["update_failed"]
    assert "message" not in events.payload("update_failed", upd.events[0][1])


def test_update_rolled_back_is_emitted_by_the_apply(upd):
    upd.script_gate("probe failed", True)
    assert upd.run().status == "failed"
    assert names(upd.events) == ["update_rolled_back"]


@pytest.fixture
def swap_rt(life, tmp_path, monkeypatch):
    rt = build(life, tmp_path, monkeypatch)
    yield rt
    for stub in rt.all_stubs:
        stub.close()


def test_cert_renewed_is_emitted_by_the_swap(swap_rt, sunk):
    first_version(swap_rt)
    ctx = Ctx(swap_rt)
    swap.run(ctx, "default", *renewal(swap_rt), NAMES)
    assert names(sunk) == ["cert_renewed"] and "cert_renewed" in ctx.emitted


def test_cert_verify_failed_is_emitted_by_the_swap(swap_rt, sunk, monkeypatch):
    from stackhull.certs import store as store_mod

    first_version(swap_rt)
    monkeypatch.setattr(store_mod, "apply_edge", lambda ctx, **kw: None)  # the edge keeps the old leaf
    with pytest.raises(swap.SwapError):
        swap.run(Ctx(swap_rt), "default", *renewal(swap_rt), NAMES)
    assert "cert_verify_failed" in names(sunk)


def test_cert_failed_is_emitted_by_a_failed_issue(life, tmp_path, sunk, monkeypatch):
    from _cert_helpers import cert_runtime

    class Job:
        job_id, emitted = 5, set()

    rt = cert_runtime(life, tmp_path, monkeypatch)
    ctx = Job()
    ctx.runtime = rt
    cert_jobs._record_failure(ctx, "default", RuntimeError("boom"))
    assert sunk == [("cert_failed", {"job_id": 5, "name": "default"})] and ctx.emitted == {"cert_failed"}


def test_backup_failed_is_emitted_by_the_backup_job(world, sunk, monkeypatch):  # noqa: F811
    spy_acquire(monkeypatch, busy=("app:alpha",))
    rec = go(world.rt)
    assert rec.status == "failed" and "backup_failed" in names(sunk)
    assert events.payload("backup_failed", sunk[0][1])["error"] == "lock_busy"


def test_link_error_is_emitted_after_three_failures(state_dir, tmp_path, sunk, monkeypatch):
    rt = link_runtime(state_dir, tmp_path, "linkprov", "linkapi", "linkfile")
    healthy(monkeypatch, reconcile, bad=("linkprov",))
    ctx = LinkCtx(rt)
    try:
        for _ in range(4):
            sync(ctx, {"app": "linkapi"})
    finally:
        rt.db.close()
    assert names(sunk) == ["link_error"] and "link_error" in ctx.emitted
    assert set(sunk[0][1]) >= {"consumer", "provider", "capability", "job_id"}


# -- job_failed: one failure, one message -------------------------------------------------------


class FakeRunner:
    def __init__(self):
        self.listeners, self.records = [], {}

    def get(self, job_id):
        from types import SimpleNamespace

        return SimpleNamespace(kind="update.apply", app_id="sonarr") if job_id in self.records else self._missing()

    @staticmethod
    def _missing():
        raise KeyError("unknown job")


def status_event(job_id, status, emitted=()):
    return JobEvent(job_id, "status", {"status": status, "emitted": list(emitted), "error": None})


def test_job_failed_listener_emits_for_a_failed_job(sunk):
    runner = FakeRunner()
    runner.records[3] = True
    events.job_listener(runner)(status_event(3, "failed"))
    assert sunk == [("job_failed", {"job_id": 3, "kind": "update.apply", "app": "sonarr"})]


@pytest.mark.parametrize("specific", ["update_failed", "update_rolled_back", "cert_failed", "backup_failed"])
def test_job_failed_is_suppressed_when_a_specific_event_fired(sunk, specific):
    events.job_listener(FakeRunner())(status_event(4, "failed", [specific]))
    assert sunk == []


@pytest.mark.parametrize("status", ["cancelled", "interrupted", "succeeded", "running", "queued"])
def test_no_job_failed_for_other_statuses(sunk, status):
    events.job_listener(FakeRunner())(status_event(5, status))
    assert sunk == []


def test_job_failed_still_sent_when_the_record_is_gone_or_the_event_is_not_a_status(sunk):
    listen = events.job_listener(FakeRunner())
    listen(JobEvent(6, "log", {"line": "x"}))
    assert sunk == []
    listen(status_event(6, "failed", ["link_error", "cert_renewed"]))  # not a "specific" event of the four
    assert sunk == [("job_failed", {"job_id": 6})]


def test_job_failed_through_a_real_runner(rt, kinds, sunk):
    runner = JobRunner(rt)
    runner.add_listener(events.job_listener(runner))

    def boom(ctx, params):
        raise RuntimeError("boom")

    def specific(ctx, params):
        ctx.emitted.add("backup_failed")
        raise RuntimeError("boom")

    kinds.register_kind("t.boom", boom, locks=lambda p, r: [])
    kinds.register_kind("t.specific", specific, locks=lambda p, r: [])
    try:
        a = runner.run_inline("t.boom", {}, actor="operator")
        runner.run_inline("t.specific", {}, actor="operator")
    finally:
        runner.stop(timeout=5)
    assert sunk == [("job_failed", {"job_id": a.id, "kind": "t.boom"})]


# -- the health sweep ---------------------------------------------------------------------------


@pytest.fixture
def sweep_rt(state_dir, tmp_path, monkeypatch):
    rt = link_runtime(state_dir, tmp_path, "linkprov", "linkapi", "linkfile")
    monkeypatch.setattr(sweep, "_host_uptime", lambda: None)  # never the test host's own uptime
    restart()
    yield rt
    restart()
    rt.db.close()


def restart():
    """Forget the in-memory sweep state as a new process would."""
    sweep._fails.clear()
    sweep._struck.clear()
    sweep._alerted.clear()
    sweep._waiting.clear()
    sweep._sends.clear()
    sweep._loaded = False
    sweep._saved = ({}, [])


def strike(n=1, ago=0):
    """One saved failure count, recorded ``ago`` seconds before now."""
    return {"n": n, "at": int(time.time()) - ago}


def counts(rt):
    """The saved failure counts, without their times."""
    return {a: e["n"] for a, e in (runtime_state.get(rt.db, sweep.STRIKES_KEY) or {}).items()}


def probes(monkeypatch, state):
    monkeypatch.setattr(sweep.health, "probe_once",
                        lambda m, rt, *a: ProbeResult(state.get(m.id, True), "down", f"hull-{m.id}"))


def test_health_failed_after_two_failures_once_per_episode(sweep_rt, sunk, monkeypatch):
    state = {"linkprov": False}
    probes(monkeypatch, state)
    assert sweep.sweep(sweep_rt) == []  # first failure: nothing yet
    assert sweep.sweep(sweep_rt) == ["linkprov"]
    assert sweep.sweep(sweep_rt) == [] and sweep.sweep(sweep_rt) == []  # same episode
    assert names(sunk) == ["health_failed"] and sunk[0][1] == {"app": "linkprov", "container": "hull-linkprov"}
    state["linkprov"] = True
    sweep.sweep(sweep_rt)  # passes: the episode ends
    state["linkprov"] = False
    sweep.sweep(sweep_rt)
    assert sweep.sweep(sweep_rt) == ["linkprov"] and names(sunk) == ["health_failed", "health_failed"]


class Channel:
    """The real dispatcher with one ntfy channel for ``health_failed``, a fake clock and a stub sender."""

    def __init__(self, rt, monkeypatch):
        self.rt, self.monkeypatch, self.t = rt, monkeypatch, 1000.0
        self.up, self.tries, self.arrived = False, 0, 0
        monkeypatch.setattr(dispatch, "SENDERS", {"ntfy": self})
        channels.save(rt.db, rt.secrets, "n1", "ntfy", {"server": "https://ntfy.example.com"},
                      ["health_failed"], secret_values={"topic": "hull-alerts"})  # fmt: skip
        probes(monkeypatch, {"linkprov": False})
        self.start()

    def start(self):
        """A manager start: nothing in memory survives it."""
        restart()
        self.d = dispatch.Dispatcher(self.rt, clock=lambda: self.t, threaded=False)
        self.monkeypatch.setattr(dispatch, "_current", self.d)
        self.monkeypatch.setattr(notify, "SINKS", [self.d.sink])

    def send(self, channel, secrets, message):
        self.tries += 1
        self.arrived += self.up
        return SendResult(True) if self.up else SendResult(False, "http", 500)

    def hours(self, n):
        """``n`` hourly sweeps, with the dispatcher working every 10 seconds in between."""
        for _ in range(n):
            sweep.sweep(self.rt)
            for _ in range(360):
                self.d.step()
                self.t += 10


def test_an_alert_that_failed_for_good_is_sent_again_and_arrives_once(sweep_rt, monkeypatch):
    ch = Channel(sweep_rt, monkeypatch)
    ch.hours(3)  # the second sweep sends; the message is tried for the next two hours and a half
    assert ch.tries == len(dispatch.RETRY_DELAYS) and "linkprov" not in sweep._alerted
    ch.hours(1)  # the last try fails
    assert runtime_state.get(sweep_rt.db, sweep.ALERTED_KEY) in (None, [])
    ch.up = True
    ch.hours(5)
    assert ch.arrived == 1 and runtime_state.get(sweep_rt.db, sweep.ALERTED_KEY) == ["linkprov"]


def test_a_restart_during_the_waits_does_not_lose_the_alert(sweep_rt, monkeypatch):
    ch = Channel(sweep_rt, monkeypatch)
    ch.hours(2)
    assert ch.tries > 1 and ch.arrived == 0
    ch.start()  # the waiting message is gone with the old process
    ch.up = True
    ch.hours(3)
    assert ch.arrived == 1
    ch.start()
    ch.hours(3)
    assert ch.arrived == 1  # delivered: not repeated after the next restart


def test_a_dead_channel_gets_a_limited_number_of_alerts_per_episode(sweep_rt, monkeypatch):
    ch = Channel(sweep_rt, monkeypatch)
    ch.hours(48)
    assert ch.tries == sweep.MAX_SENDS * (1 + len(dispatch.RETRY_DELAYS)) == 18
    failed = sweep_rt.db.connection().execute("SELECT COUNT(*) FROM activity WHERE action = 'notify.failed'").fetchone()
    assert failed[0] == sweep.MAX_SENDS
    probes(monkeypatch, {"linkprov": True})
    ch.hours(1)
    probes(monkeypatch, {"linkprov": False})
    ch.up = True
    ch.hours(3)
    assert ch.arrived == 1  # a new episode starts over


def test_an_alert_no_channel_wants_counts_as_alerted(sweep_rt, monkeypatch):
    ch = Channel(sweep_rt, monkeypatch)
    channels.save(sweep_rt.db, sweep_rt.secrets, "n1", "ntfy", {"server": "https://ntfy.example.com"},
                  ["cert_failed"], secret_values={"topic": "hull-alerts"})  # fmt: skip
    ch.hours(3)
    assert ch.tries == 0 and runtime_state.get(sweep_rt.db, sweep.ALERTED_KEY) == ["linkprov"]


def test_an_alert_the_rate_limit_drops_is_sent_by_the_next_sweep(sweep_rt, monkeypatch):
    ch = Channel(sweep_rt, monkeypatch)
    ch.up = True
    allow = ch.d._allow
    monkeypatch.setattr(ch.d, "_allow", lambda channel_id: False)
    ch.hours(2)
    assert ch.tries == 0 and "linkprov" not in sweep._alerted
    monkeypatch.setattr(ch.d, "_allow", allow)
    ch.hours(1)
    assert ch.arrived == 1


def test_a_pass_between_failures_resets_the_count(sweep_rt, sunk, monkeypatch):
    state = {"linkprov": False}
    probes(monkeypatch, state)
    sweep.sweep(sweep_rt)
    state["linkprov"] = True
    sweep.sweep(sweep_rt)
    state["linkprov"] = False
    assert sweep.sweep(sweep_rt) == [] and sunk == []


def test_an_operator_stopped_app_is_not_reported_and_ends_the_episode(sweep_rt, sunk, monkeypatch):
    state = {"linkprov": False}
    probes(monkeypatch, state)
    stopped = {"value": False}
    real = sweep_rt.docker.inspect_container

    def inspect(name):
        if name == "hull-linkprov" and stopped["value"]:
            return {"State": {"Status": "exited", "Running": False}}
        return real(name)

    monkeypatch.setattr(sweep_rt.docker, "inspect_container", inspect)
    sweep.sweep(sweep_rt)  # one real failure
    stopped["value"] = True
    for _ in range(3):
        assert sweep.sweep(sweep_rt) == []
    assert sunk == [] and "linkprov" not in sweep._fails
    stopped["value"] = False  # started again and still failing: a new episode needs 2 failures
    assert sweep.sweep(sweep_rt) == []
    assert sweep.sweep(sweep_rt) == ["linkprov"]


def test_a_busy_app_or_a_broken_probe_is_skipped_not_counted(sweep_rt, sunk, monkeypatch):
    def boom(m, rt, *a):
        raise RuntimeError("docker down")

    monkeypatch.setattr(sweep.health, "probe_once", boom)
    for _ in range(3):
        assert sweep.sweep(sweep_rt) == []
    assert sunk == [] and sweep._fails == {}


def test_failure_count_survives_a_restart(sweep_rt, sunk, monkeypatch):
    probes(monkeypatch, {"linkprov": False})
    assert sweep.sweep(sweep_rt) == []  # one failure counted, nothing sent yet
    restart()
    assert sweep.sweep(sweep_rt) == ["linkprov"]  # the second failure alerts although the process is new
    assert names(sunk) == ["health_failed"]


def test_alert_is_not_repeated_after_a_restart(sweep_rt, sunk, monkeypatch):
    state = {"linkprov": False}
    probes(monkeypatch, state)
    sweep.sweep(sweep_rt)
    assert sweep.sweep(sweep_rt) == ["linkprov"]
    restart()
    assert sweep.sweep(sweep_rt) == []  # still failing, same episode: no second alert
    assert names(sunk) == ["health_failed"]
    restart()
    state["linkprov"] = True
    sweep.sweep(sweep_rt)  # recovery ends the episode and clears the saved state
    assert runtime_state.get(sweep_rt.db, sweep.ALERTED_KEY) == []
    restart()
    state["linkprov"] = False
    assert sweep.sweep(sweep_rt) == []
    assert sweep.sweep(sweep_rt) == ["linkprov"]  # a new episode alerts again
    assert names(sunk) == ["health_failed", "health_failed"]


def test_saved_sweep_state_of_a_removed_app_is_pruned(sweep_rt, sunk, monkeypatch):
    probes(monkeypatch, {"linkprov": True})
    runtime_state.put(sweep_rt.db, sweep.STRIKES_KEY, {"gone": strike(), "linkprov": strike()})
    runtime_state.put(sweep_rt.db, sweep.ALERTED_KEY, ["gone"])
    sweep.sweep(sweep_rt)
    assert runtime_state.get(sweep_rt.db, sweep.STRIKES_KEY) == {}
    assert runtime_state.get(sweep_rt.db, sweep.ALERTED_KEY) == []


def test_unreadable_saved_state_starts_empty(sweep_rt, sunk, monkeypatch):
    probes(monkeypatch, {"linkprov": False})
    with sweep_rt.db.transaction() as conn:
        conn.execute("INSERT INTO runtime_state(key, value_json, updated_at) VALUES (?, '{oops', 'x')",
                     (sweep.STRIKES_KEY,))
    assert sweep.sweep(sweep_rt) == []
    assert counts(sweep_rt) == {"linkprov": 1}


def test_a_failed_read_keeps_the_saved_rows_and_is_retried(sweep_rt, sunk, monkeypatch):
    probes(monkeypatch, {"linkprov": False})
    saved = {"linkprov": strike()}
    runtime_state.put(sweep_rt.db, sweep.STRIKES_KEY, saved)
    real = runtime_state.get

    def broken(*a):
        raise RuntimeError("db busy")

    monkeypatch.setattr(runtime_state, "get", broken)
    sweep.sweep(sweep_rt)
    assert sweep._loaded is False
    assert real(sweep_rt.db, sweep.STRIKES_KEY) == saved  # not overwritten
    monkeypatch.setattr(runtime_state, "get", real)
    assert sweep.sweep(sweep_rt) == ["linkprov"]  # the saved strike is used once the read works


def test_a_skipped_probe_keeps_its_saved_strike(sweep_rt, sunk, monkeypatch):
    saved = {"linkprov": strike()}
    runtime_state.put(sweep_rt.db, sweep.STRIKES_KEY, saved)

    def boom(m, rt, *a):
        raise RuntimeError("docker down")

    monkeypatch.setattr(sweep.health, "probe_once", boom)
    sweep.sweep(sweep_rt)
    assert runtime_state.get(sweep_rt.db, sweep.STRIKES_KEY) == saved


@pytest.mark.parametrize("ago", [
    sweep.STRIKE_MAX_AGE_S + 60,  # the host was off for longer than two sweeps
    -(sweep.STRIKE_MAX_AGE_S + 60),  # stamped in the future: the clock stepped back
    None,  # a bare count carries no age
])
def test_an_old_saved_strike_does_not_combine_with_a_new_failure(sweep_rt, sunk, monkeypatch, ago):
    probes(monkeypatch, {"linkprov": False})
    saved = 1 if ago is None else strike(ago=ago)  # built when the test runs, not when it is collected
    runtime_state.put(sweep_rt.db, sweep.STRIKES_KEY, {"linkprov": saved})
    assert sweep.sweep(sweep_rt) == []  # a first failure of a new episode, not the second of the old one
    assert sunk == [] and counts(sweep_rt) == {"linkprov": 1}
    assert sweep.sweep(sweep_rt) == ["linkprov"]  # the next consecutive failure still alerts


def test_a_recent_saved_strike_still_counts_after_a_restart(sweep_rt, sunk, monkeypatch):
    probes(monkeypatch, {"linkprov": False})
    runtime_state.put(sweep_rt.db, sweep.STRIKES_KEY, {"linkprov": strike(ago=sweep.EVERY_S + sweep.JITTER_S)})
    assert sweep.sweep(sweep_rt) == ["linkprov"]
    assert names(sunk) == ["health_failed"]


def test_a_failure_keeps_the_time_of_its_counted_strike(sweep_rt, monkeypatch):
    probes(monkeypatch, {"linkprov": False})
    sweep.sweep(sweep_rt)
    sweep.sweep(sweep_rt)
    first = runtime_state.get(sweep_rt.db, sweep.STRIKES_KEY)["linkprov"]
    monkeypatch.setattr(sweep, "_now", lambda: first["at"] + 10 * sweep.EVERY_S)
    sweep.sweep(sweep_rt)  # capped and already alerted: nothing new to record
    assert runtime_state.get(sweep_rt.db, sweep.STRIKES_KEY)["linkprov"] == first


def starting(rt, monkeypatch, uptime):
    """``linkprov`` fails and its main container reports Docker health ``starting``; the host has run ``uptime``."""
    probes(monkeypatch, {"linkprov": False})
    monkeypatch.setattr(sweep, "_host_uptime", lambda: uptime)
    runtime_state.put(rt.db, sweep.STRIKES_KEY, {"linkprov": strike(ago=600)})
    real = rt.docker.inspect_container

    def inspect(name):
        if name == "hull-linkprov":
            return {"State": {"Status": "running", "Health": {"Status": "starting"}}}
        return real(name)

    monkeypatch.setattr(rt.docker, "inspect_container", inspect)


def test_a_starting_container_right_after_a_host_boot_is_not_counted(sweep_rt, sunk, monkeypatch):
    starting(sweep_rt, monkeypatch, uptime=sweep.BOOT_GRACE_S - 60)
    for _ in range(2):  # however often the manager restarts or sweeps, while the host has only just booted
        restart()
        assert sweep.sweep(sweep_rt) == []
    assert sunk == [] and counts(sweep_rt) == {"linkprov": 1}  # the saved count is kept, not reset


@pytest.mark.parametrize("uptime", [sweep.BOOT_GRACE_S + 60, None])  # up for a while, or uptime unknown
def test_a_starting_container_counts_unless_the_host_just_booted(sweep_rt, sunk, monkeypatch, uptime):
    starting(sweep_rt, monkeypatch, uptime=uptime)
    restart()  # a manager restart alone is no reason to skip it
    assert sweep.sweep(sweep_rt) == ["linkprov"]
    assert names(sunk) == ["health_failed"]


@pytest.mark.parametrize(("text", "expected"), [
    ("1234.56 9876.54\n", 1234.56), ("", None), ("not-a-number 1\n", None), (None, None),
])
def test_host_uptime_is_read_safely(tmp_path, monkeypatch, text, expected):
    path = tmp_path / "uptime"
    if text is not None:
        path.write_text(text, encoding="ascii")
    monkeypatch.setattr(sweep, "UPTIME_FILE", str(path))  # None: the file does not exist (not Linux)
    assert sweep._host_uptime() == expected


def test_the_alert_is_saved_right_after_it_is_sent(sweep_rt, monkeypatch):
    probes(monkeypatch, {"linkprov": False})
    sweep.sweep(sweep_rt)
    seen = []
    monkeypatch.setattr(sweep, "emit", lambda *a, **k: seen.append(runtime_state.get(sweep_rt.db, sweep.ALERTED_KEY)))
    monkeypatch.setattr(sweep, "_save", lambda rt: seen.append("saved"))
    sweep.sweep(sweep_rt)
    assert seen[:2] == [[], "saved"]  # sent first, saved before the sweep moves on


def test_unchanged_sweep_state_is_not_written_again(sweep_rt, monkeypatch):
    probes(monkeypatch, {"linkprov": False})
    sweep.sweep(sweep_rt)
    puts = []
    real = runtime_state.put
    monkeypatch.setattr(runtime_state, "put", lambda *a: (puts.append(a[1]), real(*a))[1])
    sweep.sweep(sweep_rt)  # second failure changes the alerted set
    assert puts
    puts.clear()
    sweep.sweep(sweep_rt)
    assert puts == []


def test_the_sweep_is_scheduled_hourly_and_only_reports(sweep_rt, monkeypatch):
    from stackhull.core.scheduler import Interval

    reg = {}
    sched = type("S", (), {"register": lambda self, name, trig, fn: reg.update({name: (trig, fn)})})()
    sweep.register_schedule(sched)
    trigger, _ = reg[sweep.KIND]
    assert isinstance(trigger, Interval) and trigger.seconds == 3600 and trigger.catch_up
    assert (trigger.seconds, trigger.jitter) == (sweep.EVERY_S, sweep.JITTER_S)  # the age limit follows the schedule
