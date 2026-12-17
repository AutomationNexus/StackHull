"""The retired ``federation.logs`` kind: registered for leftover 1.x rows, never scheduled, does nothing."""

from __future__ import annotations

from stackhull.lifecycle import federation_logs as mod


class _Ctx:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def log(self, line: str) -> None:
        self.lines.append(line)


def test_a_leftover_row_finishes_without_doing_anything():
    ctx = _Ctx()
    assert mod.run(ctx, {}) is False
    assert ctx.lines and "retired" in ctx.lines[0]


def test_the_kind_has_no_schedule_any_more():
    assert not hasattr(mod, "register_schedule")
    assert not hasattr(mod, "_trigger")
