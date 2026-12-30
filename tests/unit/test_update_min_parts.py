"""``update.min_parts``: an app whose releases have three numbers and now and then a fourth keeps its updates.

Without the key a tag with fewer numbers than the running one is a moving tag, so from v3.3.3.1 no v3.3.4 is offered.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from stackhull.apps.manifest import ContainerSpec, UpdateSpec
from stackhull.apps.registry import Registry
from stackhull.docker.registry_client import TagList
from stackhull.lifecycle import records
from stackhull.updates import check, series
from stackhull.updates.versions import newest, parse

SERIES = r"^v\d+\.\d+\.\d+(\.\d+)?$"
KEYED = UpdateSpec(series=SERIES, min_parts=3, ceiling="3.3")
PLAIN = UpdateSpec(series=SERIES, ceiling="3.3")
RUNNING = "v3.3.3.1"
MONTHS = r"^\d+(\.\d+){1,2}$"  # calver reads two numbers as a version, semver never does


def version(tag):
    return parse(tag, "semver", SERIES)


def tags_of(found):
    return [v.tag for v in found]


def test_the_next_three_part_release_is_the_offer_and_the_one_above_the_ceiling_untested():
    tags = ["v3.3.1", RUNNING, "v3.3.4", "v3.4.0", "v4.0.0"]
    got = series.pick(tags, [RUNNING], KEYED)
    assert (got.tag, got.bump, got.untested_tag, got.untested_bump) == ("v3.3.4", "patch", "v4.0.0", "major")
    without = series.pick(tags, [RUNNING], PLAIN)
    assert (without.tag, without.untested_tag) == (None, None)


def test_an_older_release_is_never_offered():
    got = series.pick(["v3.3.3", "v3.3.1"], [RUNNING], KEYED)
    assert (got.tag, got.untested_tag, got.blocked) == (None, None, None)


def test_the_fourth_number_still_counts():
    assert series.pick(["v3.3.4", "v3.3.4.1"], [RUNNING], KEYED).tag == "v3.3.4.1"
    assert series.pick(["v3.3.4.1", "v3.3.4"], ["v3.3.4"], KEYED).tag == "v3.3.4.1"


def test_a_block_is_kept_with_the_key():
    spec = UpdateSpec(series=SERIES, min_parts=3, blocks=[{"from_below": "3.4.0", "reason": "new data format"}])
    got = series.pick(["v3.3.4", "v3.4.0"], [RUNNING], spec)
    assert (got.tag, got.blocked) == ("v3.3.4", "3.4.0+: new data format")


@pytest.mark.parametrize("running", ["2026.11.3", "2026.11"])
def test_a_tag_with_too_few_numbers_is_never_offered(running):
    tags = ["2026.12", "2027.1", "2026.12.1"]
    assert newest(tags, running, "calver", MONTHS, 3).tag == "2026.12.1"
    assert newest(["2026.12", "2027.1"], running, "calver", MONTHS, 3) is None


def test_the_running_digest_is_compared_with_three_part_releases_too():
    """``head_order``: a floating running tag is matched against the releases on both sides of a four-part pin."""
    tags = ["v3.3.1", RUNNING, "v3.3.4", "v3.3.4.1"]
    assert tags_of(series.head_order(tags, version(RUNNING), KEYED)) == ["v3.3.4.1", "v3.3.4", RUNNING, "v3.3.1"]
    assert tags_of(series.head_order(tags, version(RUNNING), PLAIN)) == ["v3.3.4.1", RUNNING]
    months = UpdateSpec(scheme="calver", series=MONTHS, min_parts=3)
    pin = parse("2026.11.3", "calver", MONTHS)
    assert tags_of(series.head_order(["2026.12", "2026.12.1"], pin, months)) == ["2026.12.1", pin.tag]


def test_the_track_of_a_floating_tag_reaches_three_part_releases():
    tags = ["v3.3.1", RUNNING, "v3.3.4", "v3.4.0"]
    got = series._track_pick(tags, version(RUNNING), version("v3.3.1"), KEYED)
    assert (got.tag, got.bump, got.untested_tag) == ("v3.3.4", "track", "v3.4.0")
    without = series._track_pick(tags, version(RUNNING), version("v3.3.1"), PLAIN)
    assert (without.tag, without.untested_tag) == (RUNNING, None)


@pytest.mark.parametrize("count", [0, 5])
def test_the_key_is_a_number_from_one_to_four(count):
    with pytest.raises(ValidationError, match="min_parts"):
        UpdateSpec(series=SERIES, min_parts=count)


@pytest.mark.parametrize(("tag", "count"), [("2026.12", 3), ("2026.12.1", 4), ("latest", 1)])
def test_a_pin_with_fewer_numbers_than_the_key_is_refused(tag, count):
    update = {"scheme": "calver", "series": r"^(latest|\d+(\.\d+){1,3})$", "min_parts": count}
    with pytest.raises(ValidationError, match=f"tag '{tag}' has fewer numbers than update.min_parts {count}"):
        ContainerSpec.model_validate({"image": "example.com/a", "tag": tag, "runs_as": "image", "update": update})


def test_the_bundled_snappymail_is_offered_the_release_after_its_four_part_pin():
    main = Registry.load().get("snappymail").all_containers["main"]
    assert main.update.min_parts == 3
    got = series.pick(["v3.3.3", RUNNING, "v3.3.4"], [RUNNING], main.update)
    assert got.tag == "v3.3.4"


def test_the_bundled_mycelium_is_offered_a_three_part_release_after_its_four_part_build():
    main = Registry.load().get("mycelium").all_containers["main"]
    assert main.update.min_parts == 3
    got = series.pick(["0.6.3", "0.6.3.5", "0.6.4"], ["0.6.3.5"], main.update)
    assert got.tag == "0.6.4"


def test_a_later_catalog_pin_is_offered_even_when_the_tag_list_is_cut_short():
    run = SimpleNamespace(listing=lambda _repo: TagList([RUNNING, "v3.3.1"], True))
    got = series.check_series(run, "example.com/a", [RUNNING], KEYED, pin="v3.3.4")
    assert (got.candidate.tag, got.candidate.bump) == ("v3.3.4", "patch")


@pytest.mark.parametrize("upd", [{"update": r"{series: '^\d+\.\d+\.\d+(\.\d+)?$', min_parts: 3, ceiling: '1.2'}",
                                  "tags": ["1.2.3", "1.2.3.400"]}], indirect=True)
def test_a_later_catalog_pin_reaches_an_install_on_a_four_part_release(upd):
    """The install moves to the four-part release, StackHull then pins the next three-part one: the schedule takes it."""
    four, three = "sha256:" + "22" * 32, "sha256:" + "33" * 32
    upd.reg.answers.update({"example.com/web:1.2.3.400": four, "example.com/web:1.2.4": three})

    def running():
        return records.active_deployment(upd.rt.db, "web").image_refs["main"]

    assert upd.run(manual=False, actor="scheduler").status == "succeeded"
    assert running()["tag"] == "1.2.3.400"
    app_yml = upd.apps / "web" / "app.yml"
    app_yml.write_text(app_yml.read_text(encoding="utf-8").replace('tag: "1.2.3"', 'tag: "1.2.4"', 1), encoding="utf-8")
    upd.rt.registry = Registry.load(upd.apps)
    upd.reg.tags["example.com/web"] = ["1.2.3", "1.2.3.400", "1.2.4"]
    check.check_app(upd.rt, "web", client=upd.reg)
    rec = upd.run(manual=False, actor="scheduler")
    assert rec.status == "succeeded", rec.error
    assert running() == {"repo": "example.com/web", "tag": "1.2.4", "digest": three}
