"""run_oneshot pulls a missing digest-pinned image itself (needs a real Docker daemon)."""

import subprocess

import pytest

from stackhull.docker.controller import Docker

pytestmark = pytest.mark.docker


def test_run_oneshot_pulls_an_absent_image(busybox):
    docker = Docker()
    binary = docker._bin()
    rm = subprocess.run(
        [binary, "image", "rm", busybox], capture_output=True, text=True, check=False
    )
    if rm.returncode != 0 and "no such image" not in rm.stderr.lower():
        pytest.fail(f"could not remove the test image: {rm.stderr.strip()}")
    assert docker.run_oneshot(busybox, ["true"]).exit_code == 0
    inspect = subprocess.run([binary, "image", "inspect", busybox], capture_output=True)
    assert inspect.returncode == 0
