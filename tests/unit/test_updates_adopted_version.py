"""The running version of an app on its 1.x image, and of a container without an ``update:`` block after a pin rise.

The numbers: the image is 6.3.0, the catalog pins 7.0.3 and the registry's newest release is 7.0.4.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
import yaml
from _lifecycle_helpers import StubCtx
from _update_helpers import NEW, OLD, SIDE_NEW, SIDE_OLD
from test_updates_apply_versions import digest, label, main_ref, pulls, repin, row
from test_updates_check import deploy

from stackhull.api.routers.updates import TagBody, hold_version, list_updates, skip_version
from stackhull.apps.registry import Registry
from stackhull.cli.commands import update as update_cmd
from stackhull.cli.commands import updates as updates_cmd
from stackhull.docker.controller import ImageSummary
from stackhull.docker.registry_client import RegistryError, TagList
from stackhull.lifecycle import options, records, status
from stackhull.lifecycle.redeploy import redeploy_app
from stackhull.updates import apply, check, digest as weekly, running

V = {"update": r"{series: '^\d+\.\d+\.\d+$'}"}
V1_REPO = "example.org/oldorg/web"
RUNS = "sha256:" + "ab" * 32
RELEASES = ["6.3.0", "6.4.0", "7.0.3", "7.0.4"]
versioned = pytest.mark.parametrize("upd", [V], indirect=True)
with_sidecar = pytest.mark.parametrize("upd", [{**V, "sidecar": True}], indirect=True)


def adopt(upd, tag="7.0.3", *, is_release=None, version=None, tags=RELEASES, pin="7.0.3", also=None):
    """Leave ``web`` as an older StackHull did: the 1.x digest, the ``v1`` mark and ``tag`` beside it.

    ``is_release``: the registry has the running digest under this tag. ``version``: the image's version label.
    ``also``: more refs. The render hash is the one of that very row, so only a real change makes a redeploy render
    anew (``test_the_render_hash_of_2_6_0_still_matches`` holds the hashes 2.6.0 itself wrote for such rows).
    """
    rt = upd.rt
    repin(upd, pin)
    dep = records.active_deployment(rt.db, "web")
    refs = {**dep.image_refs, "main": {"repo": V1_REPO, "tag": tag, "digest": RUNS, "v1": True, "adopted": True}} | (also or {})

    def put(column, value):
        with rt.db.transaction() as conn:
            conn.execute(f"UPDATE deployments SET {column} = ? WHERE id = ?", (value, dep.id))

    put("image_refs_json", json.dumps(refs))
    app = records.get_app(rt.db, "web")
    put("render_hash", options._hash(rt, rt.registry.get("web"), app.options, app.exposure))
    if version is not None:
        rt.docker.add_image(f"{V1_REPO}@{RUNS}", ImageSummary("sha256:" + "ee" * 32, version=version))
    upd.reg.tags["example.com/web"] = list(tags)
    for t in {*tags, pin}:
        upd.reg.answers[f"example.com/web:{t}"] = RUNS if t == is_release else digest(f"example.com/web:{t}")
    redeploy_app(StubCtx(rt), "web")  # the same render: only the files and the container follow the row
    assert records.active_deployment(rt.db, "web").image_refs == refs
    rt.docker.calls.clear()


def recheck(upd):
    """Run the check and return the refs it asked the registry for."""
    asked, real = [], type(upd.reg).head_manifest
    upd.reg.head_manifest = lambda ref: asked.append(ref) or real(upd.reg, ref)
    try:
        check.check_app(upd.rt, "web", client=upd.reg)
    finally:
        del upd.reg.head_manifest
    return asked


def offline(upd):
    error = RegistryError("network", "no route")
    upd.reg.answers = dict.fromkeys(upd.reg.answers, error)

    def list_tags(repo):
        raise error

    upd.reg.list_tags = list_tags


def change_render(upd):
    """Change something real in the app's compose project."""
    yml = upd.apps / "web" / "app.yml"
    yml.write_text(yml.read_text(encoding="utf-8").replace("runs_as: image", "runs_as: uid", 1), encoding="utf-8")
    upd.rt.registry = Registry.load(upd.apps)


def shown(upd, container="main"):
    """The version, the offer and its step as every view reads them."""
    r = next(r for r in running.views(upd.rt, "web") if r["container"] == container)
    return r["tag"], r["available_tag"], r["bump"]


