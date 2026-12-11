"""An exposure change (``edge.set_app``) or a port close (``app.close_ports``) keeps a durable journal while it runs.

The journal (``runtime_state`` key ``exposure.move:<app>``) is written before the app row changes and holds only what
the rollback rewrites: exposure, auth mode and the legacy-port flag. A clean change, or a rollback that completes,
clears it; a rollback that does not complete keeps it. A manager that dies mid-change finds the journal at its next
start and queues ``edge.recover_move``. A change that leaves the app no more exposed in any dimension (less reach, a
stronger sign-in, a port close) is finished; any other change is put back. Either way the app is redeployed when its
ports can differ and the edge is re-applied.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from _lifecycle_helpers import StubCtx
from _move_helpers import binds, declared, make_world, place, state

from stackhull.apps.registry import RegistryError
from stackhull.core import activity, jobs, runtime_state
from stackhull.lifecycle import alloc, attention, edge, login_guard, records
from stackhull.lifecycle.redeploy import LifecycleError
from stackhull.render.traefik import EdgeRenderError


class Died(BaseException):
    """The manager process stopping mid-change: nothing after this point runs, not even the rollback."""


class FakeRunner:
    def __init__(self, accepting=True):
        self.accepting, self.submitted = accepting, []

    def submit(self, kind, params, *, app_id=None, actor):
        self.submitted.append((kind, params, app_id, actor))
        return len(self.submitted)


@pytest.fixture
def world(life, tmp_path, monkeypatch):
    return make_world(life, tmp_path, monkeypatch)


def journal(rt, app_id):
    return runtime_state.get(rt.db, edge.MOVE_PREFIX + app_id)


def die_mid_move(rt, monkeypatch, app_id, **move):
    """Run a move whose manager dies right after the row write, before the containers are recreated."""
    with monkeypatch.context() as mp:
        mp.setattr(edge, "redeploy_app", lambda ctx, app: (_ for _ in ()).throw(Died()))
        mp.setattr(edge, "apply_edge", lambda ctx: (_ for _ in ()).throw(Died()))  # an auth-only change: no redeploy
        mp.setattr(edge, "_restore", lambda *a, **k: (_ for _ in ()).throw(Died()))
        mp.setattr(edge, "_close_restore", lambda *a, **k: (_ for _ in ()).throw(Died()))
        with pytest.raises(Died):
            if move:
                edge.set_app_edge(StubCtx(rt), app_id, **move)
            else:
                edge.close_ports(StubCtx(rt), app_id)
    rt.acts.clear()


def recovered(rt):
    """Return the details of the ``edge.move_recovered`` rows, newest first."""
    return [r.detail for r in activity.list_recent(rt.db, 20, action="edge.move_recovered")]


def undone(rt, now=None):
    """Return the attention items that tell the operator a change was undone."""
    return edge._rolled_back_items(attention.Ctx(rt, now or datetime.now(UTC)))


def narrowed(rt, app_id, start, **move):
    """Return ``state`` after a clean ``move`` from ``start``, then put the app back on ``start``."""
    m = place(rt, app_id, start)
    edge.set_app_edge(StubCtx(rt), app_id, **move)
    after = state(rt, m)
    place(rt, app_id, start)
    rt.acts.clear()
    return m, after


def grandfather(rt, app_id="plex"):
    m = place(rt, app_id, "internal")
    records.set_publish_legacy(rt.db, app_id, 1)
    alloc.allocate_app(rt, m, {}, "internal")
    rt.acts.clear()
    return m


# -- the journal around a move -------------------------------------------------------------------------------------


def test_the_journal_is_written_before_the_row(world, monkeypatch):
    m = place(world, "sonarr", "domain")
    before = state(world, m)
    real, seen = records.upsert_app, []

    def upsert(db, app_id, **kw):
        seen.append(journal(world, app_id))
        if len(seen) == 1:
            raise RuntimeError("database is locked")
        return real(db, app_id, **kw)

    monkeypatch.setattr(records, "upsert_app", upsert)
    with pytest.raises(RuntimeError, match="database is locked"):
        edge.set_app_edge(StubCtx(world), "sonarr", exposure="lan")
    assert seen[0]["kind"] == "move"
    assert seen[0]["before"] == {"exposure": "domain", "auth_mode": "app", "publish_legacy": False}
    assert seen[0]["target"]["exposure"] == "lan"
    assert state(world, m) == before and journal(world, "sonarr") is None  # the failed row write was put back too


def test_a_row_write_that_fails_half_way_is_put_back(world, monkeypatch):
    m = grandfather(world)
    real, calls = records.set_publish_legacy, []

    def flag(db, app_id, value):
        calls.append(value)
        if len(calls) == 1:
            raise RuntimeError("database is locked")
        return real(db, app_id, value)

    monkeypatch.setattr(records, "set_publish_legacy", flag)
    with pytest.raises(RuntimeError, match="database is locked"):
        edge.set_app_edge(StubCtx(world), "plex", exposure="lan")
    rec = records.get_app(world.db, "plex")
    assert (rec.exposure, rec.publish_legacy) == ("internal", True) and binds(world, m) == declared(m)
    assert journal(world, "plex") is None


def test_the_journal_holds_no_options(world, monkeypatch):
    place(world, "sonarr", "domain")
    records.upsert_app(world.db, "sonarr", options={"extra": {"note": "kept in the app row"}}, exposure="domain",
                       auth_mode="app")  # fmt: skip
    die_mid_move(world, monkeypatch, "sonarr", exposure="lan")
    value = journal(world, "sonarr")
    assert set(value) == {"kind", "before", "target", "started_at", "job_id"}
    assert set(value["before"]) == set(value["target"]) == {"exposure", "auth_mode", "publish_legacy"}
    assert "kept in the app row" not in repr(value)


def test_move_journal_is_cleared_after_a_clean_move(world):
    place(world, "sonarr", "domain")
    edge.set_app_edge(StubCtx(world), "sonarr", exposure="lan")
    assert records.get_app(world.db, "sonarr").exposure == "lan"
    assert journal(world, "sonarr") is None
    edge.set_app_edge(StubCtx(world), "sonarr", exposure="lan", auth="sso+bypass")  # an auth-only change too
    assert journal(world, "sonarr") is None


def test_the_journal_is_cleared_after_a_rollback_that_completes(world, monkeypatch):
    m = place(world, "sonarr", "domain")
    before = state(world, m)
    real, calls = edge.render_edge, []

    def flaky(settings, apps, manager, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise EdgeRenderError("sonarr: duplicate host")
        return real(settings, apps, manager, **kw)

    monkeypatch.setattr(edge, "render_edge", flaky)
    with pytest.raises(EdgeRenderError):
        edge.set_app_edge(StubCtx(world), "sonarr", exposure="lan")
    assert state(world, m) == before and journal(world, "sonarr") is None


def test_the_journal_is_kept_when_the_rollback_does_not_complete(world, monkeypatch):
    place(world, "prometheus", "internal")
    monkeypatch.setattr(edge, "check_app_edge", lambda *a, **k: ["its web route is missing"])
    with pytest.raises(LifecycleError, match="but not completely"):
        edge.set_app_edge(StubCtx(world), "prometheus", exposure="domain")
    assert journal(world, "prometheus")["before"]["exposure"] == "internal"


def test_a_failed_journal_clear_keeps_a_narrowing_move_and_its_journal(world, monkeypatch):
    """Undoing a narrowing move because its journal cannot be cleared would widen the app: both stay, the job fails."""
    place(world, "sonarr", "domain")
    with monkeypatch.context() as mp:
        mp.setattr(runtime_state, "compare_delete", lambda *a: (_ for _ in ()).throw(RuntimeError("db locked")))
        with pytest.raises(LifecycleError, match="could not be cleared"):
            edge.set_app_edge(StubCtx(world), "sonarr", exposure="lan")
    assert records.get_app(world.db, "sonarr").exposure == "lan"
    kept = journal(world, "sonarr")
    assert kept["before"]["exposure"] == "domain" and kept["target"]["exposure"] == "lan"
    edge.recover_move(StubCtx(world), "sonarr")  # the next start finishes it the same way
    assert records.get_app(world.db, "sonarr").exposure == "lan" and journal(world, "sonarr") is None
    assert recovered(world)[0]["direction"] == "completed"


def test_a_failed_journal_clear_rolls_a_widening_move_back(world, monkeypatch):
    """A widening move whose journal cannot be cleared is undone now, so the next start never undoes a reported success."""
    m = place(world, "sonarr", "lan")
    before = state(world, m)
    monkeypatch.setattr(runtime_state, "compare_delete", lambda *a: (_ for _ in ()).throw(RuntimeError("db locked")))
    with pytest.raises(RuntimeError, match="db locked"):
        edge.set_app_edge(StubCtx(world), "sonarr", exposure="domain")
    assert state(world, m) == before and journal(world, "sonarr")["before"]["exposure"] == "lan"


def test_a_failed_journal_clear_keeps_a_port_close(world, monkeypatch):
    grandfather(world)
    monkeypatch.setattr(runtime_state, "compare_delete", lambda *a: (_ for _ in ()).throw(RuntimeError("db locked")))
    with pytest.raises(LifecycleError, match="could not be cleared"):
        edge.close_ports(StubCtx(world), "plex")
    assert not records.get_app(world.db, "plex").publish_legacy
    assert journal(world, "plex")["target"]["publish_legacy"] is False


def test_a_journal_clear_that_fails_once_is_retried(world, monkeypatch):
    place(world, "sonarr", "domain")
    real, calls = runtime_state.compare_delete, []

    def flaky(*a):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database is locked")
        return real(*a)

    monkeypatch.setattr(runtime_state, "compare_delete", flaky)
    edge.set_app_edge(StubCtx(world), "sonarr", exposure="lan")
    assert records.get_app(world.db, "sonarr").exposure == "lan" and journal(world, "sonarr") is None
    assert len(calls) == 2


def test_a_pending_journal_is_settled_before_a_new_change(world, monkeypatch):
    m = place(world, "sonarr", "lan")
    die_mid_move(world, monkeypatch, "sonarr", exposure="domain")  # widening: it is put back on lan first
    edge.set_app_edge(StubCtx(world), "sonarr", exposure="internal")
    assert recovered(world)[0]["direction"] == "rolled_back" and recovered(world)[0]["to"] == "lan"
    assert records.get_app(world.db, "sonarr").exposure == "internal" and journal(world, "sonarr") is None
    assert world.acts == [("redeploy_app", "sonarr"), ("redeploy_app", "sonarr")]
    assert not binds(world, m) & declared(m)


def test_a_wider_change_waits_when_the_pending_journal_cannot_be_settled(world, monkeypatch):
    place(world, "sonarr", "lan")
    die_mid_move(world, monkeypatch, "sonarr", exposure="domain")
    pending = journal(world, "sonarr")
    monkeypatch.setattr(edge, "redeploy_app", lambda ctx, app: (_ for _ in ()).throw(RuntimeError("compose up failed")))
    with pytest.raises(LifecycleError, match="an earlier exposure change for sonarr could not be finished"):
        edge.set_app_edge(StubCtx(world), "sonarr", exposure="domain")  # wider than the earlier change's start
    assert journal(world, "sonarr") == pending and records.get_app(world.db, "sonarr").exposure == "lan"
    with pytest.raises(LifecycleError, match="could not be finished"):
        edge.close_ports(StubCtx(world), "sonarr")
    assert journal(world, "sonarr") == pending


def test_a_narrower_change_replaces_a_journal_whose_recovery_keeps_failing(world, monkeypatch):
    """A port taken (say) fails every recovery; moving the app to internal must still be possible."""
    m = place(world, "sonarr", "lan")
    die_mid_move(world, monkeypatch, "sonarr", exposure="domain")
    real, calls = edge.redeploy_app, []

    def flaky(ctx, app):
        calls.append(app)
        if len(calls) == 1:  # the settle's redeploy: the port is taken
            raise RuntimeError("port is already allocated")
        return real(ctx, app)

    monkeypatch.setattr(edge, "redeploy_app", flaky)
    edge.set_app_edge(StubCtx(world), "sonarr", exposure="internal")
    assert records.get_app(world.db, "sonarr").exposure == "internal" and journal(world, "sonarr") is None
    assert calls == ["sonarr", "sonarr"]  # the new change redeployed wherever the earlier one left the containers
    assert not binds(world, m) & declared(m)


def test_a_stuck_change_that_landed_on_sign_in_still_lets_the_app_go_internal(world, monkeypatch):
    """Own login off: the lan-to-domain move lands on sso+bypass, and moving to internal must not depend on that."""
    m = place(world, "sonarr", "lan", auth="app")
    monkeypatch.setattr(login_guard, "own_login_ready", lambda ctx, app: "off")
    die_mid_move(world, monkeypatch, "sonarr", exposure="domain")
    pending = journal(world, "sonarr")
    assert (pending["target"]["exposure"], pending["target"]["auth_mode"]) == ("domain", "sso+bypass")
    real, calls = edge.redeploy_app, []

    def flaky(ctx, app):
        calls.append(app)
        if len(calls) == 1:  # the settle's redeploy: the port is taken again
            raise RuntimeError("port is already allocated")
        return real(ctx, app)

    monkeypatch.setattr(edge, "redeploy_app", flaky)
    edge.set_app_edge(StubCtx(world), "sonarr", exposure="internal", auth="app")
    rec = records.get_app(world.db, "sonarr")
    assert (rec.exposure, rec.auth_mode) == ("internal", "app") and journal(world, "sonarr") is None
    assert calls == ["sonarr", "sonarr"]
    assert not binds(world, m) & declared(m)


def test_a_narrower_change_that_fails_keeps_the_app_where_the_recovery_was_taking_it(world, monkeypatch):
    place(world, "sonarr", "lan")
    die_mid_move(world, monkeypatch, "sonarr", exposure="domain")
    monkeypatch.setattr(edge, "redeploy_app", lambda ctx, app: (_ for _ in ()).throw(RuntimeError("compose up failed")))
    with pytest.raises(LifecycleError, match="could not be fully put back on lan"):
        edge.set_app_edge(StubCtx(world), "sonarr", exposure="internal")
    kept = journal(world, "sonarr")  # the replacing change's record: the next start finishes it to internal
    assert kept["before"]["exposure"] == "lan" and kept["target"]["exposure"] == "internal"
    assert records.get_app(world.db, "sonarr").exposure == "lan"


def test_a_recovery_without_the_app_definition_keeps_the_journal(world, monkeypatch):
    place(world, "sonarr", "lan")
    die_mid_move(world, monkeypatch, "sonarr", exposure="domain")
    pending = journal(world, "sonarr")

    def gone(app_id):
        raise RegistryError(f"unknown app {app_id}")

    monkeypatch.setattr(world.registry, "get", gone)
    ctx = StubCtx(world)
    edge.recover_move(ctx, "sonarr")  # no failure at every start: a warning, and the record waits
    assert journal(world, "sonarr") == pending and world.acts == []
    assert any("definition is missing" in line for line in ctx.lines)


# -- recovery at the next start ------------------------------------------------------------------------------------


def test_an_interrupted_widening_move_is_rolled_back_on_start(world, monkeypatch):
    m = place(world, "sonarr", "lan")
    before = state(world, m)
    die_mid_move(world, monkeypatch, "sonarr", exposure="domain")
    assert records.get_app(world.db, "sonarr").exposure == "domain" and journal(world, "sonarr") is not None
    world.runner = FakeRunner()
    edge.recover_interrupted_moves(world)
    assert world.runner.submitted == [("edge.recover_move", {"app": "sonarr"}, "sonarr", "system")]
    edge.recover_move(StubCtx(world), "sonarr")
    assert state(world, m) == before and world.acts == [("redeploy_app", "sonarr")]
    assert journal(world, "sonarr") is None
    rows = activity.list_recent(world.db, 20, action="edge.move_recovered")
    assert len(rows) == 1 and rows[0].target == "sonarr" and rows[0].actor == "system"
    assert rows[0].detail == {"kind": "move", "direction": "rolled_back", "changed": True, "from": "domain",
                              "to": "lan", "auth_from": "app", "auth_to": "app", "publish_legacy": False}  # fmt: skip
    assert [i.id for i in undone(world)] == ["exposure.rolled_back:sonarr"]


def test_an_interrupted_narrowing_move_is_completed_on_start(world, monkeypatch):
    m, after = narrowed(world, "sonarr", "domain", exposure="lan")
    die_mid_move(world, monkeypatch, "sonarr", exposure="lan")
    edge.recover_move(StubCtx(world), "sonarr")
    assert state(world, m) == after and world.acts == [("redeploy_app", "sonarr")]
    assert journal(world, "sonarr") is None
    assert recovered(world) == [{"kind": "move", "direction": "completed", "changed": True, "from": "lan", "to": "lan",
                                 "auth_from": "app", "auth_to": "app", "publish_legacy": False}]  # fmt: skip
    moves = activity.list_recent(world.db, 20, action="app.exposure")
    assert moves and moves[0].detail["from"] == "domain" and moves[0].detail["to"] == "lan"
    assert undone(world) == []


def test_a_death_at_the_journal_clear_after_a_narrowing_move_stays_narrow(world, monkeypatch):
    m, after = narrowed(world, "sonarr", "domain", exposure="lan")
    with monkeypatch.context() as mp:
        mp.setattr(runtime_state, "compare_delete", lambda *a: (_ for _ in ()).throw(Died()))
        mp.setattr(edge, "_restore", lambda *a, **k: (_ for _ in ()).throw(Died()))
        with pytest.raises(Died):
            edge.set_app_edge(StubCtx(world), "sonarr", exposure="lan")
    assert state(world, m) == after and journal(world, "sonarr") is not None
    edge.recover_move(StubCtx(world), "sonarr")
    assert state(world, m) == after and journal(world, "sonarr") is None


def test_an_interrupted_switch_to_sign_in_is_completed(world, monkeypatch):
    m, after = narrowed(world, "sonarr", "domain", auth="sso+bypass")
    die_mid_move(world, monkeypatch, "sonarr", auth="sso+bypass")
    edge.recover_move(StubCtx(world), "sonarr")
    assert state(world, m) == after and journal(world, "sonarr") is None
    assert world.acts == []  # the ports never differ for a sign-in change
    assert recovered(world)[0]["direction"] == "completed" and undone(world) == []


def test_an_interrupted_switch_away_from_sign_in_is_rolled_back(world, monkeypatch):
    m = place(world, "sonarr", "domain", auth="sso+bypass")
    before = state(world, m)
    die_mid_move(world, monkeypatch, "sonarr", auth="app")
    assert records.get_app(world.db, "sonarr").auth_mode == "app"
    edge.recover_move(StubCtx(world), "sonarr")
    assert state(world, m) == before and world.acts == [] and journal(world, "sonarr") is None
    assert recovered(world)[0]["direction"] == "rolled_back"
    items = undone(world)
    assert [(i.severity, i.app_id, i.action) for i in items] == [("info", "sonarr", ("Open app", "/apps/sonarr"))]
    assert items[0].title == "An interrupted sign-in change of sonarr was undone"
    assert "put back on the sso+bypass sign-in" in items[0].detail


def test_an_interrupted_mixed_change_is_rolled_back(world, monkeypatch):
    """Less reach but a weaker sign-in: not narrower in every dimension, so it is put back."""
    m = place(world, "sonarr", "domain", auth="sso+bypass")
    before = state(world, m)
    die_mid_move(world, monkeypatch, "sonarr", exposure="lan", auth="app")
    assert (records.get_app(world.db, "sonarr").exposure, records.get_app(world.db, "sonarr").auth_mode) == ("lan", "app")
    edge.recover_move(StubCtx(world), "sonarr")
    assert state(world, m) == before and journal(world, "sonarr") is None
    assert recovered(world)[0]["direction"] == "rolled_back"
    body = undone(world)[0].detail
    assert "put back on domain with the sso+bypass sign-in" in body


def test_the_undone_notice_goes_once_the_app_is_changed_again(world, monkeypatch):
    place(world, "sonarr", "domain", auth="sso+bypass")
    die_mid_move(world, monkeypatch, "sonarr", auth="app")
    edge.recover_move(StubCtx(world), "sonarr")
    assert len(undone(world)) == 1
    assert undone(world, datetime.now(UTC) + timedelta(days=8)) == []  # a week old
    later = (datetime.now(UTC) + timedelta(seconds=5)).isoformat(timespec="seconds").replace("+00:00", "Z")
    with world.db.transaction() as conn:
        conn.execute("INSERT INTO jobs(kind, app_id, status, created_at, finished_at, actor, log_path) VALUES "
                     "('edge.set_app', 'sonarr', 'succeeded', ?, ?, 'operator', 'x.log')", (later, later))
    assert undone(world) == []


def test_a_death_before_the_row_write_changes_nothing_and_clears(world, monkeypatch):
    m = place(world, "sonarr", "lan")
    before = state(world, m)
    with monkeypatch.context() as mp:
        mp.setattr(records, "upsert_app", lambda *a, **k: (_ for _ in ()).throw(Died()))
        with pytest.raises(Died):
            edge.set_app_edge(StubCtx(world), "sonarr", exposure="domain")
    world.acts.clear()
    edge.recover_move(StubCtx(world), "sonarr")
    assert state(world, m) == before and world.acts == [("redeploy_app", "sonarr")]
    assert journal(world, "sonarr") is None
    assert recovered(world)[0]["changed"] is False and undone(world) == []


def test_only_the_journalled_app_is_touched(world, monkeypatch):
    place(world, "sonarr", "domain")
    other = place(world, "radarr", "domain")
    other_before = state(world, other)
    die_mid_move(world, monkeypatch, "sonarr", exposure="lan")
    world.runner = FakeRunner()
    edge.recover_interrupted_moves(world)
    assert [s[2] for s in world.runner.submitted] == ["sonarr"]
    edge.recover_move(StubCtx(world), "sonarr")
    assert world.acts == [("redeploy_app", "sonarr")] and state(world, other) == other_before


def test_an_interrupted_port_close_is_completed_on_start(world, monkeypatch):
    m = grandfather(world)
    assert binds(world, m) == declared(m)
    die_mid_move(world, monkeypatch, "plex")
    assert records.get_app(world.db, "plex").publish_legacy is False
    assert journal(world, "plex")["kind"] == "close"
    world.runner = FakeRunner()
    edge.recover_interrupted_moves(world)
    assert world.runner.submitted == [("edge.recover_move", {"app": "plex"}, "plex", "system")]
    edge.recover_move(StubCtx(world), "plex")
    assert records.get_app(world.db, "plex").publish_legacy is False and not binds(world, m) & declared(m)
    assert world.acts == [("redeploy_app", "plex")] and journal(world, "plex") is None
    assert recovered(world)[0] == {"kind": "close", "direction": "completed", "changed": True, "from": "internal",
                                   "to": "internal", "auth_from": "app", "auth_to": "app", "publish_legacy": False}


def test_the_close_journal_is_cleared_after_a_clean_close_and_kept_when_its_rollback_fails(world, monkeypatch):
    grandfather(world)
    edge.close_ports(StubCtx(world), "plex")
    assert journal(world, "plex") is None
    grandfather(world, "sonarr")
    monkeypatch.setattr(edge, "check_app_edge", lambda *a, **k: ["host port 8989 is still published"])
    with pytest.raises(LifecycleError, match="not completely"):
        edge.close_ports(StubCtx(world), "sonarr")
    assert journal(world, "sonarr")["before"]["publish_legacy"] is True


def test_a_recovery_that_fails_keeps_the_journal(world, monkeypatch):
    place(world, "sonarr", "lan")
    die_mid_move(world, monkeypatch, "sonarr", exposure="domain")
    monkeypatch.setattr(edge, "redeploy_app", lambda ctx, app: (_ for _ in ()).throw(RuntimeError("compose up failed")))
    with pytest.raises(LifecycleError, match="could not be fully put back on lan"):
        edge.recover_move(StubCtx(world), "sonarr")
    assert journal(world, "sonarr")["before"]["exposure"] == "lan"
    assert recovered(world) == []


def test_a_forward_recovery_that_fails_keeps_the_journal_and_never_widens(world, monkeypatch):
    place(world, "sonarr", "domain")
    die_mid_move(world, monkeypatch, "sonarr", exposure="lan")
    monkeypatch.setattr(edge, "redeploy_app", lambda ctx, app: (_ for _ in ()).throw(RuntimeError("compose up failed")))
    with pytest.raises(LifecycleError, match="could not be finished on lan"):
        edge.recover_move(StubCtx(world), "sonarr")
    assert records.get_app(world.db, "sonarr").exposure == "lan" and journal(world, "sonarr")["target"]["exposure"] == "lan"
    assert recovered(world) == []


def test_a_journal_from_an_earlier_install_is_dropped_and_the_app_left_alone(world, monkeypatch):
    place(world, "sonarr", "domain")
    die_mid_move(world, monkeypatch, "sonarr", exposure="lan")
    m = place(world, "sonarr", "internal")  # removed and installed again meanwhile
    before = state(world, m)
    world.acts.clear()
    edge.recover_move(StubCtx(world), "sonarr")
    assert state(world, m) == before and world.acts == [] and journal(world, "sonarr") is None
    rows = activity.list_recent(world.db, 20, action="edge.move_discarded")
    assert len(rows) == 1 and rows[0].target == "sonarr" and "internal" in rows[0].detail["reason"]
    assert recovered(world) == []


@pytest.mark.parametrize("raw", ["{not json", '{"kind": "move", "before": {"exposure": "mars"}, "target": {}}'])
def test_an_unreadable_journal_is_dropped_instead_of_queued_at_every_start(world, raw):
    m = place(world, "sonarr", "domain")
    before = state(world, m)
    world.acts.clear()
    with world.db.transaction() as conn:
        conn.execute("INSERT INTO runtime_state(key, value_json, updated_at) VALUES (?, ?, '2026-01-01T00:00:00Z')",
                     (edge.MOVE_PREFIX + "sonarr", raw))  # fmt: skip
    edge.recover_move(StubCtx(world), "sonarr")
    assert runtime_state.keys(world.db, edge.MOVE_PREFIX) == []
    assert state(world, m) == before and world.acts == []
    world.runner = FakeRunner()
    edge.recover_interrupted_moves(world)
    assert world.runner.submitted == []


def test_a_recovery_for_an_app_that_is_gone_only_clears(world, monkeypatch):
    place(world, "sonarr", "domain")
    die_mid_move(world, monkeypatch, "sonarr", exposure="lan")
    records.mark_removed(world.db, "sonarr")
    edge.recover_move(StubCtx(world), "sonarr")
    assert world.acts == [] and journal(world, "sonarr") is None


def test_a_recovery_with_no_journal_does_nothing(world):
    place(world, "sonarr", "domain")
    world.acts.clear()
    edge.recover_move(StubCtx(world), "sonarr")
    assert world.acts == []


class LockSpy(StubCtx):
    def __init__(self, runtime):
        super().__init__(runtime)
        self.taken = []

    def locked(self, *names):
        self.taken.append(set(names))
        return super().locked(*names)


def test_the_recovery_job_runs_under_the_move_locks(world, monkeypatch):
    m = place(world, "sonarr", "lan")
    before = state(world, m)
    die_mid_move(world, monkeypatch, "sonarr", exposure="domain")
    ctx = LockSpy(world)
    jobs._KINDS["edge.recover_move"].fn(ctx, {"app": "sonarr"})
    assert ctx.taken and ctx.taken[-1] == set(edge._set_locks({"app": "sonarr"}, world))
    assert state(world, m) == before and journal(world, "sonarr") is None


# -- the startup hook and the kind ------------------------------------------------------------------------------------


def test_the_hook_needs_accepting_workers_and_skips_a_queued_recovery(world, monkeypatch):
    place(world, "sonarr", "domain")
    die_mid_move(world, monkeypatch, "sonarr", exposure="lan")
    world.runner = FakeRunner(accepting=False)
    edge.recover_interrupted_moves(world)
    assert world.runner.submitted == []
    with world.db.transaction() as conn:
        conn.execute("INSERT INTO jobs(kind, app_id, status, created_at, actor, log_path) "
                     "VALUES ('edge.recover_move', 'sonarr', 'queued', '2026-01-01T00:00:00Z', 'system', 'x.log')")
    world.runner = FakeRunner()
    edge.recover_interrupted_moves(world)
    assert world.runner.submitted == []


def test_the_hook_never_raises(world, monkeypatch, caplog):
    monkeypatch.setattr(runtime_state, "keys", lambda *a: (_ for _ in ()).throw(RuntimeError("db gone")))
    world.runner = FakeRunner()
    edge.recover_interrupted_moves(world)
    assert world.runner.submitted == [] and "could not be queued" in caplog.text


def test_one_failed_submit_does_not_stop_the_others(world, monkeypatch, caplog):
    for app_id in ("radarr", "sonarr"):
        place(world, app_id, "domain")
        die_mid_move(world, monkeypatch, app_id, exposure="lan")
    world.runner = FakeRunner()
    real = world.runner.submit

    def submit(kind, params, **kw):
        if params["app"] == "radarr":
            raise RuntimeError("queue full")
        return real(kind, params, **kw)

    world.runner.submit = submit
    edge.recover_interrupted_moves(world)
    assert [s[2] for s in world.runner.submitted] == ["sonarr"] and "radarr" in caplog.text


def test_the_hook_runs_after_the_route_takeover_recovery_and_before_the_pending_apply():
    from stackhull.api import lifespan
    from stackhull.lifecycle import route_takeover
    from stackhull.lifecycle import startup as startup_reconcile

    hooks = lifespan.STARTUP_HOOKS
    assert hooks.index(route_takeover.recover) < hooks.index(edge.recover_interrupted_moves)
    assert hooks.index(edge.recover_interrupted_moves) < hooks.index(edge.recover_pending_apply)
    assert hooks.index(edge.recover_interrupted_moves) < hooks.index(startup_reconcile.start_reconcile)


def test_the_recovery_kind_is_registered_retriable_and_never_quiet():
    kind = jobs._KINDS["edge.recover_move"]
    assert kind.quiet is False and kind.single_flight is False
    assert "edge.recover_move" in jobs.RETRIABLE
