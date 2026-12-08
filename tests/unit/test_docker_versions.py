import pytest

from stackhull.docker.controller import DockerVersions
from stackhull.docker.versions import CHECK_KEY, check_versions, parse_version


def dv(engine, compose):
    return DockerVersions(engine=engine, compose=compose, api="1.50")


def test_check_key():
    assert CHECK_KEY == "docker.version"


def test_at_floor_ok():
    res = check_versions(dv("28.0.0", "2.33.0"))
    assert res.status == "ok" and res.message == "Docker Engine 28.0.0, Compose 2.33.0."


def test_old_engine_fails():
    res = check_versions(dv("27.5.1", "2.33.0"))
    assert res.status == "fail" and "below the supported minimum" in res.message


def test_old_compose_fails():
    assert check_versions(dv("28.0.0", "2.32.4")).status == "fail"


def test_missing_compose_fails():
    res = check_versions(dv("28.0.0", None))
    assert res.status == "fail" and "docker-compose-plugin" in res.message


def test_unparseable_warns():
    res = check_versions(dv("garbage", "2.33.0"))
    assert res.status == "warn" and "'garbage'" in res.message
    assert check_versions(dv("28.0.0", "nope")).status == "warn"


def test_known_old_beats_unparseable():
    assert check_versions(dv("27.0.0", "nope")).status == "fail"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("v2.33.1", (2, 33, 1)),
        ("28.1.1-ce", (28, 1, 1)),
        ("2.33.0-desktop.1", (2, 33, 0)),
        ("28.0.0+azure", (28, 0, 0)),
        ("28.1", (28, 1, 0)),
        ("garbage", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_version(raw, expected):
    assert parse_version(raw) == expected


def test_suffixed_versions_pass():
    assert check_versions(dv("28.1.1-ce", "v2.33.1")).status == "ok"