def container(upd):
    return upd.rt.docker.inspect_container("hull-web")


def checked_beside(upd):
    """Run the check job over ``web`` and then a second app, whose row must be there afterwards."""
    deploy(upd.rt, "zz", {"main": ("example.test/zz", "1", SIDE_OLD)})
    upd.reg.answers["example.test/zz:1"] = SIDE_NEW
    rec = upd.rt.runner.run_inline(check.KIND, {}, actor="operator")
    rows = {r["app_id"]: r["available_digest"] for r in upd.rt.db.connection().execute("SELECT * FROM updates")}
    assert rows["zz"] == SIDE_NEW
    return rec


def left_alone(upd):
    """Neither the schedule, nor "update all", nor "all safe" takes main."""
    return (apply._candidates(upd.rt) == [] and apply.safe_plan(upd.rt) == []
            and weekly.counts(upd.rt)["safe"] == 0)  # fmt: skip


# --- the running version ------------------------------------------------------------------------------------------


@versioned
@pytest.mark.parametrize("tag", ["latest", "7.0.3"])
def test_the_release_with_the_running_digest_names_the_version(upd, tag):
    adopt(upd, tag, is_release="6.3.0", version="v6.4.0")  # the registry outranks the label
    recheck(upd)
    r = row(upd)
    assert (r["tag"], r["available_tag"], r["bump"], r["available_digest"]) == ("6.3.0", "7.0.4", "major", None)
    assert shown(upd) == ("6.3.0", "7.0.4", "major")
    assert recheck(upd) == ["example.com/web:7.0.3"]  # settled: only the ordinary digest check asks again
    assert row(upd)["tag"] == "6.3.0"


@versioned
@pytest.mark.parametrize("version", ["6.3.0", "v6.3.0"])
def test_the_images_own_label_names_the_version_when_no_release_has_the_digest(upd, version):
    adopt(upd, version=version)
    assert len(recheck(upd)) <= 1 + check.series.IDENTIFY_HEADS
    assert (row(upd)["tag"], row(upd)["available_tag"], row(upd)["bump"]) == ("6.3.0", "7.0.4", "major")


@versioned
@pytest.mark.parametrize("version", [None, "", "beta", "ubuntu-24.04"])
def test_without_a_release_or_a_usable_label_the_version_is_unknown(upd, version):
    adopt(upd, version=version)
    recheck(upd)
    assert shown(upd) == ("unknown", "7.0.4", "track_manual") and left_alone(upd)
    assert status.app_status(upd.rt, "web")  # the view of the app still builds


@versioned
def test_an_unreachable_registry_leaves_the_label_or_unknown_and_is_asked_again(upd):
    adopt(upd)
    answers = dict(upd.reg.answers, **{"example.com/web:6.3.0": RUNS})
    offline(upd)
    recheck(upd)
    assert shown(upd)[0] == "unknown" and left_alone(upd)
    del upd.reg.list_tags
    upd.reg.answers = answers
    recheck(upd)
    assert shown(upd) == ("6.3.0", "7.0.4", "major")


@versioned
@pytest.mark.parametrize("version", ["7.0." + "9" * 5000, "7.0.1-" + "a" * 200, "7.0.1+x", "\uff17.0.1", "7.0.1\n7.0.2"])
def test_a_label_that_cannot_be_a_tag_counts_as_none(upd, version):
    adopt(upd, version=version)
    change_render(upd)
    redeploy_app(StubCtx(upd.rt), "web")  # it reads the label too
    assert label(upd) == "unknown"
    recheck(upd)
    assert shown(upd) == ("unknown", "7.0.4", "track_manual") and left_alone(upd)


@versioned
@pytest.mark.parametrize(("version", "truncated", "want"), [
    ("6.2.0", False, "unknown"), ("9.9.9", False, "unknown"), ("9.9.9", True, "unknown"), ("6.2.0", True, "6.2.0"),
    ("7.0.3", False, "7.0.3")])
def test_a_label_the_registry_never_released_names_nothing(upd, version, truncated, want):
    adopt(upd, version=version)
    upd.reg.list_tags = lambda repo: TagList(list(RELEASES), truncated)
    recheck(upd)
    assert shown(upd)[0] == want  # a cut listing can lack an old release, so only a too high one is refused


