"""The release steps that add Stalwart default-role permissions, and the marker text that records them."""

from __future__ import annotations

import pytest

from stackhull.links import stalwart_roles as roles


@pytest.mark.parametrize(
    ("text", "step"),
    [
        ("1.2", (1, 2, 0)),
        ("1.2\n", (1, 2, 0)),
        ("1.2.4", (1, 2, 4)),
        ("v1.2.4", (1, 2, 4)),
        (" v1.10.0 ", (1, 10, 0)),
        ("2", (2, 0, 0)),
    ],
)
def test_a_marker_or_tag_reads_as_three_numbers(text, step):
    assert roles.parse(text) == step


@pytest.mark.parametrize("text", [None, "", "  ", "latest", "1.2.x", "1.2.3.4000", "-1.2", "1..2", "v1.2.4-rc1", "١.٢"])
def test_a_text_that_is_not_a_release_does_not_parse(text):
    assert roles.parse(text) is None


@pytest.mark.parametrize(
    ("running", "step"),
    [
        ((1, 1, 1), None),
        ((1, 2, 0), (1, 2, 0)),
        ((1, 2, 3), (1, 2, 0)),
        ((1, 2, 4), (1, 2, 4)),
        ((1, 2, 9), (1, 2, 4)),
        ((1, 3, 0), (1, 3, 0)),
        ((1, 3, 2), (1, 3, 0)),
        (None, (1, 3, 0)),  # a tag that cannot be read is judged against the newest known step
    ],
)
def test_the_newest_step_a_release_needs(running, step):
    assert roles.required(running) == step


def test_the_first_step_keeps_the_text_an_older_stackhull_wrote():
    assert roles.text(roles.FIRST) == "1.2"
    assert roles.text((1, 2, 4)) == "1.2.4"
    assert roles.marker_for((1, 2, 3)) == "1.2"
    assert roles.marker_for((1, 2, 4)) == "1.2.4"
    assert roles.marker_for((1, 2, 7)) == "1.2.4"
    assert roles.marker_for((1, 3, 2)) == "1.3.0"
    assert roles.marker_for(None) is None  # an unreadable tag is never recorded as the newest step
    assert roles.marker_for((1, 1, 1)) == "1.2"  # nothing is due below 1.2: the marker still names the first step


@pytest.mark.parametrize(
    ("marker", "running", "current"),
    [
        ("1.2", (1, 2, 3), True),
        ("1.2", (1, 2, 4), False),  # the step ran for 1.2.0: 1.2.4 added permissions after it
        ("1.2", None, False),
        ("1.2.4", (1, 2, 4), True),
        ("1.2.4", (1, 2, 5), True),
        ("1.2.4", (1, 2, 3), True),  # a rolled-back host is not behind
        ("v1.2.4", (1, 3, 0), False),  # 1.3.0 added permissions after it
        ("1.2", (1, 3, 2), False),
        ("1.3.0", (1, 3, 2), True),
        ("1.1", (1, 2, 0), False),
        ("garbage", (1, 2, 3), False),
        ("", (1, 2, 3), False),
        (None, (1, 2, 3), False),
        (None, (1, 1, 1), False),  # below 1.2 a missing marker still reads as not recorded
    ],
)
def test_a_marker_is_current_when_it_names_the_newest_step_the_release_needs(marker, running, current):
    assert roles.is_current(marker, running) is current


def test_the_steps_are_ordered_and_start_at_the_release_that_added_the_role_step():
    assert list(roles.STEPS) == sorted(roles.STEPS) and roles.FIRST == roles.STEPS[0] == (1, 2, 0)
