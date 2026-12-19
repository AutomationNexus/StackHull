import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from stackhull.core import locks
from stackhull.core.locks import LockBusy, LockOrderError, acquire

SRC = str(Path(locks.__file__).resolve().parents[2])


def test_canonical_order(state_dir, monkeypatch):
    taken = []
    real = locks._take

    def spy(path, name, deadline, owner):
        taken.append(name)
        return real(path, name, deadline, owner)

    monkeypatch.setattr(locks, "_take", spy)
    with acquire("app:zeta", "edge", "packs", "app:alpha", "cert:default", "network", "setup", timeout=1):
        pass
    assert taken == ["setup", "network", "cert:default", "edge", "packs", "app:alpha", "app:zeta"]


def test_packs_is_taken_before_the_app_locks_and_never_inside_them(state_dir):
    with acquire("packs", timeout=1):
        with acquire("app:a", "app:b", timeout=1):  # an in-place pack upgrade waits for its apps' jobs
            pass
    with acquire("app:a", timeout=1):
        with pytest.raises(LockOrderError):
            with acquire("packs", timeout=1):
                pass


def test_lock_file_name_and_owner_diagnostics(state_dir):
    with acquire("app:radarr", timeout=1, owner="test"):
        f = state_dir.locks / "app-radarr.lock"
        assert f.exists()
        if os.name == "posix":  # Windows byte-range locks block reads of the file
            assert b"test" in f.read_bytes()


def test_contention_times_out(state_dir):
    held, release, outcome = threading.Event(), threading.Event(), {}

    def holder():
        with acquire("edge", timeout=1):
            held.set()
            release.wait(5)

    t = threading.Thread(target=holder)
    t.start()
    assert held.wait(2)
    start = time.monotonic()
    with pytest.raises(LockBusy) as e:
        with acquire("network", "edge", timeout=0.3):
            outcome["got"] = True
    assert time.monotonic() - start < 0.8
    assert e.value.name == "edge" and "got" not in outcome
    release.set()
    t.join()
    with acquire("network", "edge", timeout=1):  # network was released on timeout
        pass


def test_order_violation_raises(state_dir):
    with acquire("edge", timeout=1):
        with pytest.raises(LockOrderError):
            with acquire("network", timeout=1):
                pass
        with pytest.raises(LockOrderError):
            with acquire("edge", timeout=1):
                pass
        with acquire("app:a", timeout=1):  # later in the order is fine
            with pytest.raises(LockOrderError):
                with acquire("app:a", timeout=1):
                    pass
    with acquire("network", timeout=1):  # the held set was cleaned up
        pass


def test_duplicate_and_invalid_names(state_dir):
    with pytest.raises(LockOrderError):
        with acquire("edge", "edge", timeout=1):
            pass
    for name in ("bogus", "cert:", "cert:../x"):
        with pytest.raises(ValueError):
            with acquire(name, timeout=1):
                pass


def test_a_cert_lock_is_taken_before_edge_and_never_inside_it(state_dir):
    with acquire("cert:default", timeout=1):
        with acquire("edge", "app:traefik", timeout=1):  # cert.issue's step 1 and step 4
            pass
    with acquire("edge", timeout=1):
        with pytest.raises(LockOrderError):
            with acquire("cert:default", timeout=1):
                pass


_CHILD = (
    "import time;from stackhull.core.locks import acquire;"
    "c=acquire('app:x',timeout=2);c.__enter__();print('held',flush=True);time.sleep(60)"
)


def test_lock_released_when_process_dies(state_dir):
    env = {**os.environ, "PYTHONPATH": SRC}
    child = subprocess.Popen(  # noqa: S603  # nosec B603 - fixed argv, test only
        [sys.executable, "-c", _CHILD], stdout=subprocess.PIPE, env=env, text=True
    )
    try:
        assert child.stdout.readline().strip() == "held"
        with pytest.raises(LockBusy):
            with acquire("app:x", timeout=0.2):
                pass
    finally:
        child.kill()
        child.wait()
    with acquire("app:x", timeout=2):
        pass


def test_the_secrets_lock_comes_after_every_app_lock(state_dir):
    with acquire("secrets:a", timeout=1):
        with pytest.raises(LockOrderError):
            with acquire("app:x", timeout=1):
                pass
    with acquire("app:b", timeout=1):
        with acquire("secrets:a", timeout=1):
            assert locks.held() == ("app:b", "secrets:a")
