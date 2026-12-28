"""The gate before StackHull starts a title: closed at 40 an hour, after a rate limit, and whenever something is not known."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from stackhull.core import locks
from stackhull.lifecycle import add_budget


@pytest.fixture
def host(tmp_path, monkeypatch):
    env = SimpleNamespace(paths=SimpleNamespace(root=tmp_path, locks=tmp_path / "locks"), now=1_800_000_000.0)
    monkeypatch.setattr(add_budget, "_now", lambda: env.now)
    env.record = tmp_path / add_budget.STATE
    return env


def ask(host, adds, answer):
    """One run that asks for one title."""
    with add_budget.turn(host.paths, "test") as budget:
        return budget.ask(adds, lambda: answer)


def test_the_limit_is_40_and_below_torbox():
    assert add_budget.LIMIT == 40


@pytest.mark.parametrize(("count", "adds", "allowed"), [(0, 40, True), (39, 1, True), (40, 1, False), (31, 10, False), (0, 41, False)])
def test_a_title_starts_only_when_all_its_adds_still_fit(host, count, adds, allowed):
    assert (ask(host, adds, {"count": count}) == "") is allowed


@pytest.mark.parametrize("answer", [None, [], {}, "12", {"count": None}, {"count": "3"}, {"count": True}, {"count": -1}, {"count": 3.0}])
def test_a_count_that_is_not_plain_starts_nothing(host, answer):
    assert "did not say" in ask(host, 1, answer)


def test_an_unreadable_count_starts_nothing(host):
    def broken():
        raise OSError("no answer")

    with add_budget.turn(host.paths, "test") as budget:
        assert "did not say" in budget.ask(1, broken)


@pytest.mark.parametrize("adds", [0, -3, None, "2", True])
def test_a_title_of_unknown_size_is_not_started(host, adds):
    assert "not known" in ask(host, adds, {"count": 0})


def test_what_was_started_counts_for_an_hour_also_after_a_restart(host):
    assert ask(host, 30, {"count": 0}) == ""
    assert "30 more" in ask(host, 11, {"count": 0})  # another run, so read from the disk
    assert ask(host, 10, {"count": 0}) == ""
    host.now += 3601
    assert ask(host, 40, {"count": 0}) == ""


def test_a_pause_survives_a_restart_and_ends_after_an_hour(host):
    with add_budget.turn(host.paths, "test") as budget:
        budget.pause("a 429")
    asked = []
    host.now += 3540
    with add_budget.turn(host.paths, "test") as budget:
        assert "paused for 1 more minutes: a 429" in budget.ask(1, lambda: asked.append(1) or {"count": 0})
    assert asked == [] and add_budget.paused(host.paths) == "a 429"
    host.now += 61
    assert ask(host, 1, {"count": 0}) == "" and add_budget.paused(host.paths) == ""


def test_a_rate_limit_seen_while_the_count_is_read_closes_the_gate(host):
    with add_budget.turn(host.paths, "test") as budget:
        assert "paused" in budget.ask(1, lambda: budget.pause("a 429") or {"count": 0})


@pytest.mark.parametrize("damaged", [b"", b"[]", b"{}", b'{"taken": [[1]], "until": 0, "why": ""}', b"\xff\xfe",
                                     b'{"taken": [[NaN, 1]], "until": 0, "why": ""}', b'{"taken": [], "until": Infinity, "why": ""}'])  # fmt: skip
def test_a_damaged_record_pauses_for_an_hour(host, damaged):
    host.record.write_bytes(damaged)
    assert "damaged" in ask(host, 1, {"count": 0})
    host.now += 3601
    assert ask(host, 1, {"count": 0}) == ""


def test_a_clock_that_was_set_back_does_not_close_the_gate_for_long(host):
    host.record.write_text(json.dumps({"taken": [], "until": host.now + 10**7, "why": "x"}), "utf-8")
    assert "paused for 60" in ask(host, 1, {"count": 0})


def test_only_one_run_holds_the_gate(host):
    with add_budget.turn(host.paths, "first"):
        with pytest.raises(locks.LockBusy), add_budget.turn(host.paths, "second"):
            pytest.fail("two runs at once")
    assert ask(host, 1, {"count": 0}) == ""


def test_a_run_that_is_over_starts_nothing_more(host):
    with add_budget.turn(host.paths, "test") as budget:
        pass
    assert budget.ask(1, lambda: {"count": 0}) == "this run is over"


def test_a_pause_without_the_gate_stops_the_run_that_holds_it(host):
    with add_budget.turn(host.paths, "first") as budget:
        assert budget.ask(1, lambda: {"count": 0}) == ""
        add_budget.pause(host.paths, "a 429")
        assert "a 429" in budget.ask(1, lambda: {"count": 0}) and add_budget.paused(host.paths) == "a 429"
    assert "a 429" in ask(host, 1, {"count": 0})  # and the next one
    host.now += 3601
    assert ask(host, 1, {"count": 0}) == "" and add_budget.paused(host.paths) == ""


def test_a_damaged_note_of_a_pause_closes_the_gate_for_an_hour(host):
    (host.paths.root / add_budget.NOTE).write_bytes(b"{}")
    assert "damaged" in ask(host, 1, {"count": 0})
    host.now += 3601
    assert ask(host, 1, {"count": 0}) == ""
