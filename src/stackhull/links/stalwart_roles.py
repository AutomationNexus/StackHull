"""Which Stalwart releases add default-role permissions, and the marker that says the step ran for them.

Notes
-----
Stalwart adds permissions to its default roles only through one start with ``STALWART_UPDATE_ROLE_PERMISSIONS`` set.
StackHull runs that start once per release that adds permissions and records it in a marker file in the config mount
(``cs-role-permissions``). The marker holds the release the step last ran for, so a later release that adds permissions
makes the step due again, and the doctor can tell a marker that is merely present from one that is current.

``STEPS`` lists those releases, oldest first: 1.2.0 added the mail-rule, Exchange and calendar permissions, 1.2.4 added
the Administrator role's branding and messaging-gateway permissions, 1.3.0 added the booking-page, meeting-poll and
video-provider permissions. Append a release here when it adds permissions.
A marker written by an older StackHull holds ``1.2`` and reads as the 1.2.0 step.

The module is pure (no I/O) and importable from a hook (``stackhull.links.*``) and from the doctor check.
"""

from __future__ import annotations

Step = tuple[int, int, int]

STEPS: tuple[Step, ...] = ((1, 2, 0), (1, 2, 4), (1, 3, 0))
FIRST: Step = STEPS[0]  # below this release there is no role step at all


def parse(text: str | None) -> Step | None:
    """Return ``(major, minor, patch)`` of a release tag or marker (``1.2``, ``1.2.4``, ``v1.2.4``), else ``None``."""
    parts = str(text or "").strip().lstrip("v").split(".")
    if not 1 <= len(parts) <= 3 or not all(p.isascii() and p.isdigit() for p in parts):
        return None
    major, minor, patch = (int(p) for p in (parts + ["0", "0"])[:3])
    return major, minor, patch


def required(running: Step | None) -> Step | None:
    """Return the newest step ``running`` needs (``None`` below the first one).

    A release that cannot be read counts as the newest, like a tag that is too new to know: the step is then judged
    against the latest known one.
    """
    if running is None:
        return STEPS[-1]
    due = [s for s in STEPS if s <= running]
    return due[-1] if due else None


def text(step: Step) -> str:
    """Return the marker text of ``step`` (``1.2`` for the first step, so an older StackHull reads it unchanged)."""
    return "1.2" if step == FIRST else ".".join(str(x) for x in step)


def marker_for(running: Step | None) -> str | None:
    """Return the marker text to record after the step ran on ``running`` (``None`` when its release is unreadable).

    A tag that cannot be read is never recorded: a forward marker would claim a step that never ran, so the caller
    leaves the marker absent and the step runs again on the next deploy that reports its tag.
    """
    if running is None:
        return None
    return text(required(running) or FIRST)


def is_current(marker: str | None, running: Step | None) -> bool:
    """Say whether ``marker`` records the step for the newest release ``running`` needs."""
    have = parse(marker)
    return have is not None and have >= (required(running) or FIRST)
