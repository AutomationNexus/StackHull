"""The retired ``federation.logs`` job kind (1.x hub log pull).

Notes
-----
StackHull 1.x hubs pulled each spoke's log lines on a five-minute schedule. In 2.0 spokes push their logs to the
hub, so the pull is gone and nothing schedules this kind any more. The kind stays registered only so that a row a
1.x install queued before the upgrade still finishes cleanly instead of failing as an unknown kind.
"""

from __future__ import annotations

from typing import Any

KIND = "federation.logs"


def run(jctx: Any, _params: dict[str, Any] | None = None) -> bool:
    """Finish a leftover 1.x row without doing anything; 2.0 spokes push their logs instead."""
    jctx.log("log pull retired: sites push their logs to the hub in 2.0")
    return False


from stackhull.core.jobs import register_kind  # noqa: E402  (after the handler, like sibling modules)

register_kind(KIND, run, locks=lambda params, rt: [], single_flight=True)