@versioned
@pytest.mark.parametrize("broken", ["rate_limited", "auth", "docker"])
def test_a_version_that_cannot_be_read_is_unknown_and_the_other_apps_are_checked(upd, monkeypatch, broken):
    adopt(upd, version="7.0.1" if broken == "docker" else None)
    with upd.rt.db.transaction() as conn:
        conn.execute("DELETE FROM updates")
    if broken == "docker":
        monkeypatch.setattr(upd.rt.docker, "inspect_image", lambda ref: (_ for _ in ()).throw(RuntimeError("no answer")))
    else:
        error = RegistryError(broken, "no")
        upd.reg.answers = {k: error for k in upd.reg.answers if k.startswith("example.com/web")}
        upd.reg.list_tags = lambda repo: (_ for _ in ()).throw(error)
    assert checked_beside(upd).status == "succeeded"
    assert shown(upd)[0] == "unknown" and left_alone(upd)


@versioned
def test_an_app_whose_check_breaks_does_not_stop_the_others(upd, monkeypatch):
    adopt(upd)
    with upd.rt.db.transaction() as conn:
        conn.execute("DELETE FROM updates")
    monkeypatch.setattr(running, "image_label", lambda rt, ref: int("x"))
    rec = checked_beside(upd)
    assert rec.status == "failed" and "web" in rec.error and "zz" not in rec.error  # seen, and named


@versioned
def test_an_unreachable_registry_still_shows_the_labelled_version(upd):
    adopt(upd, version="6.3.0")
    offline(upd)
    recheck(upd)
    assert shown(upd)[0] == "6.3.0" and left_alone(upd)


@versioned
def test_a_row_stored_before_the_fix_is_not_believed_before_the_next_check(upd):
    adopt(upd)
    with upd.rt.db.transaction() as conn:
        conn.execute("UPDATE updates SET tag = '7.0.3', available_tag = '7.0.4', available_version = '7.0.4',"
                     " bump = 'patch', available_digest = NULL WHERE container = 'main'")
    assert shown(upd) == ("unknown", "7.0.4", "track_manual") and left_alone(upd)


@versioned
def test_an_image_older_than_the_pin_is_offered_the_pin_although_the_row_names_it(upd):
    adopt(upd, is_release="6.3.0", tags=["6.3.0", "7.0.3"])
    recheck(upd)
    assert shown(upd) == ("6.3.0", "7.0.3", "major")


@versioned
@pytest.mark.parametrize(("action", "after"), [(skip_version, None), (hold_version, "7.0.3")])
def test_an_offer_read_from_an_older_row_can_be_skipped_or_held(upd, action, after):
    adopt(upd)
    with upd.rt.db.transaction() as conn:  # the row of an older StackHull: only the digest of the pin
        conn.execute("UPDATE updates SET tag = '7.0.3', available_tag = NULL, available_version = NULL, bump = NULL,"
                     " available_digest = ? WHERE container = 'main'", (digest("example.com/web:7.0.3"),))  # fmt: skip
    assert shown(upd) == ("unknown", "7.0.3", "track_manual")
    action("web", TagBody(tag="7.0.3"), upd.rt)
    r = next(r for r in running.views(upd.rt, "web") if r["container"] == "main")
    assert (r["available_tag"], r["available_digest"]) == (after, None) and not running.pending(r)


# --- what may take the offer --------------------------------------------------------------------------------------


@versioned
@pytest.mark.parametrize("found", ["6.3.0", None])
def test_a_major_or_unknown_step_needs_the_confirmation(upd, found):
    adopt(upd, is_release=found)
    recheck(upd)
    assert left_alone(upd)
    assert [(g["tag"], g["reason"]) for g in apply.gated_offers(upd.rt)] == [
        ("7.0.4", "major" if found else "unverified")]  # fmt: skip
    upd.run(manual=False, actor="scheduler")
    assert pulls(upd) == [] and main_ref(upd)["digest"] == RUNS
    rec = upd.run()
    code = "major_requires_allow" if found else "unverified_version"
    assert rec.status == "failed" and code in rec.error and pulls(upd) == []


@versioned
@pytest.mark.parametrize(("release", "code"), [
    (None, "unverified_version"), ("6.3.0", "major_requires_allow"), ("7.0.1", None)])
