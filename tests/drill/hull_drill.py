"""Part of the drill's two wheels only: stop the finisher at a chosen step, and break the newer version on request.

A ``.pth`` file imports it at every start of the installed Python. It does nothing without its files in ``/run/hull-drill``:

- ``cut``: ``<step>:<n> <mode>``. After the ``n``-th ``<step>`` the finisher dies (``KILL``, ``TERM``: the file is removed
  first, so the next run goes on; ``ALWAYS``: it is kept) or stands still (``HOLD``) with the file ``at`` as the sign.
- ``broken``: the newer version's service ends at once.
"""

import os
import signal
import sys
import time

RUN = "/run/hull-drill"
SEEN = {}


def point(name):
    SEEN[name] = SEEN.get(name, 0) + 1
    try:
        with open(f"{RUN}/cut", encoding="utf-8") as fh:
            where, mode = fh.read().split()
    except OSError:
        return
    if where != f"{name}:{SEEN[name]}":
        return
    if mode != "ALWAYS":
        os.unlink(f"{RUN}/cut")
    with open(f"{RUN}/at", "w", encoding="utf-8") as fh:
        fh.write(where)
    if mode == "HOLD":
        while True:
            time.sleep(60)
    os.kill(os.getpid(), signal.SIGTERM if mode == "TERM" else signal.SIGKILL)
    time.sleep(60)


def after(owner, attr, name=None, when=lambda k: True):
    real = getattr(owner, attr)

    def call(*a, **k):
        out = real(*a, **k)
        if when(k):
            point(name or attr)
        return out

    setattr(owner, attr, call)


def arm():
    argv = getattr(sys, "orig_argv", [])
    if "serve" in argv and os.path.realpath(sys.prefix).endswith("drill.2") and os.path.exists(f"{RUN}/broken"):
        os._exit(1)
    if "_selfupdate-finish" in argv and os.path.isdir(RUN):
        from stackhull.core.systemd import Systemd
        from stackhull.updates import selfupdate

        for attr in ("_save", "save_rollback"):
            after(selfupdate, attr, "running", lambda k: k.get("state") == "running")
        for attr in ("copy_live_db", "_restore_db", "_swap"):
            after(selfupdate, attr)
        for attr in ("stop", "start"):
            after(Systemd, attr)


arm()
