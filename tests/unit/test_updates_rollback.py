"""Crash recovery of an interrupted update and the image refs cleanup must keep."""

from __future__ import annotations

import tarfile

from _lifecycle_helpers import StubCtx
from _update_helpers import NEW, OLD

from stackhull.docker.images import HELPER_IMAGES
from stackhull.lifecycle import records
from stackhull.updates import apply

OTHER = "sha256:" + "66" * 32
PENDING = "sha256:" + "77" * 32
FAILED = "sha256:" + "88" * 32


def ref(digest):
    return {"main": {"repo": "example.com/web", "tag": "1", "digest": digest}}


def test_recover_interrupted_fails_the_pending_row(upd):
    dep = records.insert_deployment(upd.rt.db, "web", image_refs=ref(PENDING), render_hash="h")
    snap = upd.rt.paths.root / "snapshots" / "web" / "9"
    snap.mkdir(parents=True)
    (snap / "snapshot.json").write_text('{"outcome": "pending"}', encoding="utf-8")
    records.set_snapshot(upd.rt.db, dep, str(snap))
    apply.recover_interrupted(upd.rt)
    assert [d["status"] for d in upd.deployments()] == ["active", "failed"]
    ev = [d for e, d in upd.events if e == "update_failed"]
    assert len(ev) == 1 and ev[0]["error"] == "interrupted" and ev[0]["app"] == "web"
    row = upd.rt.db.connection().execute("SELECT * FROM activity WHERE action = 'update.interrupted'").fetchone()
    assert row["target"] == "web" and row["actor"] == "system"
    assert '"interrupted"' in (snap / "snapshot.json").read_text(encoding="utf-8")
    apply.recover_interrupted(upd.rt)  # nothing left to recover
    assert len([e for e, _ in upd.events if e == "update_failed"]) == 1


def test_protected_image_refs(upd):
    assert upd.run().status == "succeeded"  # OLD is superseded, NEW active
    records.insert_deployment(upd.rt.db, "web", image_refs=ref(PENDING), render_hash="p")
    failed = records.insert_deployment(upd.rt.db, "web", image_refs=ref(FAILED), render_hash="f")
    records.fail(upd.rt.db, failed)
    got = apply.protected_image_refs(upd.rt)
    for digest in (OLD, NEW, PENDING):
        assert f"example.com/web@{digest}" in got
    assert f"example.com/web@{FAILED}" not in got
    assert {h.ref for h in HELPER_IMAGES.values()} <= got


def test_only_the_newest_superseded_is_protected(upd):
    upd.run()
    upd.reg.answers["example.com/web:1"] = OTHER
    assert upd.run().status == "succeeded"  # OLD is now two generations back
    got = apply.protected_image_refs(upd.rt)
    assert f"example.com/web@{OLD}" not in got
    assert {f"example.com/web@{NEW}", f"example.com/web@{OTHER}"} <= got


# -- rollback to previous ----------------------------------------------------------

import pytest  # noqa: E402
from _update_helpers import tree_hash  # noqa: E402

from stackhull.docker.controller import ComposeResult  # noqa: E402


def roll(upd, dry_run=False):
    return apply.rollback_to_previous(upd.rt, "web", dry_run=dry_run)


def run_rollback(upd):
    return upd.rt.runner.run_inline(apply.ROLLBACK, {"app": "web", "actor": "operator"}, app_id="web", actor="operator")


def applied_update(upd):
    """An update whose new version rewrites a config file and adds a marker."""
    orig = upd.rt.docker.compose_up

    def up(*a, **k):
        if not k.get("pull_never"):
            (upd.cfg / "settings.json").write_text('{"v": 2}', encoding="utf-8")
            (upd.cfg / "marker").write_text("x", encoding="utf-8")
        return orig(*a, **k)

    upd.rt.docker.compose_up = up
    assert upd.run().status == "succeeded"
    upd.rt.docker.compose_up = orig


@pytest.mark.parametrize("upd", [{"snapshot": '{ exclude: ["transcode/**"], sqlite: [] }'}], indirect=True)
def test_a_rollback_never_restores_the_excluded_transcode_dir(upd):
    """Scratch data outside the snapshot is neither captured nor put back."""
    scratch = upd.cfg / "transcode" / "session.ts"
    scratch.parent.mkdir()
    scratch.write_bytes(b"old" * 16)
    assert upd.run().status == "succeeded"
    (snap,) = upd.snaps()
    with tarfile.open(snap / "config.tar.gz") as tf:
        assert not [m.name for m in tf.getmembers() if m.name.startswith("transcode/")]
    scratch.write_bytes(b"new" * 16)  # the new version kept writing to the same scratch dir
    assert run_rollback(upd).status == "succeeded"
    assert scratch.read_bytes() == b"new" * 16


def test_rollback_restores_the_previous_stack_config_and_digests(upd):
    before = (tree_hash(upd.stack), tree_hash(upd.cfg))
    applied_update(upd)
    assert tree_hash(upd.cfg) != before[1]
    rec = run_rollback(upd)
    assert rec.status == "succeeded", rec.error
    assert (tree_hash(upd.stack), tree_hash(upd.cfg)) == before
    assert upd.rt.docker.inspect_container("hull-web")["Config"]["Image"].endswith(OLD)
    assert [d["status"] for d in upd.deployments()] == ["active", "rolled_back"]
    (snap,) = upd.snaps()
    assert upd.read_snap(snap)["outcome"] == "restored"
    row = upd.rt.db.connection().execute("SELECT * FROM updates WHERE container = 'main'").fetchone()
    assert (row["current_digest"], row["available_digest"]) == (OLD, NEW)
    assert [c.args["pull_never"] for c in upd.rt.docker.calls if c.method == "compose_up"][-1] is True
    assert "pull_image" not in upd.methods()[upd.methods().index("compose_up") + 1:]
    assert [j["app_id"] for j in upd.jobs("links.sync")] == ["web", "web"]
    with pytest.raises(apply.NothingToRollBack):  # the snapshot is spent: a second --rollback is a 409
        roll(upd)


def test_the_dry_run_has_no_side_effects(upd):
    applied_update(upd)
    state = (tree_hash(upd.stack), tree_hash(upd.cfg), upd.deployments(), upd.read_snap(upd.snaps()[0]))
    calls = len(upd.rt.docker.calls)
    p = roll(upd, dry_run=True)
    assert p["source_rev"] == 1 and p["restored"] == {"main": OLD} and p["current"] == {"main": NEW}
    assert p["snapshot_job"] == upd.read_snap(upd.snaps()[0])["job_id"] and p["warnings"]
    assert len(upd.rt.docker.calls) == calls and upd.jobs(apply.ROLLBACK) == []
    assert (tree_hash(upd.stack), tree_hash(upd.cfg), upd.deployments(), upd.read_snap(upd.snaps()[0])) == state


def test_no_snapshot_means_nothing_to_roll_back_to(upd):
    with pytest.raises(apply.NothingToRollBack):
        roll(upd)
    with pytest.raises(apply.NothingToRollBack):
        roll(upd, dry_run=True)
    assert upd.jobs(apply.ROLLBACK) == []


def test_a_rolled_back_attempt_is_never_the_source(upd):
    applied_update(upd)
    upd.reg.answers["example.com/web:1"] = OTHER
    upd.script_gate("boom", True)
    assert upd.run().status == "failed"  # rolled back: a `rolled_back` snapshot now sits above the applied one
    outcomes = [upd.read_snap(s)["outcome"] for s in upd.snaps()]
    assert sorted(outcomes) == ["applied", "rolled_back"]
    p = roll(upd, dry_run=True)
    assert p["restored"] == {"main": OLD} and p["snapshot_job"] == upd.read_snap(upd.snaps()[0])["job_id"]
    assert run_rollback(upd).status == "succeeded"
    with pytest.raises(apply.NothingToRollBack):
        roll(upd)


def test_a_failed_rollback_keeps_the_snapshot_a_source(upd):
    applied_update(upd)
    upd.rt.docker.fail_next("compose_up", ComposeResult(False, 1, ("boom",), 0.0))
    rec = run_rollback(upd)
    assert rec.status == "failed" and "hull update web --rollback" in rec.error
    assert upd.read_snap(upd.snaps()[0])["outcome"] == "rollback_failed" and interrupted_items(upd)
    assert [e for e, _ in upd.events if e == "update_failed"]
    assert UNFINISHED in upd.run().error  # an update would take the old data for the present data
    assert run_rollback(upd).status == "succeeded"  # fixed: run it again


