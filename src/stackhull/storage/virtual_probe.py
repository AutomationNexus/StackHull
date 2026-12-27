"""One bounded look at a streaming (FUSE) mount that may be dead.

A system call on a dead mount fails with ``ENOTCONN``, or never returns, and a process that waits in the kernel for the
filesystem's answer may not even die from a kill. So the look runs in a child process, never in a thread: a stuck
thread could not be ended, and would keep StackHull itself from stopping. The child first takes a file lock. A stuck
child keeps it until the kernel lets go of it, so a later look, from the service or from a ``hull`` command, finds the
lock taken and ends: there is never more than one child on a mount.

The child lists the folder up to its first entry. It opens no file: that would count as streaming.
"""

from __future__ import annotations

import errno
import os
import subprocess  # nosec B404
import sys

LIMIT_S = 5.0
_LOCK_WAIT_S = 2.0  # an ordinary look by someone else is done by then
_KILL_WAIT_S = 1.0
_BUSY, _NO_LOCK = 200, 201  # exit codes above every errno
_SCRIPT = f"""\
import fcntl, os, sys, time
try:
    fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
except OSError:
    sys.exit({_NO_LOCK})
end = time.monotonic() + {_LOCK_WAIT_S}
while True:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        break
    except BlockingIOError:
        if time.monotonic() > end:
            sys.exit({_BUSY})
        time.sleep(0.05)
try:
    with os.scandir(sys.argv[2]) as entries:
        next(entries, None)
except OSError as exc:
    sys.exit(exc.errno or 5)
"""


def problem(path: str, lock: str) -> str | None:
    """Say why the folder ``path`` cannot be read, or ``None`` when it can; back after ``LIMIT_S`` (plus the kill).

    ``lock`` is the lock file of this mount.
    """
    try:
        child = subprocess.Popen([sys.executable, "-I", "-S", "-c", _SCRIPT, lock, path], cwd=os.path.abspath(os.sep),  # noqa: S603 # nosec B603
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
    except OSError as exc:
        return f"it could not be checked ({_name(exc.errno)})"
    try:
        code = child.wait(LIMIT_S)
    except subprocess.TimeoutExpired:
        child.kill()
        try:
            child.wait(_KILL_WAIT_S)
        except subprocess.TimeoutExpired:  # stuck in the kernel: it ends with the mount; Popen reaps it later
            pass
        return f"it did not answer within {LIMIT_S:.0f} seconds"
    if code == 0:
        return None
    if code == _BUSY:
        return "an earlier check still waits for its answer"
    if code == _NO_LOCK or code < 0:
        return "it could not be checked"
    if code == errno.ENOTCONN:
        return "the process that streams into it is gone (ENOTCONN)"
    return f"it cannot be read ({_name(code)})"


def _name(code: int | None) -> str:
    return errno.errorcode.get(code or 0, "unknown error")