def test_an_app_no_check_has_looked_at_asks_before_it_moves_to_the_pin(upd, release, code):
    adopt(upd)
    dep = records.active_deployment(upd.rt.db, "web")
    with upd.rt.db.transaction() as conn:
        conn.execute("DELETE FROM updates")
        if release:  # a redeploy that rendered anew read it from the image's label
            running.remember(conn, dep, {"main": {"tag": release, "final": False}})
    upd.run(manual=False, actor="scheduler")
    assert pulls(upd) == [] and main_ref(upd)["digest"] == RUNS
    rec = upd.run()
    if code:
        assert rec.status == "failed" and code in rec.error and pulls(upd) == []
        rec = upd.run(allow_major=True)
    assert rec.status == "succeeded", rec.error
    assert (main_ref(upd)["tag"], main_ref(upd).get("v1")) == ("7.0.3", None)


@versioned
def test_a_known_patch_step_is_still_applied_by_the_schedule(upd):
    adopt(upd, is_release="7.0.1", tags=["7.0.1", "7.0.3", "7.0.4"])
    recheck(upd)
    assert shown(upd) == ("7.0.1", "7.0.4", "patch") and apply._candidates(upd.rt) == ["web"]
    rec = upd.run(manual=False, actor="scheduler")
    assert rec.status == "succeeded", rec.error
    assert (main_ref(upd)["tag"], main_ref(upd).get("v1")) == ("7.0.4", None)


@versioned
def test_the_update_leaves_an_ordinary_ref_and_the_rollback_returns_to_the_named_image(upd):
    adopt(upd, is_release="6.3.0")
    recheck(upd)
    rec = upd.run(allow_major=True)
    assert rec.status == "succeeded", rec.error
    to = digest("example.com/web:7.0.4")
    assert main_ref(upd) == {"repo": "example.com/web", "tag": "7.0.4", "digest": to, "adopted": True}
    assert label(upd) == "7.0.4" and shown(upd)[0] == "7.0.4"
    rec = upd.rt.runner.run_inline(apply.ROLLBACK, {"app": "web", "actor": "operator"}, app_id="web", actor="operator")
    assert rec.status == "succeeded", rec.error
    ref = main_ref(upd)
    assert (ref["repo"], ref["digest"], ref["v1"]) == (V1_REPO, RUNS, True)
    assert shown(upd)[0] == "6.3.0" and row(upd)["tag"] == "6.3.0" and row(upd)["held_tag"] == "7.0.4"
    recheck(upd)
    assert shown(upd) == ("6.3.0", "7.0.4", "major") and left_alone(upd)


@pytest.mark.parametrize("upd", [{**V, "follows": True}], indirect=True)
def test_a_pair_on_1x_images_moves_together_and_only_when_confirmed(upd):
    yml = upd.apps / "web" / "app.yml"
    yml.write_text(yml.read_text(encoding="utf-8").replace('"tag": "1.2.3"', '"tag": "7.0.3"'), encoding="utf-8")
    old = {"repo": "example.org/oldorg/ml", "tag": "7.0.3", "digest": "sha256:" + "cd" * 32, "v1": True, "adopted": True}
    adopt(upd, is_release="6.3.0", also={"ml": old})
    upd.reg.tags["example.com/ml"] = RELEASES
    for t in RELEASES:
        upd.reg.answers[f"example.com/ml:{t}"] = old["digest"] if t == "6.3.0" else digest(f"example.com/ml:{t}")
    recheck(upd)
    assert shown(upd) == ("6.3.0", "7.0.4", "major") and shown(upd, "ml")[0] == "6.3.0" and left_alone(upd)
    upd.run(manual=False, actor="scheduler")
    assert upd.run().status == "failed" and pulls(upd) == []
    rec = upd.run(allow_major=True)
    assert rec.status == "succeeded", rec.error
    refs = records.active_deployment(upd.rt.db, "web").image_refs
    assert {k: (r["repo"], r["tag"], r.get("v1")) for k, r in refs.items()} == {
        "main": ("example.com/web", "7.0.4", None), "ml": ("example.com/ml", "7.0.4", None)}


# --- a kept image keeps its version -------------------------------------------------------------------------------