def test_a_rollback_holds_only_the_app_lock(upd):
    import stackhull.core.jobs as jobs

    assert jobs._KINDS[apply.ROLLBACK].locks({}, None) == []  # taken inside the job, as app:<id> only
    assert jobs._KINDS[apply.KIND].locks({}, None) == []


def held(upd):
    return upd.rt.db.connection().execute("SELECT * FROM updates WHERE container = 'main'").fetchone()


def test_a_rolled_back_digest_is_held_from_scheduled_updates(upd):
    applied_update(upd)
    assert run_rollback(upd).status == "succeeded"
    assert held(upd)["held_digest"] == NEW
    assert apply._candidates(upd.rt) == []  # the window does not queue it
    upd.rt.docker.calls.clear()
    assert upd.run(manual=False, actor="scheduler").status == "succeeded"
    assert "pull_image" not in upd.methods() and [d["status"] for d in upd.deployments()] == ["active", "rolled_back"]
    upd.reg.answers["example.com/web:1"] = OTHER  # a newer digest is not held
    assert upd.run(manual=False, actor="scheduler").status == "succeeded"
    assert (held(upd)["current_digest"], held(upd)["held_digest"]) == (OTHER, None)


def test_a_manual_update_applies_the_held_digest_and_clears_the_hold(upd):
    applied_update(upd)
    assert run_rollback(upd).status == "succeeded"
    assert upd.run(manual=True).status == "succeeded"
    assert (held(upd)["current_digest"], held(upd)["held_digest"]) == (NEW, None)


# -- an update the manager died in the middle of ------------------------------------------------------------------

from stackhull.lifecycle import attention  # noqa: E402


class Died(BaseException):
    """The manager process going away mid-update: nothing in the job or the runner catches it."""


def interrupted_update(upd, *, forget_path=False):
    """Die right after ``compose up`` moved the app onto NEW (config already rewritten), then restart.

    ``forget_path`` clears the pending row's ``snapshot_path``, as a death before it was recorded leaves it.
    The restart marks the job ``interrupted`` (the sweep's verdict once the dead process let go of its lock) and
    runs the startup hook.
    """
    orig = upd.rt.docker.compose_up

    def up(*a, **k):
        res = orig(*a, **k)
        if not k.get("pull_never"):
            (upd.cfg / "settings.json").write_text('{"v": 2}', encoding="utf-8")
            raise Died
        return res

    upd.rt.docker.compose_up = up
    with pytest.raises(Died):
        upd.run()
    upd.rt.docker.compose_up = orig
    if forget_path:
        with upd.rt.db.transaction() as conn:
            conn.execute("UPDATE deployments SET snapshot_path = NULL WHERE status = 'pending'")
    restart(upd)


def restart(upd, kind=apply.KIND):
    """The manager starts again after dying in a job of ``kind``: the job is ``interrupted``, the hook runs."""
    (job,) = [j for j in upd.jobs(kind) if j["status"] == "running"]
    upd.rt.runner._running.pop(job["id"], None)  # the dead process's in-memory state is gone with it
    assert upd.rt.runner._set_status(job["id"], "interrupted")
    apply.recover_interrupted(upd.rt)


def interrupted_items(upd):
    saved = dict(attention._SOURCES)
    try:
        attention._SOURCES.clear()
        attention._SOURCES["update.interrupted"] = saved["update.interrupted"]
        return attention.collect(upd.rt)["items"]
    finally:
        attention._SOURCES.clear()
        attention._SOURCES.update(saved)


def test_interrupted_update_can_be_rolled_back(upd):
    before = (tree_hash(upd.stack), tree_hash(upd.cfg))
    interrupted_update(upd)
    assert tree_hash(upd.stack) != before[0]  # the new render is on disk ...
    assert upd.rt.docker.inspect_container("hull-web")["Config"]["Image"].endswith(NEW)  # ... and running
    assert [d["status"] for d in upd.deployments()] == ["active", "failed"]  # ... but the old row is active
    (snap,) = upd.snaps()
    assert upd.read_snap(snap)["outcome"] == "interrupted"
    p = roll(upd, dry_run=True)
    assert p["source_rev"] == 1 and p["restored"] == {"main": OLD}
    assert any("interrupted" in w for w in p["warnings"])
    rec = run_rollback(upd)
    assert rec.status == "succeeded", rec.error
    assert (tree_hash(upd.stack), tree_hash(upd.cfg)) == before
    assert upd.rt.docker.inspect_container("hull-web")["Config"]["Image"].endswith(OLD)
    assert [d["status"] for d in upd.deployments()] == ["active", "failed"]  # nothing to swap: rev 1 stayed active
    assert upd.read_snap(snap)["outcome"] == "restored"
    row = upd.rt.db.connection().execute("SELECT * FROM activity WHERE action = 'update.restored'").fetchone()
    assert row["target"] == "web" and f'"source": {upd.read_snap(snap)["job_id"]}' in row["detail_json"]
    assert (held(upd)["current_digest"], held(upd)["held_digest"]) == (OLD, None)  # never applied, so not held
    with pytest.raises(apply.NothingToRollBack):
        roll(upd)


def test_interrupted_snapshot_found_without_a_stored_path(upd):
    interrupted_update(upd, forget_path=True)
    (snap,) = upd.snaps()
    assert upd.read_snap(snap)["outcome"] == "interrupted"
    assert [d["status"] for d in upd.deployments()] == ["active", "failed"]
    assert roll(upd, dry_run=True)["snapshot_job"] == int(snap.name)


def test_a_pending_snapshot_of_another_job_is_left_alone(upd):
    dep = records.insert_deployment(upd.rt.db, "web", image_refs=ref(PENDING), render_hash="h")
    snap = upd.rt.paths.root / "snapshots" / "web" / "9"
    snap.mkdir(parents=True)
    (snap / "snapshot.json").write_text('{"job_id": 9, "outcome": "pending"}', encoding="utf-8")
    assert dep is not None  # no snapshot_path and no interrupted job to name a dir
    apply.recover_interrupted(upd.rt)
    assert upd.read_snap(snap)["outcome"] == "pending"


def fake_snap(upd, job, outcome, source_rev=1):
    d = upd.rt.paths.root / "snapshots" / "web" / str(job)
    d.mkdir(parents=True, exist_ok=True)
    (d / "snapshot.json").write_text(f'{{"job_id": {job}, "outcome": "{outcome}", "source_rev": {source_rev}}}',
                                     encoding="utf-8")
    return d


@pytest.mark.parametrize(("outcome", "source"), [("applied", True), ("rollback_failed", True), ("interrupted", True),
                                                 ("rolling_back", True), ("pending", False), ("rolled_back", False),
                                                 ("restored", False)])
def test_which_outcomes_a_rollback_may_use(upd, outcome, source):
    d = fake_snap(upd, 5, outcome)
    assert apply.source_snapshot(upd.rt, "web") == (d if source else None)


def test_prune_keeps_an_interrupted_snapshot_that_is_the_newest_restore_point(upd):
    fake_snap(upd, 1, "applied")
    kept = fake_snap(upd, 2, "interrupted")
    for job in (3, 4, 5):
        fake_snap(upd, job, "rolled_back")
    apply.prune_snapshots(upd.rt, "web", 6)
    assert [d.name for d in upd.snaps()] == ["2", "3", "4", "5"]
    assert apply.source_snapshot(upd.rt, "web") == kept


def test_the_interrupted_update_shows_in_attention_until_rolled_back(upd):
    assert interrupted_items(upd) == []
    interrupted_update(upd)
    (item,) = interrupted_items(upd)
    assert (item["id"], item["severity"], item["app_id"]) == ("update.interrupted:web", "warning", "web")
    assert "hull update web --rollback" in item["detail"] and item["action"]["to"] == "/apps/web"
    assert run_rollback(upd).status == "succeeded"
    assert interrupted_items(upd) == []


REFUSED = "The last update of web was interrupted. Roll it back first."
UNFINISHED = "The last rollback of web did not finish. Roll it back first."


def refused(upd, call):
    """``call`` changes nothing: not the files, not a container, not the snapshots; return what it returned."""
    def state():
        did = [c for c in upd.rt.docker.calls if c.method != "inspect_container"]  # a look changes nothing
        return tree_hash(upd.stack), tree_hash(upd.cfg), upd.snaps(), upd.deployments(), len(did)

    before = state()
    out = call()
    assert state() == before and interrupted_items(upd)
    return out


