"""The unattended daemon watch: the scheduled check raises the notification with no panel open."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from stackhull import notify
from stackhull.core.scheduler import Interval
from stackhull.docker.controller import DockerUnavailable
from stackhull.lifecycle import docker_watch


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    docker_watch.reset()
    yield
    docker_watch.reset()


def recorder(monkeypatch):
    seen: list[tuple[str, dict]] = []
    monkeypatch.setattr(notify, "SINKS", [lambda event, data: seen.append((event, dict(data)))])
    return seen


def test_the_scheduled_check_alone_raises_the_notification(life, monkeypatch):
    """No attention build and no API request: the tick is the whole path, as on an unopened panel."""
    seen = recorder(monkeypatch)
    rt = life.build(a={"port": 1})
    rt.docker.fail_next("list_containers", DockerUnavailable("The Docker daemon is not reachable."))

    docker_watch.tick(rt)

    assert [event for event, _ in seen] == ["docker_unreachable"]
    assert seen[0][1] == {"state": "unreachable", "episode": 1}
    assert docker_watch.down() and docker_watch.severity() == "warning"


def test_three_unattended_failures_turn_it_critical_and_notify_once(life, monkeypatch):
    seen = recorder(monkeypatch)
    rt = life.build(a={"port": 1})
    for _ in range(3):
        rt.docker.fail_next("list_containers", DockerUnavailable("The Docker daemon is not reachable."))
        docker_watch.tick(rt)

    assert docker_watch.severity() == "critical"
    assert len(seen) == 1  # the episode opened once; its escalation is not a second message


def test_a_reachable_check_ends_the_episode_and_the_next_loss_notifies_again(life, monkeypatch):
    seen = recorder(monkeypatch)
    rt = life.build(a={"port": 1})
    rt.docker.fail_next("list_containers", DockerUnavailable("The Docker daemon is not reachable."))
    docker_watch.tick(rt)

    docker_watch.tick(rt)
    assert not docker_watch.down()

    rt.docker.fail_next("list_containers", DockerUnavailable("The Docker daemon is not reachable."))
    docker_watch.tick(rt)
    assert [data["episode"] for _, data in seen] == [1, 2]


def test_a_check_that_fails_another_way_leaves_the_state_alone(life, monkeypatch):
    seen = recorder(monkeypatch)
    rt = life.build(a={"port": 1})
    rt.docker.fail_next("list_containers", RuntimeError("boom"))

    docker_watch.tick(rt)

    assert not docker_watch.down() and seen == []


def test_the_check_is_scheduled_every_minute():
    seen = []
    docker_watch.register_schedule(
        SimpleNamespace(register=lambda name, trigger, action: seen.append((name, trigger, action)))
    )
    assert seen == [("docker.watch", Interval(60), docker_watch.tick)]


def test_the_lifespan_starts_the_daemon_watch():
    from stackhull.api.lifespan import SCHEDULES

    assert SCHEDULES.count(docker_watch.register_schedule) == 1
