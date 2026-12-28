"""One bounded look at a streaming (FUSE) mount that may be dead.

A system call on a dead mount fails with ``ENOTCONN``, or never returns, and a process that waits in the kernel for the
filesystem's answer may not even die from a kill. So the look runs in a child process, never in a thread: a stuck
thread could not be ended, and would keep StackHull itself from stopping. The child first takes a file lock. A stuck
child keeps it until the kernel lets go of it, so a later look, from the service or from a ``hull`` command, finds the
lock taken and ends: there is never more than one child per question on a mount.

The child lists the folder up to its first entry. It opens no file: that would count as streaming. The virtual library
asks longer questions the same way: what is in the release folders of the mount (``listing``), which folders a share has
(``folders``), and which local files can be read (``existing``; a network share can hang just as well). Only that last one
opens files, and never one in the virtual folder.
"""

from __future__ import annotations

import errno
import json
import os
import subprocess  # nosec B404
import sys
from collections.abc import Iterable
from typing import Any, NamedTuple

LIMIT_S = 5.0
LONG_LIMIT_S = 90.0  # a listing of every release folder
_LOCK_WAIT_S = 2.0  # an ordinary look by someone else is done by then
_KILL_WAIT_S = 1.0
_BUSY, _NO_LOCK = 200, 201  # exit codes above every errno
_CRASH = 1  # Python's own for an error nobody caught; as an errno (EPERM) no folder answers with it
_LOCKED = f"""\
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
"""
_SCRIPT = f"""\
{_LOCKED}
try:
    with os.scandir(sys.argv[2]) as entries:
        next(entries, None)
except OSError as exc:
    sys.exit(exc.errno or 5)
"""
# a release folder may be asked for by its name without the " (2)" the mount gave it
_LISTING = f"""\
{_LOCKED}
import json, re
want = set(json.load(sys.stdin))
out = {{}}
try:
    with os.scandir(sys.argv[2]) as entries:
        names = [e.name for e in entries]
    for name in names:
        copy = re.fullmatch(r"(.+) \\([0-9]+\\)", name, re.DOTALL)
        if name not in want and not (copy and copy[1] in want):
            continue
        try:
            with os.scandir(os.path.join(sys.argv[2], name)) as entries:
                out[name] = {{e.name: e.stat(follow_symlinks=False).st_size for e in entries
                             if e.is_file(follow_symlinks=False)}}
        except (FileNotFoundError, NotADirectoryError):
            continue
except OSError as exc:
    sys.exit(exc.errno or 5)
json.dump([len(names), out], sys.stdout)
"""
# It lists only folders that hold folders: Mycelium asks TorBox for the size of every file that is listed.
_FOLDERS = f"""\
{_LOCKED}
import json
tops, want = json.load(sys.stdin)
out, count = [], 0
def names(path):
    try:
        with os.scandir(os.path.join(sys.argv[2], path)) as entries:
            return {{e.name for e in entries}}
    except (FileNotFoundError, NotADirectoryError):
        return set()
try:
    with os.scandir(sys.argv[2]) as entries:
        next(entries, None)
    have = {{top: names(top) for top in tops}}
    count = sum(map(len, have.values()))
    for folder in want:
        parent, _, name = folder.rpartition("/")
        top, _, inner = parent.partition("/")
        if inner and inner not in have.get(top, ()):
            continue
        if parent not in have:
            have[parent] = names(parent)
        if name in have[parent]:
            out.append(folder)
except OSError as exc:
    sys.exit(exc.errno or 5)
json.dump([count, out], sys.stdout)
"""
# "yes": the file is there and its first bytes can be read. "no": its name is gone, or it is empty. Anything else is
# "unknown": a file that can't be read, a link whose target is away, a link into the virtual folder. A folder that is
# missing, unreadable or empty may be a disk that is not mounted, so it is reported as away; not so an empty one on the disk
# of a media root that does hold something.
_EXISTING = f"""\
{_LOCKED}
import json, stat
virtual, root, ask = sys.argv[2], sys.argv[3], json.load(sys.stdin)
def look(path):
    try:
        real = os.path.realpath(path)
        if real == virtual or real.startswith(virtual + "/"):
            return "unknown"
        st = os.stat(path)
        if not stat.S_ISREG(st.st_mode):
            return "unknown"
        if not st.st_size:
            return "no"
        fd = os.open(real, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            return "yes" if os.read(fd, 16) else "unknown"
        finally:
            os.close(fd)
    except (FileNotFoundError, NotADirectoryError):
        return "unknown" if os.path.islink(path) else "no"
    except OSError:
        pass
    return "unknown"
def there(path, disk):
    try:
        with os.scandir(path) as entries:
            return next(entries, None) is not None or os.stat(path).st_dev == disk
    except OSError:
        return False
disk = os.stat(root).st_dev if there(root, None) else None
away = [p for p in sorted({{root, *ask["folders"]}}) if not there(p, disk)]
json.dump([{{p: look(p) for p in ask["files"]}}, away], sys.stdout)
"""