def queued_redeploys(upd):
    return [json.loads(j["params_json"]) for j in upd.jobs("app.redeploy") if j["status"] == "queued"]


def test_an_update_after_an_interrupted_one_is_refused_until_the_rollback(upd):
    before = tree_hash(upd.cfg)
    interrupted_update(upd)
    rec = refused(upd, upd.run)
    assert rec.status == "failed" and REFUSED in rec.error
    assert run_rollback(upd).status == "succeeded" and tree_hash(upd.cfg) == before
    assert upd.run().status == "succeeded" and interrupted_items(upd) == []


def test_a_scheduled_update_skips_an_app_whose_update_was_interrupted(upd):
    interrupted_update(upd)
    job = refused(upd, lambda: upd.rt.runner.run_inline(
        apply.KIND, {"app": "web", "manual": False, "actor": "scheduler"}, app_id="web", actor="scheduler"))
    assert job.status == "succeeded"


@pytest.mark.parametrize("manual", [True, False])
def test_an_update_waits_while_a_cut_off_restore_left_the_config_aside(upd, manual):
    live = Path(upd.rt.settings.paths.config_root) / upd.rt.registry.get("web").name
    old = live.with_name(f".hull-pre-restore-{live.name}-20260101T000000Z")
    live.rename(old)
    before, actor = (upd.snaps(), upd.deployments()), "operator" if manual else "scheduler"
    job = upd.rt.runner.run_inline(apply.KIND, {"app": "web", "manual": manual, "actor": actor}, app_id="web", actor=actor)
    assert job.status == ("failed" if manual else "succeeded") and (upd.snaps(), upd.deployments()) == before
    assert not live.exists() and (str(old) in job.error if manual else job.error is None)
    old.rename(live)
    assert upd.run().status == "succeeded"


@pytest.mark.parametrize("params", [{}, {"attach_cert": True}, {"create_only": True}])
def test_a_redeploy_after_an_interrupted_update_is_refused_and_runs_after_the_rollback(upd, params):
    """The old program never starts on data the new version changed, and the way back stays open."""
    before = tree_hash(upd.cfg)
    interrupted_update(upd)
    (snap,) = upd.snaps()
    for _ in range(2):  # it is refused every time, and still leads to one redeploy only
        rec = refused(upd, lambda: upd.rt.runner.run_inline("app.redeploy", {"app": "web", **params}, app_id="web",
                                                            actor="system"))
        assert rec.status == "failed" and REFUSED in rec.error
    assert apply.source_snapshot(upd.rt, "web") == snap
    if "create_only" in params:
        records.set_desired_state(upd.rt.db, "web", "stopped")
    assert queued_redeploys(upd) == []
    assert run_rollback(upd).status == "succeeded" and tree_hash(upd.cfg) == before
    assert queued_redeploys(upd) == [{"app": "web", **params}]


def test_a_rollback_queues_no_redeploy_when_none_was_refused(upd):
    interrupted_update(upd)
    assert run_rollback(upd).status == "succeeded" and queued_redeploys(upd) == []


def test_the_item_says_not_to_redeploy(upd):
    interrupted_update(upd)
    assert "Do not redeploy it" in interrupted_items(upd)[0]["detail"]


def test_a_changed_network_setting_does_not_close_the_way_back(upd):
    """Rollback and redeploy are both refused then; the setting put back opens the rollback again."""
    interrupted_update(upd)
    path = upd.snaps()[0] / "stack" / "compose.yml"
    good = path.read_text(encoding="utf-8")
    edit_compose(upd, lambda s: s.update(ports=[*s.get("ports", []), "0.0.0.0:9999:9999/tcp"]))
    assert refused(upd, lambda: run_rollback(upd)).status == "failed"
    assert REFUSED in refused(upd, lambda: redeploy(upd)).error
    path.write_text(good, encoding="utf-8")
    assert run_rollback(upd).status == "succeeded"


def test_what_would_redeploy_in_another_job_is_refused_before_it_changes_anything(upd, monkeypatch):
    from stackhull.lifecycle import edge, shared_vpn
    from stackhull.lifecycle import redeploy as lifecycle
    from stackhull.net import extra_jobs

    interrupted_update(upd)
    ctx = StubCtx(upd.rt)
    monkeypatch.setattr(lifecycle, "pending_join", lambda rt, app: True)
    monkeypatch.setattr(lifecycle.vpn, "shared_problems", lambda *a: [])
    monkeypatch.setattr(shared_vpn, "_held", lambda: {shared_vpn.LOCK})
    monkeypatch.setattr(edge, "_settle_earlier", lambda ctx, rec: (rec, object()))  # an unsettled change redeploys
    monkeypatch.setattr(extra_jobs, "_refuse_unknown", lambda rt, name: None)
    monkeypatch.setattr(extra_jobs, "attached_apps", lambda db, name: ["web"])
    with upd.rt.db.transaction() as conn:
        conn.execute("UPDATE apps SET publish_legacy = 1 WHERE id = 'web'")
    calls = [lambda: lifecycle.join_pending(ctx, "web"), lambda: extra_jobs.delete_extra(ctx, "lan", True),
             lambda: edge.close_ports(ctx, "web"), lambda: edge.set_app_edge(ctx, "web")]
    row = records.get_app(upd.rt.db, "web")
    for call in calls:
        with pytest.raises(lifecycle.LifecycleError, match="Roll it back first"):
            refused(upd, call)
        assert records.get_app(upd.rt.db, "web") == row


def test_a_redeploy_after_the_interruption_clears_the_item(upd):
    interrupted_update(upd)
    assert interrupted_items(upd)
    dep = records.insert_deployment(upd.rt.db, "web", image_refs=ref(OTHER), render_hash="r")
    records.activate(upd.rt.db, dep)  # a plain redeploy: the app now runs the new render, not the interrupted one
    assert interrupted_items(upd) == []
    assert apply.interrupted_restore_point(upd.rt, "web") is None


def test_the_item_is_hidden_once_the_stack_on_disk_is_the_recorded_render_again(upd):
    interrupted_update(upd)
    assert interrupted_items(upd)
    snap = upd.rt.paths.root / "snapshots" / "web"
    (dir_,) = list(snap.iterdir())
    old = (dir_ / "stack" / "compose.yml").read_text(encoding="utf-8")
    (upd.rt.paths.stacks / "web" / "compose.yml").write_text(old, encoding="utf-8")  # a plain redeploy
    assert interrupted_items(upd) == []


def test_a_new_update_in_flight_hides_the_item_until_it_finishes(upd):
    from stackhull.core.db import now_iso

    interrupted_update(upd)
    assert interrupted_items(upd)
    with upd.rt.db.transaction() as conn:
        conn.execute("INSERT INTO jobs(kind, app_id, params_json, status, created_at, actor, log_path)"
                     " VALUES (?, 'web', '{}', 'queued', ?, 'operator', '')", (apply.KIND, now_iso()))
    assert interrupted_items(upd) == []
    with upd.rt.db.transaction() as conn:
        conn.execute("UPDATE jobs SET status = 'interrupted' WHERE status = 'queued'")  # the new update died too
    assert interrupted_items(upd)


@pytest.mark.parametrize(("newer", "shown"), [("pending", True), ("rolled_back", True), ("applied", False),
                                              ("restored", False), ("rollback_failed", True)])
def test_what_a_newer_snapshot_does_to_the_interrupted_item(upd, newer, shown):
    fake_snap(upd, 5, "interrupted")
    fake_snap(upd, 6, newer)
    if newer == "restored":  # a snapshot is only ever restored by a rollback job that succeeded
        settled(upd, apply.ROLLBACK, 7)
    assert bool(interrupted_items(upd)) is shown


def settled(upd, kind, job, status="succeeded"):
    """The ``job.<kind>.end`` row a finished job of ``web`` leaves in Activity."""
    from stackhull.core import activity

    activity.record(upd.rt.db, actor="operator", action=f"job.{kind}.end", target="web",
                    detail={"job_id": job, "status": status})


def redeploy(upd):
    return upd.rt.runner.run_inline("app.redeploy", {"app": "web"}, app_id="web", actor="operator")


def by_job(upd, job_id):
    (d,) = [s for s in upd.snaps() if upd.read_snap(s)["job_id"] == job_id]
    return d


