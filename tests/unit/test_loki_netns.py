"""Loki's login gateway follows Loki into its new network namespace after Loki restarts alone."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from stackhull.docker.controller import MANAGED_LABEL
from stackhull.docker.fake import FakeDocker
from stackhull.observe import loki_netns


@pytest.fixture
def rt(state_dir):
    docker = FakeDocker()
    for name in (loki_netns.MAIN, loki_netns.GATEWAY):
        docker.add_container(name, project="hull-loki", labels={MANAGED_LABEL: "true"})
    docker.containers[loki_netns.MAIN].started_at = "2020-01-02T10:00:00.5Z"
    docker.containers[loki_netns.GATEWAY].started_at = "2020-01-02T10:00:00.123456789Z"
    return SimpleNamespace(docker=docker, paths=state_dir)


def _restarts(rt):
    return [c for c in rt.docker.calls if c.method == "restart_container"]


def test_a_gateway_started_after_loki_is_left_alone(rt):
    rt.docker.containers[loki_netns.GATEWAY].started_at = "2020-01-02T10:00:01Z"
    assert not loki_netns.repair(rt) and not _restarts(rt)


def test_a_loki_that_restarted_alone_gets_its_gateway_restarted(rt):
    # .5 s is later than .123456789 s: the fraction is compared as a number, not as text
    assert loki_netns.repair(rt)
    assert [c.args["name"] for c in _restarts(rt)] == [loki_netns.GATEWAY]
    assert not loki_netns.repair(rt)  # now the gateway is the younger one


def test_a_gateway_that_joined_a_recreated_loki_is_restarted(rt):
    rt.docker.containers[loki_netns.GATEWAY].started_at = "2020-01-02T10:00:01Z"
    rt.docker.containers[loki_netns.GATEWAY].joins = "0123deadbeef"  # an id that is not today's Loki
    assert loki_netns.repair(rt)


def test_a_stopped_loki_or_a_missing_gateway_is_not_touched(rt):
    rt.docker.containers[loki_netns.MAIN].status = "exited"
    assert not loki_netns.repair(rt)
    del rt.docker.containers[loki_netns.GATEWAY]
    rt.docker.containers[loki_netns.MAIN].status = "running"
    assert not loki_netns.repair(rt) and not _restarts(rt)
