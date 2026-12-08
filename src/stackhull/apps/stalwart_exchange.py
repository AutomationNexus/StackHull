"""The Stalwart Exchange (ActiveSync) toggle (WP-348b): the ``stalwart.exchange`` job and its helpers.

The job runs the Stalwart hook phase ``exchange`` under ``app:stalwart``; the role-permission step, the flag, the restart
and the idempotence live in that hook (``apps/stalwart/hooks.py``). Nothing here keeps its own state: the flag is in
Stalwart's store and the role marker in its config mount, so a database restore forgets only the activity rows.
"""

from __future__ import annotations

from typing import Any

from stackhull.core import redaction
from stackhull.core.jobs import JobContext, register_kind
from stackhull.lifecycle.hookctx import run_phase

KIND = "stalwart.exchange"
APP = "stalwart"


def _exchange(ctx: JobContext, params: dict[str, Any]) -> None:
    enable = bool(params.get("enable"))
    ctx.step(f"Exchange {'on' if enable else 'off'}")
    res = run_phase(ctx, APP, "exchange", enable, mode="reconcile")
    if not res.ok:
        raise RuntimeError(redaction.redact(res.message) or f"the Exchange step {res.status}")
    ctx.log(f"Exchange is {'on' if enable else 'off'}")


def submit(rt: Any, enable: bool) -> int:
    """Queue the toggle and return the job id."""
    return int(rt.runner.submit(KIND, {"enable": bool(enable)}, app_id=APP, actor="operator"))


def status(rt: Any) -> dict[str, Any]:
    """Return the ``exchange_status`` hook's dict (read-only, check mode), or ``{}`` when it cannot run."""
    from types import SimpleNamespace

    res = run_phase(SimpleNamespace(runtime=rt, log=lambda _m: None), APP, "exchange_status", mode="check")
    return res.value if res.ok and isinstance(res.value, dict) else {}


register_kind(KIND, _exchange, locks=lambda params, rt: [f"app:{APP}"])