def updates_then_interrupted(upd):
    """Update A applies (rev 1 to 2), then update B dies after ``compose up``; return A's and B's snapshot dirs."""
    applied_update(upd)
    (a,) = upd.snaps()
    upd.reg.answers["example.com/web:1"] = OTHER
    interrupted_update(upd)
    (b,) = [s for s in upd.snaps() if s != a]
    assert (upd.read_snap(a)["outcome"], upd.read_snap(b)["outcome"]) == ("applied", "interrupted")
    assert upd.read_snap(b)["source_rev"] == 2 and apply.source_snapshot(upd.rt, "web") == b
    return a, b


def test_an_interrupted_snapshot_superseded_by_a_newer_deployment_is_never_the_source(upd):
    a, b = updates_then_interrupted(upd)
    dep = records.insert_deployment(upd.rt.db, "web", image_refs=ref(PENDING), render_hash="r")
    records.activate(upd.rt.db, dep)  # a redeploy onto a newer render: rev 4 is active
    assert apply.source_snapshot(upd.rt, "web") == a  # update A's snapshot, as if B had never run
    p = roll(upd, dry_run=True)
    assert (p["source_rev"], p["restored"]) == (1, {"main": OLD})
    assert not any("interrupted" in w for w in p["warnings"])
    assert interrupted_items(upd) == [] and apply.interrupted_restore_point(upd.rt, "web") is None
    for job in (100, 101, 102):
        fake_snap(upd, job, "rolled_back")
    apply.prune_snapshots(upd.rt, "web", 103)
    assert a in upd.snaps() and b not in upd.snaps()


def test_a_redeploy_that_reuses_the_active_deployment_settles_the_interruption(upd):
    """A redeploy an earlier version still ran: it ended the restore point then, and it stays ended."""
    a, b = updates_then_interrupted(upd)
    assert interrupted_items(upd)
    settled(upd, "app.redeploy", 10_000)
    assert [d["status"] for d in upd.deployments()][:2] == ["superseded", "active"]  # no new row: rev 2 reused
    assert apply.source_snapshot(upd.rt, "web") == a and interrupted_items(upd) == []
    assert roll(upd, dry_run=True)["snapshot_job"] == upd.read_snap(a)["job_id"]


def test_a_failed_redeploy_does_not_settle_it(upd):
    _a, b = updates_then_interrupted(upd)
    settled(upd, "app.redeploy", 10_000, status="failed")
    assert apply.source_snapshot(upd.rt, "web") == b and interrupted_items(upd)


def test_a_backup_restore_does_not_settle_it(upd):
    from stackhull.backups import restore

    _a, b = updates_then_interrupted(upd)
    settled(upd, restore.KIND, 10_000)  # it puts back the config only: the new stack and images stay
    assert apply.source_snapshot(upd.rt, "web") == b and interrupted_items(upd)


def die_putting_the_config_back(monkeypatch):
    """The manager dies the next time a snapshot's config is being put back (once)."""
    real = apply._Update._put_config

    def put(self, keep=False):
        monkeypatch.setattr(apply._Update, "_put_config", real)
        raise Died

    monkeypatch.setattr(apply._Update, "_put_config", put)


def half_restored(upd, monkeypatch):
    """The health gate fails, the update's own rollback puts the old stack back and dies restoring the config."""
    orig = upd.rt.docker.compose_up

    def up(*a, **k):
        if not k.get("pull_never"):
            (upd.cfg / "settings.json").write_text('{"v": 2}', encoding="utf-8")
        return orig(*a, **k)

    upd.rt.docker.compose_up = up
    upd.script_gate("boom", True)
    die_putting_the_config_back(monkeypatch)
    with pytest.raises(Died):
        upd.run()
    upd.rt.docker.compose_up = orig
    restart(upd)
    (snap,) = upd.snaps()
    return snap


def test_a_death_during_the_updates_own_rollback_keeps_the_item(upd, monkeypatch):
    before = (tree_hash(upd.stack), tree_hash(upd.cfg))
    snap = half_restored(upd, monkeypatch)
    data = upd.read_snap(snap)
    assert data["outcome"] == "rolling_back" and data["rolling_back_job"] == data["job_id"]
    assert tree_hash(upd.stack) == before[0]  # the stack is back on its recorded render ...
    assert (upd.cfg / "settings.json").read_text(encoding="utf-8") == '{"v": 2}'  # ... the config is not
    assert [d["status"] for d in upd.deployments()] == ["active", "failed"]
    (item,) = interrupted_items(upd)
    assert "was being rolled back when the manager stopped" in item["detail"]
    assert apply.source_snapshot(upd.rt, "web") == snap
    assert any("interrupted" in w for w in roll(upd, dry_run=True)["warnings"])
    rec = run_rollback(upd)
    assert rec.status == "succeeded", rec.error
    assert (tree_hash(upd.stack), tree_hash(upd.cfg)) == before
    assert upd.read_snap(snap)["outcome"] == "restored" and interrupted_items(upd) == []
    with pytest.raises(apply.NothingToRollBack):
        roll(upd)


def test_a_redeploy_after_a_half_restore_is_refused_too(upd, monkeypatch):
    """The old stack is back on disk but the config is not: a redeploy would run the old version on the new data."""
    half_restored(upd, monkeypatch)
    upd.script_gate(True)
    assert REFUSED in refused(upd, lambda: redeploy(upd)).error
    assert run_rollback(upd).status == "succeeded" and interrupted_items(upd) == []


def test_a_death_during_a_manual_rollback_keeps_the_item(upd, monkeypatch):
    before = (tree_hash(upd.stack), tree_hash(upd.cfg))
    interrupted_update(upd)
    (snap,) = upd.snaps()
    die_putting_the_config_back(monkeypatch)
    with pytest.raises(Died):
        run_rollback(upd)
    restart(upd, apply.ROLLBACK)
    data = upd.read_snap(snap)
    (job,) = upd.jobs(apply.ROLLBACK)
    assert (data["outcome"], data["rolling_back_job"]) == ("rolling_back", job["id"])
    assert tree_hash(upd.stack) == before[0]  # back on its render, which alone would have hidden an `interrupted`
    assert interrupted_items(upd) and apply.source_snapshot(upd.rt, "web") == snap
    assert run_rollback(upd).status == "succeeded"
    assert (tree_hash(upd.stack), tree_hash(upd.cfg)) == before and interrupted_items(upd) == []


def test_a_snapshot_that_could_not_be_marked_is_still_shown_and_restorable(upd, monkeypatch):
    real = apply._set_outcome

    def refuse(snap, outcome, **extra):
        raise OSError("read-only file system")

    monkeypatch.setattr(apply, "_set_outcome", refuse)
    interrupted_update(upd)
    monkeypatch.setattr(apply, "_set_outcome", real)
    (snap,) = upd.snaps()
    assert upd.read_snap(snap)["outcome"] == "pending"
    row = upd.rt.db.connection().execute("SELECT * FROM activity WHERE action = 'update.interrupted'").fetchone()
    assert '"snapshot_not_marked": "OSError"' in row["detail_json"]
    assert [d["status"] for d in upd.deployments()] == ["active", "failed"]
    assert interrupted_items(upd) and apply.source_snapshot(upd.rt, "web") == snap
    assert run_rollback(upd).status == "succeeded"
    assert upd.read_snap(snap)["outcome"] == "restored" and interrupted_items(upd) == []


def jobs_interrupted_ids(upd):
    """The generic interrupted-jobs item alone, beside the update's own item."""
    saved = dict(attention._SOURCES)
    try:
        attention._SOURCES.clear()
        attention._SOURCES["jobs.interrupted"] = saved["jobs.interrupted"]
        return [i["id"] for i in attention.collect(upd.rt)["items"]]
    finally:
        attention._SOURCES.clear()
        attention._SOURCES.update(saved)


def test_an_interrupted_update_with_an_open_restore_point_is_one_warning(upd):
    interrupted_update(upd)
    assert [i["id"] for i in interrupted_items(upd)] == ["update.interrupted:web"]
    assert jobs_interrupted_ids(upd) == []  # the rollback advice covers it; no second "retry it" line