class ProbeError(OSError):
    """The question got no complete answer; the text says why."""


class Look(NamedTuple):
    """What one look at a folder found.

    ``why`` is ``None`` when the folder can be read. ``dead`` is true only when the folder itself gave an error or no
    answer. A reason without it means that nothing was learned: the look could not start, was ended by somebody else, or
    an earlier one still waits, perhaps on a mount that is long gone from the folder.
    """

    why: str | None = None
    dead: bool = False


def problem(path: str, lock: str) -> str | None:
    """Say why the folder ``path`` cannot be read or checked, or ``None`` when it can be read (see ``look``)."""
    return look(path, lock).why


def look(path: str, lock: str) -> Look:
    """Look at the folder ``path`` once; back after ``LIMIT_S`` (plus the kill). ``lock`` is this mount's lock file."""
    try:
        child = subprocess.Popen([sys.executable, "-I", "-S", "-c", _SCRIPT, lock, path], cwd=os.path.abspath(os.sep),  # noqa: S603 # nosec B603
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
    except OSError as exc:
        return Look(f"it could not be checked ({_name(exc.errno)})")
    try:
        code = child.wait(LIMIT_S)
    except subprocess.TimeoutExpired:
        child.kill()
        try:
            child.wait(_KILL_WAIT_S)
        except subprocess.TimeoutExpired:  # stuck in the kernel: it ends with the mount; Popen reaps it later
            pass
        return Look(f"it did not answer within {LIMIT_S:.0f} seconds", dead=True)
    return Look(_why(code), dead=code > 0 and code not in (_CRASH, _BUSY, _NO_LOCK))


def listing(path: str, names: Iterable[str], lock: str) -> tuple[int, dict[str, dict[str, int]]]:
    """Return how many entries the folder has, and ``{folder: {file: size}}`` for the wanted ones among them.

    Raises
    ------
    ProbeError
        It could not be listed completely within ``LONG_LIMIT_S``.
    """
    count, folders = _ask(_LISTING, [lock, path], sorted(names))
    return count, folders


def folders(path: str, tops: Iterable[str], names: Iterable[str], lock: str) -> tuple[int, set[str]]:
    """Return how many entries the folders ``tops`` have, and which of ``names`` (``top/.../name``) are there.

    No folder in ``names`` is opened, so no file is listed.

    Raises
    ------
    ProbeError
        It could not be listed completely within ``LONG_LIMIT_S``.
    """
    count, found = _ask(_FOLDERS, [lock, path], [sorted(tops), sorted(names)])
    return count, set(found)


def existing(files: Iterable[str], folders: Iterable[str], root: str, virtual_root: str, lock: str) -> (
        tuple[dict[str, str], set[str]]):  # fmt: skip
    """Return ``{file: "yes" | "no" | "unknown"}``, and those of ``root`` and ``folders`` that may not be mounted.

    That is a folder that is missing or unreadable, and an empty one unless it is on the disk of ``root`` and ``root``
    holds something: then its last file was simply deleted.

    Raises
    ------
    ProbeError
        There was no answer within ``LONG_LIMIT_S``.
    """
    state, away = _ask(_EXISTING, [lock, virtual_root, root], {"files": sorted(files), "folders": sorted(folders)})
    return state, set(away)


def _ask(script: str, args: list[str], question: Any) -> Any:
    try:
        child = subprocess.Popen([sys.executable, "-I", "-S", "-c", script, *args], cwd=os.path.abspath(os.sep),  # noqa: S603 # nosec B603
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)  # fmt: skip
    except OSError as exc:
        raise ProbeError(f"it could not be checked ({_name(exc.errno)})") from None
    try:
        out, _ = child.communicate(json.dumps(question).encode(), LONG_LIMIT_S)
    except subprocess.TimeoutExpired:
        child.kill()
        try:
            child.wait(_KILL_WAIT_S)
        except subprocess.TimeoutExpired:  # as in ``problem``
            pass
        for pipe in (child.stdin, child.stdout):
            try:
                pipe.close()
            except OSError:  # unsent input has nobody to go to
                pass
        raise ProbeError(f"it did not answer within {LONG_LIMIT_S:.0f} seconds") from None
    if why := _why(child.returncode):
        raise ProbeError(why)
    try:
        return json.loads(out)
    except ValueError:
        raise ProbeError("its answer was cut off") from None


def _why(code: int) -> str | None:
    if code == 0:
        return None
    if code == _BUSY:
        return "an earlier check still waits for its answer"
    if code in (_NO_LOCK, _CRASH) or code < 0:
        return "it could not be checked"
    if code == errno.ENOTCONN:
        return "the process that streams into it is gone (ENOTCONN)"
    return f"it cannot be read ({_name(code)})"


def _name(code: int | None) -> str:
    return errno.errorcode.get(code or 0, "unknown error")