@versioned
@pytest.mark.parametrize("tag", ["latest", "7.0.3"])
def test_a_redeploy_recreates_nothing_for_the_version_alone(upd, tag):
    adopt(upd, tag, is_release="6.3.0")
    before = upd.deployments()
    recheck(upd)
    redeploy_app(StubCtx(upd.rt), "web")
    compose = (upd.stack / "compose.yml").read_bytes()
    repin(upd, "7.0.4")  # nor does a newer catalog pin
    redeploy_app(StubCtx(upd.rt), "web")
    after = upd.deployments()
    assert [(d["id"], d["rev"], d["render_hash"]) for d in after] == [
        (d["id"], d["rev"], d["render_hash"]) for d in before]  # fmt: skip
    assert (upd.stack / "compose.yml").read_bytes() == compose
    assert main_ref(upd)["tag"] == tag and shown(upd)[0] == "6.3.0"


@versioned
@pytest.mark.parametrize(("checked", "want"), [(True, "6.3.0"), (False, "unknown")])
def test_a_redeploy_that_renders_anew_corrects_the_row_and_the_label(upd, checked, want):
    adopt(upd, is_release="6.3.0")
    if checked:
        recheck(upd)
    change_render(upd)
    redeploy_app(StubCtx(upd.rt), "web")
    assert (main_ref(upd)["tag"], main_ref(upd)["digest"], main_ref(upd)["v1"]) == (want, RUNS, True)
    assert label(upd) == want
    assert options.has_pending(upd.rt, upd.rt.registry.get("web")) is False


@with_sidecar
def test_an_update_of_another_container_leaves_the_version_alone(upd):
    adopt(upd, "latest", is_release="6.3.0")
    recheck(upd)
    upd.reg.answers["example.com/db:1"] = SIDE_NEW
    rec = upd.run(manual=False, actor="scheduler")
    assert rec.status == "succeeded", rec.error
    assert pulls(upd) == [f"example.com/db@{SIDE_NEW}"]
    ref = main_ref(upd)
    assert (ref["tag"], ref["digest"], ref["v1"]) == ("6.3.0", RUNS, True)
    assert label(upd) == "6.3.0" and shown(upd)[0] == "6.3.0"


@versioned
@pytest.mark.parametrize(("release", "want"), [("6.3.0", "6.3.0"), (None, "unknown")])
def test_every_later_redeploy_keeps_the_image_and_its_version(upd, release, want):
    adopt(upd, is_release=release)
    recheck(upd)
    for n, runs_as in enumerate(("uid", "image", "uid")):  # each one renders anew
        yml = upd.apps / "web" / "app.yml"
        text = yml.read_text(encoding="utf-8")
        yml.write_text(text.replace("runs_as: " + ("uid" if runs_as == "image" else "image"), f"runs_as: {runs_as}", 1),
                       encoding="utf-8")  # fmt: skip
        repin(upd, f"7.0.{4 + n}")
        redeploy_app(StubCtx(upd.rt), "web")
        ref = main_ref(upd)
        assert (ref["repo"], ref["tag"], ref["digest"], ref["v1"]) == (V1_REPO, want, RUNS, True)
        assert label(upd) == want and container(upd)["Config"]["Image"] == f"{V1_REPO}@{RUNS}"
    assert pulls(upd) == [] or set(pulls(upd)) == {f"{V1_REPO}@{RUNS}"}  # never another image


@versioned
def test_a_wrong_record_is_corrected_without_a_restart_or_a_pull(upd):
    adopt(upd, is_release="6.3.0")
    before = container(upd)["Id"]
    recheck(upd)
    assert shown(upd)[0] == "6.3.0" and upd.methods().count("compose_up") == 0 and pulls(upd) == []
    redeploy_app(StubCtx(upd.rt), "web")
    assert container(upd)["Id"] == before and shown(upd)[0] == "6.3.0"


@versioned
@pytest.mark.parametrize("release", ["6.3.0", None])
def test_update_all_queues_nothing_and_the_command_names_the_extra_word(upd, release):
    adopt(upd, is_release=release)
    recheck(upd)
    assert apply.apply_all(upd.rt, actor="operator") == []
    rows = [r for r in list_updates(upd.rt) if r["container"] == "main"]
    assert [(r["current_tag"], r["available_tag"]) for r in rows] == [(release or "unknown", "7.0.4")]
    assert update_cmd._update_plan(rows, None) == ([], [])
    assert [g[0] for g in update_cmd._gated_plan(rows)] == ["skip (major)" if release else "skip (unverified)"]
    assert update_cmd._hint("web", rows).endswith("--allow-major")