def test_a_death_rolling_back_an_applied_update_blocks_the_next_update(upd, monkeypatch):
    before = tree_hash(upd.cfg)
    applied_update(upd)
    die_putting_the_config_back(monkeypatch)
    with pytest.raises(Died):
        run_rollback(upd)
    restart(upd, apply.ROLLBACK)
    (item,) = interrupted_items(upd)
    assert item["title"] == "Rollback of web did not finish" and "hull update web --rollback" in item["detail"]
    assert jobs_interrupted_ids(upd) == []
    assert UNFINISHED in refused(upd, lambda: redeploy(upd)).error
    assert UNFINISHED in refused(upd, upd.run).error
    refused(upd, lambda: upd.run(manual=False, actor="scheduler"))
    assert any("earlier rollback did not finish" in w for w in roll(upd, dry_run=True)["warnings"])
    assert run_rollback(upd).status == "succeeded" and tree_hash(upd.cfg) == before
    assert interrupted_items(upd) == [] and len(queued_redeploys(upd)) == 1
    assert [d["status"] for d in upd.deployments()] == ["active", "rolled_back"]


# -- Docker stops answering after the new containers were started -------------------------------------------------

from stackhull.docker.controller import DockerUnavailable  # noqa: E402


def docker_goes_away(upd, monkeypatch, *, back_after_up=False):
    """``compose up`` of the new version rewrites the config; from then on every other Docker call fails.

    ``back_after_up`` fails only the next ``inspect_container`` (the first look at the new containers).
    Returns a function that brings Docker back.
    """
    docker, orig = upd.rt.docker, upd.rt.docker.compose_up
    names = ("compose_stop", "compose_up", "inspect_container", "list_containers", "inspect_image", "logs")
    real = {n: getattr(docker, n) for n in names}

    def gone(*_a, **_k):
        raise DockerUnavailable("cannot connect to Docker")

    def up(*a, **k):
        res = orig(*a, **k)
        if not k.get("pull_never"):
            (upd.cfg / "settings.json").write_text('{"v": 2}', encoding="utf-8")
            if back_after_up:
                docker.fail_next("inspect_container", DockerUnavailable("cannot connect to Docker"))
            else:
                for n in names:
                    monkeypatch.setattr(docker, n, gone)
        return res

    monkeypatch.setattr(docker, "compose_up", up)

    def back():
        for n, fn in real.items():
            monkeypatch.setattr(docker, n, fn)

    return back


def test_a_docker_error_at_the_first_look_rolls_the_update_back(upd, monkeypatch):
    before = (tree_hash(upd.stack), tree_hash(upd.cfg))
    docker_goes_away(upd, monkeypatch, back_after_up=True)
    rec = upd.run()
    assert rec.status == "failed" and "was rolled back" in rec.error
    assert (tree_hash(upd.stack), tree_hash(upd.cfg)) == before
    assert upd.rt.docker.inspect_container("hull-web")["Config"]["Image"].endswith(OLD)
    assert upd.read_snap(upd.snaps()[0])["outcome"] == "rolled_back"
    assert [e for e, _ in upd.events if e.startswith("update_")] == ["update_rolled_back"]
    assert [d["status"] for d in upd.deployments()] == ["active", "rolled_back"]


def test_docker_gone_during_the_rollback_too_leaves_a_restore_point(upd, monkeypatch):
    before = (tree_hash(upd.stack), tree_hash(upd.cfg))
    back = docker_goes_away(upd, monkeypatch)
    rec = upd.run()
    assert rec.status == "failed" and "hull update web --rollback" in rec.error
    (snap,) = upd.snaps()
    assert upd.read_snap(snap)["outcome"] == "rollback_failed"
    assert [d["error"] for e, d in upd.events if e == "update_failed"] == ["rollback"]
    assert (upd.cfg / "settings.json").read_text(encoding="utf-8") == '{"v": 2}'  # nothing swapped under a live app
    back()
    (item,) = interrupted_items(upd)
    assert item["title"] == "Rollback of web did not finish" and "hull update web --rollback" in item["detail"]
    for kind, params in (("app.redeploy", {"attach_cert": True}), (apply.KIND, {"manual": True})):
        rec = refused(upd, lambda kind=kind, params=params: upd.rt.runner.run_inline(
            kind, {"app": "web", "actor": "operator", **params}, app_id="web", actor="operator"))
        assert rec.status == "failed" and UNFINISHED in rec.error
    with upd.rt.db.transaction() as conn:
        conn.execute("UPDATE updates SET quarantined_until = NULL")
    refused(upd, lambda: upd.run(manual=False, actor="scheduler"))
    assert roll(upd, dry_run=True)["snapshot_job"] == int(snap.name)
    assert run_rollback(upd).status == "succeeded"
    assert (tree_hash(upd.stack), tree_hash(upd.cfg)) == before
    assert upd.rt.docker.inspect_container("hull-web")["Config"]["Image"].endswith(OLD)
    assert interrupted_items(upd) == [] and queued_redeploys(upd) == [{"app": "web", "attach_cert": True}]


def failed_rollback_record(upd, **extra):
    """An automatic rollback that failed, as job 5's snapshot; without ``extra`` as release 2.4.2 wrote it."""
    snap = fake_snap(upd, 5, "rollback_failed")
    apply._set_outcome(snap, "rollback_failed", rolling_back_job=5, **extra)
    return snap


@pytest.mark.parametrize("since", ["redeploy", "rollback", "deployment", "later update rolled back"])
def test_a_failed_rollback_the_app_has_moved_on_from_blocks_nothing(upd, since):
    """An app that was brought back in order since, by an older release too, is not held back by the old record."""
    snap = failed_rollback_record(upd)
    assert interrupted_items(upd) and UNFINISHED in redeploy(upd).error
    if since == "deployment":
        dep = records.insert_deployment(upd.rt.db, "web", image_refs=ref(OTHER), render_hash="r")
        records.activate(upd.rt.db, dep)
    elif since == "later update rolled back":  # the old version was healthy on the data after it
        fake_snap(upd, 6, "rolled_back")
    else:
        settled(upd, {"redeploy": "app.redeploy", "rollback": apply.ROLLBACK}[since], 6)
    assert interrupted_items(upd) == [] and apply.interrupted_refusal(upd.rt, "web") is None
    assert apply.source_snapshot(upd.rt, "web") == snap  # still offered, as before


@pytest.mark.parametrize("since", [("app.start", "succeeded"), ("app.redeploy", "failed")])
def test_a_failed_rollback_stays_open_until_something_put_the_app_in_order(upd, since):
    failed_rollback_record(upd)
    settled(upd, since[0], 6, since[1])  # a start can run the new version's containers: it proves nothing
    assert interrupted_items(upd) and apply.interrupted_refusal(upd.rt, "web").startswith(UNFINISHED)


def old_record(upd, **extra):
    """``failed_rollback_record`` with the images of the version it went back to, as release 2.4.2 wrote it."""
    return failed_rollback_record(upd, image_refs=records.active_deployment(upd.rt.db, "web").image_refs, **extra)


def test_an_old_failed_rollback_does_not_block_an_app_that_runs_the_old_version(upd):
    """2.4.2 did not write whether the data was back; it started the old version only after that.

    The app was only started again since, or even stopped: a redeploy starts nothing older than what is there.
    """
    snap = old_record(upd)
    for status in ("running", "exited"):
        upd.rt.docker.containers["hull-web"].status = status
        assert interrupted_items(upd) == [] and apply.interrupted_refusal(upd.rt, "web") is None
    assert apply.source_snapshot(upd.rt, "web") == snap  # still offered, as before
    assert redeploy(upd).status == "succeeded"


@pytest.mark.parametrize("why", ["new version", "no container", "docker gone", "data not back", "by hand"])
def test_an_old_failed_rollback_stays_open_when_nothing_proves_the_old_version(upd, monkeypatch, why):
    old_record(upd, **{"data not back": {"data_back": False}, "by hand": {"source_rev": 0, "active_rev": 1}}.get(why, {}))
    docker = upd.rt.docker
    if why == "new version":
        docker.containers["hull-web"].image = docker.containers["hull-web"].image.replace(OLD, NEW)
    elif why == "no container":
        del docker.containers["hull-web"]
    elif why == "docker gone":
        def gone(*_a, **_k):
            raise DockerUnavailable("cannot connect to Docker")
        monkeypatch.setattr(docker, "inspect_container", gone)
    assert interrupted_items(upd) and apply.interrupted_refusal(upd.rt, "web").startswith(UNFINISHED)


