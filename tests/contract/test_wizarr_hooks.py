"""WP-27c: wizarr's Plex setup is a ``checklist`` item; WP-83: the operator's "Done" tick makes the link ``ok``."""

from __future__ import annotations

from pathlib import Path

from _links_helpers import LinkCtx

from stackhull.apps import checklist
from stackhull.apps.manifest import load_manifest
from stackhull.core import activity
from stackhull.links.reconcile import sync

BUNDLED = Path(__file__).parents[2] / "src" / "stackhull" / "apps"


def test_manifest_shape():
    m = load_manifest(BUNDLED / "wizarr" / "app.yml")
    assert m.own_login and m.auth.allowed == ("app",) and [c.id for c in m.checklist] == ["plex-setup"]
    assert [mount.subpath for mount in m.containers.main.mounts] == ["database", "wizard_steps"]
    assert m.snapshot.sqlite == ("database/database.db",)
    (media,) = m.consumes  # WP-269: the setup wizard is given Plex when both media servers exist
    assert str(media.capability) == "media-server" and media.prefer == ("plex",)
    assert "Jellyfin" in m.checklist[0].title  # the operator's manual path to Jellyfin is in the wording


def test_the_media_server_link_is_always_a_checklist_and_never_an_error(pilot):
    env = pilot("wizarr", "plex")
    for n in range(3):  # retried every sync, never escalates
        report = sync(LinkCtx(env.rt))
        # the first sync's writes are plex's own first libraries (ADR-056), not the link's
        assert [r.status for r in report.results] == ["checklist"] and report.writes_total == (2 if n == 0 else 0)
        assert report.results[0].writes == 0
    row = env.rt.db.connection().execute("SELECT status, fail_count FROM links").fetchone()
    assert (row["status"], row["fail_count"]) == ("checklist", 0)


def tick(env, done):
    activity.record(env.rt.db, actor="operator", action=checklist.DONE if done else checklist.UNDONE,
                    target=checklist.target("wizarr", "plex-setup"), detail=None)  # fmt: skip


def test_the_done_tick_makes_the_link_ok_and_clearing_it_brings_the_checklist_back(pilot):
    env = pilot("wizarr", "plex")
    assert [r.status for r in sync(LinkCtx(env.rt)).results] == ["checklist"]
    tick(env, True)
    report = sync(LinkCtx(env.rt))
    assert [(r.status, r.writes, r.error) for r in report.results] == [("ok", 0, None)]
    tick(env, False)
    assert [r.status for r in sync(LinkCtx(env.rt)).results] == ["checklist"]
    row = env.rt.db.connection().execute("SELECT status, fail_count, managed_refs_json FROM links").fetchone()
    assert (row["status"], row["fail_count"], row["managed_refs_json"]) == ("checklist", 0, "[]")


def test_a_reinstall_clears_the_tick_so_the_link_waits_again(pilot):
    env = pilot("wizarr", "plex")
    tick(env, True)
    assert [r.status for r in sync(LinkCtx(env.rt)).results] == ["ok"]
    env.rt.db.connection().execute(
        "INSERT INTO activity(ts, actor, action, target, detail_json) VALUES ('2999-01-01T00:00:00Z','system','app.removed','wizarr','{}')")
    assert [r.status for r in sync(LinkCtx(env.rt)).results] == ["checklist"]
