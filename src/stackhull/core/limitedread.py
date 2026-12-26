"""Reads of files an app can write: regular files only, no links, and never more than a limit.

StackHull reads files in the config folders of apps. An app can put a link, a pipe or a file of any size there, so
each read opens the file once, looks at the opened file and stops at a limit.
"""

from __future__ import annotations

import errno
import os
import shutil
import stat
from pathlib import Path

_FLAGS = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
          | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0))  # fmt: skip
_CHUNK = 1 << 20


class FileTooLarge(OSError):
    """The file is larger than the limit of this read."""


def _too_large(name: str, limit: int) -> FileTooLarge:
    shown = f"{limit >> 20} MiB" if limit >= 1 << 20 and limit % (1 << 20) == 0 else f"{limit} bytes"
    return FileTooLarge(f"{name} is larger than {shown}, the most StackHull reads of this file")


def open_regular(path: str | Path, dir_fd: int | None = None) -> int:
    """Open a regular file and return its descriptor; a link, a pipe or a folder is an ``OSError``."""
    if not hasattr(os, "O_NOFOLLOW") and os.path.islink(path):
        raise OSError(errno.ELOOP, "symbolic link")
    fd = os.open(path, _FLAGS, dir_fd=dir_fd)  # O_NONBLOCK: a pipe must not block the open
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError(errno.EINVAL, "not a regular file")
    return fd


def open_below(base: str | Path, rel: str) -> int:
    """Open the regular file ``base/rel`` as ``open_regular`` does; a linked folder below ``base`` is an ``OSError`` too.

    ``base`` itself is the operator's choice and may be a link; ``rel`` is a fixed path with ``/``.
    """
    *folders, name = rel.split("/")
    if os.open not in os.supports_dir_fd:  # not Linux: looked at first, then opened
        path = Path(base)
        for folder in folders:
            path = path / folder
            if path.is_symlink():
                raise OSError(errno.ELOOP, "symbolic link")
        return open_regular(path / name)
    at = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for folder in folders:
            inner = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=at)
            os.close(at)
            at = inner
        return open_regular(name, at)
    finally:
        os.close(at)


def read_fd(fd: int, limit: int, name: str) -> bytes:
    """Return all bytes of the opened regular file ``fd`` and close it; ``FileTooLarge`` above ``limit``."""
    with os.fdopen(fd, "rb") as f:
        if os.fstat(f.fileno()).st_size <= limit:
            data = f.read(limit + 1)  # one byte more: the file can grow after its size was read
            if len(data) <= limit:
                return data
    raise _too_large(name, limit)


def copy_fd(fd: int, dest: Path, limit: int, name: str) -> None:
    """Copy the opened regular file ``fd`` to ``dest`` in pieces and close it; ``FileTooLarge`` above ``limit``."""
    with os.fdopen(fd, "rb") as f, open(dest, "wb") as out:
        size = os.fstat(f.fileno()).st_size
        if size > limit:
            raise _too_large(name, limit)
        if size > shutil.disk_usage(dest.parent).free:
            raise OSError(errno.ENOSPC, f"not enough free space in {dest.parent} for a copy of {name}")
        left = limit
        while piece := f.read(_CHUNK):
            left -= len(piece)
            if left < 0:
                raise _too_large(name, limit)
            out.write(piece)


def read_regular(path: str | Path, limit: int) -> bytes:
    """Return the bytes of a regular file of at most ``limit`` bytes; anything else is an ``OSError``."""
    return read_fd(open_regular(path), limit, str(path))