@with_sidecar
def test_an_app_that_never_ran_on_1x_is_untouched(upd):
    stored = [dict(r) for r in upd.rt.db.connection().execute("SELECT * FROM updates ORDER BY container")]
    assert running.views(upd.rt, "web") == stored
    assert shown(upd) == ("1.2.3", "1.2.4", "patch") and apply._candidates(upd.rt) == ["web"]
    rows, refs = upd.deployments(), records.active_deployment(upd.rt.db, "web").image_refs
    before = container(upd)["Id"]
    recheck(upd)
    redeploy_app(StubCtx(upd.rt), "web")
    assert upd.deployments() == rows and container(upd)["Id"] == before
    assert all(set(r) == {"repo", "tag", "digest"} for r in refs.values())


@with_sidecar
@pytest.mark.parametrize(("tag", "side", "written"), [
    ("latest", "1", "8f7c0d7304d8b8915b2c297e0329609d827837726c883ead3714c4cda1ffd904"),
    ("7.0.3", "1", "f5645576b7ef2dc7d680a025b82428ea3fe4d6adb89a45846414f0b976c20d55"),
    ("7.0.3", "2", "2e757acfdc63bad57457043d44be585a610505329f72b47464ac02b3836a7913")])
def test_the_render_hash_of_2_6_0_still_matches(upd, tag, side, written):
    """``written``: the hash the source of v2.6.0 computed for these refs, copied here and never computed again."""
    rt = upd.rt
    repin(upd, "7.0.3")
    side_pin(upd, "2")  # raised, also where the row still has the tag 1
    dep = records.active_deployment(rt.db, "web")
    refs = {"main": {"repo": V1_REPO, "tag": tag, "digest": RUNS, "v1": True, "adopted": True},
            "db": {**dep.image_refs["db"], "tag": side}}  # fmt: skip
    app = records.get_app(rt.db, "web")
    for found in ({}, {"release": {"tag": "6.3.0", "final": True}}):  # before and after the check named the release
        refs["main"] |= found
        with rt.db.transaction() as conn:
            conn.execute("UPDATE deployments SET image_refs_json = ? WHERE id = ?", (json.dumps(refs), dep.id))
        assert options._render_hash(rt, rt.registry.get("web"), app.options, app.exposure) == f"sha256:{written}"


# --- a container without an ``update:`` block ---------------------------------------------------------------------


def side_pin(upd, tag):
    yml = upd.apps / "web" / "app.yml"
    text = yml.read_text(encoding="utf-8")
    yml.write_text(text.replace('{image: example.com/db, tag: "1"', f'{{image: example.com/db, tag: "{tag}"'),
                   encoding="utf-8")  # fmt: skip
    upd.rt.registry = Registry.load(upd.apps)


def side_ref(upd):
    return records.active_deployment(upd.rt.db, "web").image_refs["db"]


@with_sidecar
def test_a_raised_pin_is_offered_and_the_kept_image_keeps_its_tag(upd):
    side_pin(upd, "2")
    upd.reg.answers |= {"example.com/db:2": SIDE_NEW, "example.com/web:1.2.4": NEW}
    rev = records.active_deployment(upd.rt.db, "web").rev
    redeploy_app(StubCtx(upd.rt), "web")
    assert records.active_deployment(upd.rt.db, "web").rev == rev  # the new pin alone recreates nothing
    change_render(upd)
    redeploy_app(StubCtx(upd.rt), "web")
    assert (side_ref(upd)["tag"], side_ref(upd)["digest"]) == ("1", SIDE_OLD)
    compose = yaml.safe_load((upd.stack / "compose.yml").read_text(encoding="utf-8"))
    assert [s["labels"]["io.stackhull.tag"] for s in compose["services"].values() if "example.com/db" in s["image"]] == [
        "1"]  # fmt: skip
    assert "example.com/db:2" in recheck(upd)
    r = next(r for r in running.views(upd.rt, "web") if r["container"] == "db")
    assert (r["tag"], r["available_digest"]) == ("1", SIDE_NEW)
    assert upd.run().status == "succeeded"
    assert (side_ref(upd)["tag"], side_ref(upd)["digest"]) == ("2", SIDE_NEW)


