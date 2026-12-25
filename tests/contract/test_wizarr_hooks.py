"""Wizarr's Plex setup is a ``checklist`` item; the operator's "Done" tick makes the link ``ok``."""

from __future__ import annotations

from pathlib import Path

import pytest
from _links_helpers import LinkCtx

from stackhull.apps import checklist
from stackhull.apps.manifest import load_manifest
from stackhull.core import activity
from stackhull.lifecycle import hookctx, login_guard
from stackhull.links.reconcile import sync

BUNDLED = Path(__file__).parents[2] / "src" / "stackhull" / "apps"


def test_manifest_shape():
    m = load_manifest(BUNDLED / "wizarr" / "app.yml")
    assert m.own_login and m.auth.allowed == ("app",) and [c.id for c in m.checklist] == ["plex-setup"]
    assert [mount.subpath for mount in m.containers.main.mounts] == ["database"]
    assert m.snapshot.sqlite == ("database/database.db", "database/wizarr_cache.sqlite")
    (media,) = m.consumes  # the setup wizard is given Plex when both media servers exist
    assert str(media.capability) == "media-server" and media.prefer == ("plex",)
    assert "Jellyfin" in m.checklist[0].title  # the operator's manual path to Jellyfin is in the wording


@pytest.mark.parametrize(
    ("status", "location", "state"),
    [
        (200, None, "off"),  # the page that makes the first admin
        (302, "/settings/", "on"),  # up to 2026.12.1: an admin exists, no media server yet
        (302, "/admin", "on"),  # up to 2026.12.1: an admin and a media server exist
        (302, "/login?next=%2Fsetup%2F", "on"),  # from 2026.12.2: an admin exists
        (302, "/login?next=http://example.com/setup/", "on"),
        (302, "http://example.com/login?next=%2Fsetup%2F", "on"),
        (302, "http://example.com/setup/", "unknown"),
        (302, "http://example.com", "unknown"),
        (308, "/setup/", "unknown"),  # the bare /setup redirect proves nothing
        (302, "/setup/", "unknown"),
        (302, "/elsewhere", "unknown"),
        (302, None, "unknown"),
        (403, None, "unknown"),  # from 2026.12.2: the admin accounts were removed later
        (500, None, "unknown"),
    ],
)
def test_the_setup_check_knows_the_answers_of_every_release_below_the_ceiling(
    pilot, monkeypatch, status, location, state
):
    env = pilot("wizarr")
    seen: list[str] = []

    def get(_http, path, **_kw):
        seen.append(path)
        return hookctx.Response(status, {"location": location} if location else {}, b"")

    monkeypatch.setattr(hookctx.Http, "get", get)
    assert login_guard.setup_state(LinkCtx(env.rt), "wizarr") == state
    assert seen == ["/setup/"]


def test_the_media_server_link_is_always_a_checklist_and_never_an_error(pilot):
    env = pilot("wizarr", "plex")
    for n in range(3):  # retried every sync, never escalates
        report = sync(LinkCtx(env.rt))
        # the first sync's writes are plex's own first libraries, not the link's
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
