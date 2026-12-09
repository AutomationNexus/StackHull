"""Test helper: make any read of a v1 state file raise, so a test can prove it is never opened."""

from __future__ import annotations

import builtins
import io
import os
from pathlib import Path


def forbid_state_file(monkeypatch, state_path) -> None:
    target = os.path.normcase(os.path.abspath(state_path))

    def hits(p):
        try:
            return os.path.normcase(os.path.abspath(os.fspath(p))) == target
        except TypeError:  # a file descriptor
            return False

    def wrap(real):
        def guarded(p, *a, **k):
            if hits(p):
                raise AssertionError("the v1 state file was opened")
            return real(p, *a, **k)

        return guarded

    def wrap_method(real):
        def guarded(self, *a, **k):
            if hits(self):
                raise AssertionError("the v1 state file was read")
            return real(self, *a, **k)

        return guarded

    for mod in (builtins, io, os):
        monkeypatch.setattr(mod, "open", wrap(mod.open))
    for name in ("read_text", "read_bytes", "open"):
        monkeypatch.setattr(Path, name, wrap_method(getattr(Path, name)))