@with_sidecar
def test_a_tag_an_older_release_wrote_beside_a_kept_digest_is_not_shown(upd):
    side_pin(upd, "2")
    upd.reg.answers["example.com/db:2"] = SIDE_NEW
    dep = records.active_deployment(upd.rt.db, "web")  # rev 1 pulled SIDE_OLD as 1; the next row says 2
    refs = {**dep.image_refs, "db": {**dep.image_refs["db"], "tag": "2"}}
    records.activate(upd.rt.db, records.insert_deployment(upd.rt.db, "web", image_refs=refs, render_hash="old"))
    recheck(upd)
    r = next(r for r in running.views(upd.rt, "web") if r["container"] == "db")
    assert (r["tag"], r["available_digest"]) == ("1", SIDE_NEW)
    redeploy_app(StubCtx(upd.rt), "web")
    assert (side_ref(upd)["tag"], side_ref(upd)["digest"]) == ("1", SIDE_OLD)


def test_the_schedule_never_takes_a_raised_pin(upd, monkeypatch):
    repin(upd, "9")  # no redeploy: only the catalog moved
    upd.reg.answers["example.com/web:9"] = NEW
    recheck(upd)
    assert (shown(upd)[0], row(upd)["available_digest"]) == ("1", NEW)
    monkeypatch.setattr(apply, "window_end", lambda window, now: datetime(2030, 1, 1, tzinfo=UTC))
    assert apply.auto_apply_tick(upd.rt) == [] and apply.apply_all(upd.rt, actor="operator") == []
    upd.run(manual=False, actor="scheduler")  # a job queued for another container of the app
    assert pulls(upd) == [] and (main_ref(upd)["tag"], main_ref(upd)["digest"]) == ("1", OLD)
    rec = upd.run()
    assert rec.status == "succeeded", rec.error
    assert (main_ref(upd)["tag"], main_ref(upd)["digest"]) == ("9", NEW)


def test_the_schedule_still_takes_a_rebuilt_image_under_the_same_tag(upd):
    assert apply._candidates(upd.rt) == ["web"]
    assert upd.run(manual=False, actor="scheduler").status == "succeeded"
    assert (main_ref(upd)["tag"], main_ref(upd)["digest"]) == ("1", NEW)


def test_a_1x_image_without_an_update_block_is_unknown_and_waits_for_a_manual_update(upd):
    adopt(upd, "1", pin="1")
    recheck(upd)
    r = next(r for r in running.views(upd.rt, "web") if r["container"] == "main")
    assert (r["tag"], r["available_digest"]) == ("unknown", digest("example.com/web:1")) and left_alone(upd)
    assert apply.gated_offers(upd.rt) == [{"app": "web", "container": "main", "tag": "1", "reason": "unverified"}]
    upd.run(manual=False, actor="scheduler")
    assert pulls(upd) == [] and main_ref(upd)["digest"] == RUNS
    rec = upd.run()  # by hand, but not confirmed
    assert rec.status == "failed" and "unverified_version" in rec.error
    assert pulls(upd) == [] and main_ref(upd)["digest"] == RUNS
    rec = upd.run(allow_major=True)
    assert rec.status == "succeeded", rec.error
    assert shown(upd) == ("1", None, None)
    ref = main_ref(upd)
    assert (ref["repo"], ref["tag"], ref.get("v1"), ref["adopted"]) == ("example.com/web", "1", None, True)


def test_update_all_shows_a_1x_image_without_an_update_block_as_skipped(upd, capsys):
    adopt(upd, "1", pin="1")
    recheck(upd)
    rows = list_updates(upd.rt)
    todo, skipped = update_cmd._update_plan(rows, None)
    assert todo == [] and [s for s, _ in skipped] == ["skip (unverified)"]
    update_cmd._show_gated(rows, update_cmd._gated_plan(rows), [r for _, r in skipped])
    assert "could not be identified" in (out := capsys.readouterr().out) and "updates apply web --allow-major" in out
    assert updates_cmd.refusal("web", *updates_cmd.gates(rows, "web"))  # ``hull update web`` names the flag at once


def test_a_pin_in_another_repository_is_not_asked_before_the_redeploy_records_it(upd):
    repin(upd, "2", image="example.com/web2")
    assert "example.com/web:1" in recheck(upd)  # never web:2 or web2:2, which this image does not come from
    rec = upd.run()
    assert rec.status == "succeeded", rec.error
    assert pulls(upd) == [f"example.com/web@{NEW}"] and main_ref(upd)["tag"] == "1"
