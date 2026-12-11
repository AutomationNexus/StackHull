"""Changing ``edge.domain`` queues an ``edge.apply``, clearing it included, so the old routes are taken down."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from stackhull.lifecycle import edge


class Runner:
    accepting = True

    def __init__(self):
        self.submitted = []

    def submit(self, kind, params, *, actor):
        self.submitted.append((kind, params, actor))


def _rt(domain):
    return SimpleNamespace(runner=Runner(), settings=SimpleNamespace(edge=SimpleNamespace(domain=domain)))


def test_clearing_the_domain_queues_an_apply_that_takes_the_routes_down():
    rt = _rt("")  # the listener runs after the store saved the cleared value
    edge._on_settings(rt)("edge", ["domain"], "operator")
    assert rt.runner.submitted == [("edge.apply", {}, "system")]  # no links sync: there is no host to point at


def test_setting_the_domain_still_queues_an_apply_with_a_links_sync():
    rt = _rt("example.com")
    edge._on_settings(rt)("edge", ["domain"], "operator")
    assert rt.runner.submitted == [("edge.apply", {"links": True}, "system")]


@pytest.mark.parametrize(("group", "changed"), [("edge", ["acme_email"]), ("network", ["ipv6"])])
def test_other_changes_without_a_domain_queue_nothing(group, changed):
    rt = _rt("")
    edge._on_settings(rt)(group, changed, "operator")
    assert rt.runner.submitted == []


def test_an_install_without_a_domain_queues_nothing():
    rt = _rt("")
    edge.trigger_apply(rt)
    assert rt.runner.submitted == []