def test_a_rollback_that_put_the_data_back_does_not_block_a_redeploy(upd):
    """Only the start of the old version failed: version and data fit, and another rollback would lose newer data."""
    before = tree_hash(upd.cfg)
    orig = upd.rt.docker.compose_up

    def up(*a, **k):
        if k.get("pull_never"):
            return ComposeResult(False, 1, ("boom",), 0.0)
        orig(*a, **k)
        (upd.cfg / "settings.json").write_text('{"v": 2}', encoding="utf-8")
        return ComposeResult(False, 1, ("boom",), 0.0)

    upd.rt.docker.compose_up = up
    assert "the rollback of web failed" in upd.run().error
    upd.rt.docker.compose_up = orig
    assert upd.read_snap(upd.snaps()[0])["outcome"] == "rollback_failed" and tree_hash(upd.cfg) == before
    assert interrupted_items(upd) == [] and apply.interrupted_refusal(upd.rt, "web") is None
    assert redeploy(upd).status == "succeeded"


def test_nothing_is_put_back_while_the_app_cannot_be_stopped(upd):
    applied_update(upd)
    state = (tree_hash(upd.stack), tree_hash(upd.cfg))
    upd.rt.docker.fail_next("compose_stop", ComposeResult(False, 1, ("timeout",), 0.0))
    rec = run_rollback(upd)
    assert rec.status == "failed"
    assert (tree_hash(upd.stack), tree_hash(upd.cfg)) == state
    assert upd.read_snap(upd.snaps()[0])["outcome"] == "applied" and interrupted_items(upd) == []  # nothing to finish
    assert run_rollback(upd).status == "succeeded"


@pytest.mark.parametrize(("status", "want"), [("failed", "interrupted"), ("cancelled", "interrupted"),
                                              ("running", "pending"), ("queued", "pending")])
def test_a_pending_snapshot_of_an_ended_job_reads_as_interrupted(upd, status, want):
    interrupted_update(upd)
    (snap,) = upd.snaps()
    apply._set_outcome(snap, "pending")
    with upd.rt.db.transaction() as conn:
        conn.execute("UPDATE jobs SET status = ? WHERE id = ?", (status, int(snap.name)))
    assert apply._outcome(upd.rt.db.connection(), upd.read_snap(snap)) == want
    assert apply.source_snapshot(upd.rt, "web") == (snap if want == "interrupted" else None)


# -- a rollback by hand keeps the folder it replaces ------------------------------------------------

import errno  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
from pathlib import Path  # noqa: E402

import yaml  # noqa: E402

from stackhull.backups import archive, cut_off, restore, run  # noqa: E402
from stackhull.updates.rollback_network import BY_HAND  # noqa: E402


def kept(upd):
    return apply.kept_folders(upd.rt, "web")


def activity_detail(upd, action):
    row = upd.rt.db.connection().execute(
        "SELECT detail_json FROM activity WHERE action = ? ORDER BY id DESC", (action,)).fetchone()  # fmt: skip
    return json.loads(row["detail_json"])


def mounted(monkeypatch, live):
    real = os.path.ismount
    monkeypatch.setattr(restore.os.path, "ismount", lambda p: str(p) == str(live) or real(p))


@pytest.mark.parametrize("mount", [False, True])
def test_a_manual_rollback_keeps_the_replaced_folder(upd, monkeypatch, mount):
    before = tree_hash(upd.cfg)
    applied_update(upd)
    after = tree_hash(upd.cfg)
    if mount:
        mounted(monkeypatch, upd.cfg)
    rec = run_rollback(upd)
    assert rec.status == "succeeded", rec.error
    (folder,) = kept(upd)
    assert folder.parent == (upd.cfg if mount else upd.cfg.parent) and ".hull-before-rollback-" in folder.name
    assert tree_hash(folder) == after
    assert activity_detail(upd, "update.restored")["kept_folder"] == str(folder)
    assert upd.read_snap(upd.snaps()[0])["kept_folder"] == str(folder)
    if not mount:
        assert tree_hash(upd.cfg) == before
        return
    excludes = run.app_excludes(upd.rt, "web", upd.cfg, upd.rt.registry.get("web"))  # what a backup and a size count use
    assert archive.estimate(upd.cfg, excludes) == len((upd.cfg / "settings.json").read_bytes())
    assert restore.carried_paths(upd.cfg, [".*"]) == []


def test_a_backup_restore_inside_a_mount_leaves_the_kept_folder_alone(tmp_path):
    live = tmp_path / "Web"
    for d in (f"{run.KEPT_DIR}7", "stage", "old"):
        (live / d).mkdir(parents=True)
        (live / d / "f").write_text(d, encoding="utf-8")
    restore.swap(live, live / "stage", live / "pre", True)
    assert (live / f"{run.KEPT_DIR}7" / "f").exists() and (live / "pre" / "old" / "f").exists()
    restore._swap_back(live, live / "stage", live / "pre", True)
    assert (live / f"{run.KEPT_DIR}7" / "f").exists() and (live / "old" / "f").exists()


def test_a_rollback_that_fails_at_the_start_still_has_the_folder(upd):
    applied_update(upd)
    after = tree_hash(upd.cfg)
    upd.rt.docker.fail_next("compose_up", ComposeResult(False, 1, ["boom"], 0.1))
    rec = run_rollback(upd)
    (folder,) = kept(upd)
    assert rec.status == "failed" and str(folder) in rec.error and tree_hash(folder) == after
    assert activity_detail(upd, "update.rollback_failed")["kept_folder"] == str(folder)
    assert run_rollback(upd).status == "succeeded"  # a second try keeps its own folder and the first one
    assert len(kept(upd)) == 2 and tree_hash(folder) == after


def test_the_next_successful_update_deletes_only_the_kept_folder(upd):
    applied_update(upd)
    run_rollback(upd)
    others = [upd.cfg.parent / n for n in ("Web.hull-rollback-kept-7", "Web2.hull-before-rollback-7",
                                           "Web.hull-before-rollback-7.copy")]  # fmt: skip
    for p in others:
        p.mkdir()
    assert len(kept(upd)) == 1
    assert upd.run().status == "succeeded"
    assert kept(upd) == [] and all(p.is_dir() for p in others) and upd.cfg.is_dir()
    assert activity_detail(upd, "update.kept_folder_deleted")["path"]


def test_an_update_never_deletes_the_folder_of_a_rollback_that_did_not_end_well(upd):
    """The start of the old version fails: what the app stored is only in that folder, whatever ends well later."""
    applied_update(upd)
    after = tree_hash(upd.cfg)
    upd.rt.docker.fail_next("compose_up", ComposeResult(False, 1, ["boom"], 0.1))
    assert run_rollback(upd).status == "failed"
    (folder,) = kept(upd)
    rec = run_rollback(upd)
    assert rec.status == "succeeded"
    named = "\n".join(map(str, upd.rt.runner.read_log(rec.id)[0]))
    upd.reg.answers["example.com/web:1"] = OTHER
    rec = upd.run()
    assert rec.status == "succeeded", rec.error
    assert kept(upd) == [folder] and tree_hash(folder) == after  # only the folder of the good rollback is gone
    assert f"StackHull does not delete it: {folder}" in named


def die_in_the_swap(monkeypatch):
    """The manager dies (once) inside the folder swap: between its two renames, or after a mount's first entry."""
    real = restore.swap

    def swap(live, stage, pre, mount):
        monkeypatch.setattr(restore, "swap", real)
        if mount:
            pre.mkdir()
            first = min(n for n in os.listdir(live) if n not in (stage.name, pre.name))
            os.rename(live / first, pre / first)
        else:
            os.rename(live, pre)
        raise Died

    monkeypatch.setattr(restore, "swap", swap)


SCRATCH = {"snapshot": '{ exclude: ["cache/**"], sqlite: [] }'}


