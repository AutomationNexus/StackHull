"""WP-25 part a: crash recovery of an interrupted update and the image refs cleanup must keep."""

from __future__ import annotations

import tarfile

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


# -- WP-25 part b: rollback to previous ----------------------------------------------------------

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
    """WP-63: scratch data outside the snapshot is neither captured nor put back."""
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
    assert upd.rt.docker.inspect_container("cs-web")["Config"]["Image"].endswith(OLD)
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
    assert rec.status == "failed" and "cs update web --rollback" in rec.error
    assert upd.read_snap(upd.snaps()[0])["outcome"] == "applied"
    assert [e for e, _ in upd.events if e == "update_failed"]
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