@pytest.mark.parametrize(("upd", "mount"), [(SCRATCH, False), (SCRATCH, True)], indirect=["upd"])
def test_a_death_inside_the_folder_swap_loses_nothing(upd, monkeypatch, mount):
    """The app's folder is gone or half empty then: no update may run, and no folder with newer data may go."""
    (upd.cfg / "cache").mkdir()
    applied_update(upd)
    (upd.cfg / "cache" / "scratch").write_text("present", encoding="utf-8")
    present = {p.name: p.read_bytes() for p in upd.cfg.iterdir() if p.is_file()}
    if mount:
        mounted(monkeypatch, upd.cfg)
    die_in_the_swap(monkeypatch)
    with pytest.raises(Died):
        run_rollback(upd)
    restart(upd, apply.ROLLBACK)
    (folder,) = kept(upd)
    (item,) = interrupted_items(upd)
    assert str(folder) in item["detail"]
    jobs = [upd.run(), redeploy(upd)]
    assert all(UNFINISHED in j.error for j in jobs) and kept(upd) == [folder]
    assert any(str(folder) in w for w in roll(upd, dry_run=True)["warnings"])

    rec = run_rollback(upd)
    assert rec.status == "succeeded", rec.error
    assert (upd.cfg / "cache" / "scratch").read_text(encoding="utf-8") == "present"
    assert (upd.cfg / "settings.json").read_text(encoding="utf-8") != '{"v": 2}' and not (upd.cfg / "marker").exists()
    assert not list(upd.cfg.parent.rglob(".hull-restore-*"))
    upd.reg.answers["example.com/web:1"] = OTHER
    assert upd.run().status == "succeeded"
    found = {p.name: p.read_bytes() for d in kept(upd) for p in d.iterdir() if p.is_file()}
    assert {n: found.get(n) for n in present} == present


@pytest.mark.parametrize("upd", [SCRATCH], indirect=True)
def test_a_death_in_the_swap_of_the_updates_own_rollback_keeps_the_excluded_path(upd, monkeypatch):
    (upd.cfg / "cache").mkdir()
    (upd.cfg / "cache" / "scratch").write_text("present", encoding="utf-8")
    upd.script_gate("boom", True)
    die_in_the_swap(monkeypatch)
    with pytest.raises(Died):
        upd.run()
    restart(upd)
    assert not upd.cfg.exists() and interrupted_items(upd)
    rec = run_rollback(upd)
    assert rec.status == "succeeded", rec.error
    assert (upd.cfg / "cache" / "scratch").read_text(encoding="utf-8") == "present"


def test_a_rollback_that_cannot_be_recorded_changes_nothing(upd, monkeypatch):
    applied_update(upd)
    before = (tree_hash(upd.stack), tree_hash(upd.cfg), len(upd.rt.docker.calls))

    def full(*_a, **_k):
        raise OSError("no space left on device")

    monkeypatch.setattr(apply, "_set_outcome", full)
    rec = run_rollback(upd)
    assert rec.status == "failed" and "nothing was changed" in rec.error
    assert (tree_hash(upd.stack), tree_hash(upd.cfg), len(upd.rt.docker.calls)) == before


def test_a_failed_update_leaves_the_kept_folder(upd):
    applied_update(upd)
    run_rollback(upd)
    upd.script_gate("not ready", True)
    assert upd.run().status == "failed"
    assert len(kept(upd)) == 1


def test_a_rollback_without_room_for_both_folders_changes_nothing(upd, monkeypatch):
    applied_update(upd)
    after = tree_hash(upd.cfg)
    monkeypatch.setattr(apply, "_free_bytes", lambda p: 1)
    with pytest.raises(apply.RollbackRefused, match="not enough free space"):
        roll(upd, dry_run=True)
    calls = len(upd.rt.docker.calls)
    rec = run_rollback(upd)
    assert rec.status == "failed" and "not enough free space" in rec.error
    assert tree_hash(upd.cfg) == after and len(upd.rt.docker.calls) == calls and kept(upd) == []


@pytest.mark.parametrize("upd", [{"snapshot": '{ exclude: ["transcode/**", "none/**"], sqlite: [] }'}], indirect=True)
def test_the_preview_says_what_is_replaced_and_what_is_not_put_back(upd):
    (upd.cfg / "transcode").mkdir()
    applied_update(upd)
    warnings = roll(upd, dry_run=True)["warnings"]
    since = apply._when(upd.read_snap(upd.snaps()[0])["created_at"])
    assert f"Everything Web stored since {since} is replaced, for example mail, passwords or accounts." in warnings
    assert f"{upd.cfg / 'transcode'} is not put back; the old version runs on the present data." in warnings
    assert not any("none" in w for w in warnings) and any("is kept" in w for w in warnings)


def test_the_interrupted_item_says_what_a_rollback_replaces(upd):
    interrupted_update(upd)
    (item,) = interrupted_items(upd)
    since = apply._when(upd.read_snap(upd.snaps()[0])["created_at"])
    assert f"Everything Web stored since {since} is replaced, for example mail, passwords or accounts." in item["detail"]
    assert "is kept" in item["detail"]


# -- a rollback never brings back an old network state ----------------------------------------------


def set_app(upd, options=None, **columns):
    app = records.get_app(upd.rt.db, "web")
    values = {"options_json": json.dumps({**app.options, **(options or {})}), **columns}
    with upd.rt.db.transaction() as conn:
        conn.execute(f"UPDATE apps SET {', '.join(f'{k} = ?' for k in values)} WHERE id = 'web'", (*values.values(),))


def assert_refused(upd, text):
    state, calls = (tree_hash(upd.stack), tree_hash(upd.cfg)), len(upd.rt.docker.calls)
    with pytest.raises(apply.RollbackRefused, match=text):
        roll(upd, dry_run=True)
    rec = run_rollback(upd)  # the job looks again: a setting can change after the preview
    assert rec.status == "failed" and re.search(text, rec.error), rec.error
    assert (tree_hash(upd.stack), tree_hash(upd.cfg)) == state and len(upd.rt.docker.calls) == calls
    assert upd.read_snap(upd.snaps()[0])["outcome"] == "applied"  # still the way back once the setting is


def edit_compose(upd, change):
    path = upd.snaps()[0] / "stack" / "compose.yml"
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(doc["services"]["web"])
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")


def test_a_vpn_turned_on_after_the_update_refuses_the_rollback(upd):
    applied_update(upd)
    set_app(upd, {"vpn": {"enabled": True}})
    assert_refused(upd, "outside the VPN")
    set_app(upd, {"vpn": {"enabled": False}})
    assert run_rollback(upd).status == "succeeded"


def test_a_vpn_turned_off_after_the_update_refuses_the_rollback(upd):
    applied_update(upd)
    edit_compose(upd, lambda s: [s.pop("networks"), s.pop("ports"), s.update(network_mode="container:hull-vpn-gluetun")])
    assert_refused(upd, "VPN of web is off")
    set_app(upd, {"vpn": {"enabled": True}})
    assert roll(upd, dry_run=True)["warnings"]  # the same state as the snapshot: nothing to refuse


def test_a_port_closed_after_the_update_refuses_the_rollback(upd):
    applied_update(upd)
    set_app(upd, exposure="internal")
    assert_refused(upd, r"bring back port .*:\d+/tcp")


def test_a_port_opened_after_the_update_is_only_a_warning(upd):
    applied_update(upd)
    edit_compose(upd, lambda s: s.pop("ports"))
    assert any("does not have port" in w and "redeploy web" in w for w in roll(upd, dry_run=True)["warnings"])


def test_an_app_moved_to_another_network_after_the_update_refuses_the_rollback(upd, monkeypatch):
    from stackhull.lifecycle import stack_net

    applied_update(upd)
    monkeypatch.setattr(stack_net, "app_network", lambda db, m: "hull-manage")
    assert_refused(upd, "bring back network ")


def section(title):
    """Return the text of one section of the updates page, without its line breaks."""
    text = (Path(__file__).parents[2] / "docs" / "updates-and-backups.md").read_text(encoding="utf-8")
    assert text.count(f"### {title}\n") == 1
    return " ".join(re.split(r"\n##+ ", text.split(f"### {title}\n")[1])[0].split())


def test_a_refusal_no_setting_undoes_names_the_way_out_by_hand(upd, monkeypatch):
    """The operator cannot set back what StackHull or a newer pack changed, so the text must not only say that."""
    applied_update(upd)
    edit_compose(upd, lambda web: web.update(networks={"hull-gone": {}}))
    with pytest.raises(apply.RollbackRefused) as e:
        roll(upd, dry_run=True)
    said = str(e.value)
    assert "network hull-gone" in said and "If you changed this yourself, set it back" in said
    assert "no setting brings it back" in said and said.endswith(f"{BY_HAND}.")
    title = re.search(r'"(.+)" in docs/updates-and-backups.md$', BY_HAND)[1]
    way = section(title)
    assert "snapshots/<app>/<job>" in way and "Do not delete it" in way and "hull update <app>" in way


def test_a_refused_redeploy_and_its_item_name_the_way_out_too(upd):
    interrupted_update(upd)
    (item,) = interrupted_items(upd)
    assert apply.interrupted_refusal(upd.rt, "web").endswith(f"{BY_HAND}.") and item["detail"].endswith(f"{BY_HAND}.")


def test_an_old_fixed_address_refuses_the_rollback(upd):
    applied_update(upd)
    edit_compose(upd, lambda s: next(iter(s["networks"].values())).update(ipv4_address="192.0.2.9"))
    assert_refused(upd, "bring back fixed address 192.0.2.9")


def test_an_unreadable_snapshot_refuses_the_rollback(upd):
    applied_update(upd)
    (upd.snaps()[0] / "stack" / "compose.yml").write_text("services: [", encoding="utf-8")
    assert_refused(upd, "cannot be read")


def test_a_queued_rollback_checks_its_restore_point_again_under_the_lock(upd):
    applied_update(upd)
    seen = apply.rollback_preview(upd.rt, "web")["snapshot_job"]
    before = (upd.stack / "compose.yml").read_text()
    params = {"app": "web", "actor": "operator", "snapshot_job": seen + 1}  # another job changed it while this one waited
    job = upd.rt.runner.run_inline(apply.ROLLBACK, params, app_id="web", actor="operator")
    assert job.status == "failed" and "restore point changed" in job.error
    assert (upd.stack / "compose.yml").read_text() == before
    assert apply.rollback_preview(upd.rt, "web")["snapshot_job"] == seen


# -- every state a snapshot can be in --------------------------------------------------------------

UPDATE_ITEM, ROLLBACK_ITEM = "Update of web was interrupted", "Rollback of web did not finish"
# how the update ended, the outcome on record, what else the record says, the item in Needs attention (None: nothing
# is refused). ``rolling_back_job`` alone is the update's own rollback; ``active_rev`` 2 is one by hand after an
# update that had ended well. The table in docs/updates-and-backups.md says the same.
STATES = {
    "update ended well": (applied_update, "applied", {}, None),
    "update cut off": (interrupted_update, "interrupted", {}, UPDATE_ITEM),
    "update cut off, not marked yet": (interrupted_update, "pending", {}, UPDATE_ITEM),
    "own rollback cut off": (interrupted_update, "rolling_back", {"rolling_back_job": 1}, UPDATE_ITEM),
    "own rollback ended well": (interrupted_update, "rolled_back", {"rolling_back_job": 1}, None),
    "own rollback failed, data not back": (
        interrupted_update, "rollback_failed", {"rolling_back_job": 1, "data_back": False}, ROLLBACK_ITEM),
    "own rollback failed, data back": (
        interrupted_update, "rollback_failed", {"rolling_back_job": 1, "data_back": True}, None),
    "own rollback failed under 2.4.2, new version there": (
        interrupted_update, "rollback_failed", {"rolling_back_job": 1}, ROLLBACK_ITEM),
    "by hand, cut off": (applied_update, "rolling_back", {"rolling_back_job": 2, "active_rev": 2}, ROLLBACK_ITEM),
    "by hand, failed, data not back": (
        applied_update, "rollback_failed", {"rolling_back_job": 2, "active_rev": 2, "data_back": False}, ROLLBACK_ITEM),
    "by hand, failed, data back": (
        applied_update, "rollback_failed", {"rolling_back_job": 2, "active_rev": 2, "data_back": True}, ROLLBACK_ITEM),
    "by hand after a cut off update, cut off": (
        interrupted_update, "rolling_back", {"rolling_back_job": 2, "active_rev": 1}, UPDATE_ITEM),
    "by hand after a cut off update, failed": (
        interrupted_update, "rollback_failed", {"rolling_back_job": 2, "active_rev": 1, "data_back": False},
        ROLLBACK_ITEM),
    "by hand after a cut off update, failed, data back": (
        interrupted_update, "rollback_failed", {"rolling_back_job": 2, "active_rev": 1, "data_back": True}, None),
    "by hand, ended well": (interrupted_update, "restored", {"rolling_back_job": 2, "active_rev": 1}, None),
}  # fmt: skip


def in_state(upd, name):
    """Bring ``web`` into the state ``name``; return its snapshot and the title Needs attention must show."""
    make, outcome, extra, title = STATES[name]
    make(upd)
    (snap,) = upd.snaps()
    apply._set_outcome(snap, outcome, **extra)
    return snap, title


@pytest.mark.parametrize("name", [n for n, s in STATES.items() if s[3] is None])
def test_a_state_without_an_item_refuses_nothing(upd, name):
    snap, _ = in_state(upd, name)
    assert interrupted_items(upd) == []
    assert redeploy(upd).status == "succeeded"
    rec = upd.run()
    assert rec.status == "succeeded", rec.error
    assert snap.is_dir()  # the copy from before the update is still there


@pytest.mark.parametrize("way", ["rollback", "by hand", "removal"])
@pytest.mark.parametrize("name", [n for n, s in STATES.items() if s[3] is not None])
def test_a_state_with_an_item_keeps_the_copy_and_has_a_way_out(upd, tmp_path, name, way):
    from stackhull.lifecycle import edge
    from stackhull.lifecycle import redeploy as lifecycle

    snap, title = in_state(upd, name)
    copy = tree_hash(snap)

    def scheduled():
        return upd.rt.runner.run_inline(apply.KIND, {"app": "web", "manual": False, "actor": "scheduler"},
                                        app_id="web", actor="scheduler")

    def legacy(on):
        with upd.rt.db.transaction() as conn:
            conn.execute("UPDATE apps SET publish_legacy = ? WHERE id = 'web'", (on,))

    for call in (lambda: redeploy(upd), upd.run):  # refused, and nothing is touched
        rec = refused(upd, call)
        assert rec.status == "failed" and "Roll it back first" in rec.error
    assert refused(upd, scheduled).status == "succeeded"  # it skips the app
    legacy(1)
    with pytest.raises(lifecycle.LifecycleError, match="Roll it back first"):  # a change that needs a redeploy
        refused(upd, lambda: edge.close_ports(StubCtx(upd.rt), "web"))
    legacy(0)
    lifecycle.start_app(StubCtx(upd.rt), "web")  # a start of the containers there are, and a backup, still work
    with run._stopper(StubCtx(upd.rt), upd.rt, "web", upd.rt.registry.get("web"), [])():
        pass
    (item,) = interrupted_items(upd)
    assert item["title"] == title and tree_hash(snap) == copy

    if way == "rollback":
        rec = run_rollback(upd)
        assert rec.status == "succeeded", rec.error
        assert (upd.cfg / "settings.json").read_text(encoding="utf-8") != '{"v": 2}'
    elif way == "by hand":
        os.replace(snap, tmp_path / "moved")
        assert tree_hash(tmp_path / "moved") == copy
    else:
        data = tree_hash(upd.cfg)
        rec = upd.rt.runner.run_inline("app.remove", {"app": "web"}, app_id="web", actor="operator")
        assert rec.status == "succeeded", rec.error
        assert tree_hash(upd.cfg) == data and tree_hash(snap) == copy
    assert interrupted_items(upd) == [] and apply.interrupted_refusal(upd.rt, "web") is None
    if way != "removal":
        assert redeploy(upd).status == "succeeded"


@pytest.mark.parametrize("error", [0, errno.EIO], ids=["written", "write-error"])
def test_the_updates_own_rollback_deletes_the_replaced_folder_only_once_the_restored_files_are_on_the_disk(
        upd, monkeypatch, error):  # fmt: skip
    before, seen, rmtree = tree_hash(upd.cfg), [], shutil.rmtree

    def flush(folder):
        seen.append("flush")
        assert tree_hash(upd.cfg) == before  # the restored files are in place by then
        return error

    def delete(path, *a, **k):
        if ".hull-pre-restore-" in str(path):
            seen.append("delete")
        return rmtree(path, *a, **k)

    monkeypatch.setattr(cut_off, "_syncfs", flush)
    monkeypatch.setattr(shutil, "rmtree", delete)
    upd.script_gate("boom", True)
    rec = upd.run()
    assert rec.status == "failed" and "was rolled back" in rec.error and tree_hash(upd.cfg) == before
    left = [p for p in upd.cfg.parent.iterdir() if p.name.startswith(".hull-pre-restore-")]
    if error:
        assert seen == ["flush"] and len(left) == 1
        assert str(left[0]) in upd.rt.runner.log_path(rec.id).read_text(encoding="utf-8")
    else:
        assert seen == ["flush", "delete"] and left == []
