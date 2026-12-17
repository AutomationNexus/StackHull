"""The one-time startup upgrade from 1.x pull observe to 2.0 push agents.

Migration 2221 staged the 1.x ``observe`` and ``federation`` groups in the ``observe_legacy`` settings row. On the
first start of 2.0 this hook turns what it can into agents:

* each 1.x ``pve`` target becomes a ``node`` agent (id, name and labels kept) whose pve-exporter scrape keeps the
  target id as ``hull_target``, so 1.x dashboards and rules keep matching;
* each 1.x ``node`` target folds into the agent of its ``site`` label (a node agent first, else a site agent) as a
  ``node_exporter`` scrape; one with no site, or no agent for it, is listed as unmigrated;
* each federation site becomes a ``site`` agent with no token: it shows as waiting until the operator mints one.

It then deletes the 1.x credentials (``federation-token``, ``federation-<site>``, ``observe-target-<id>``; 2.0 never
reads them) and the 1.x scrape files in Prometheus's ``scrape/`` directory, and writes one activity row with counts
only. Validation is lenient: an entry the 1.x loader would have refused or hidden is listed as unmigrated (by id and
a fixed reason, never its content), and the rest still migrate. The outcome is stored in the ``observe_upgrade``
row, whose presence is the done flag: a second start does nothing. The hook never fails startup and never reads a
secret's value; an error is logged by type only and the hook runs again on the next start.

TODO(S7): Prometheus keeps the removed 1.x scrape jobs in memory until it reloads. The upgrade leaves the restart
to the observe sync that rewrites its configuration in S7 (one restart for the new remote-write flag and the
removed jobs), since the hook has no tested runtime path to restart an app.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from stackhull.core import activity
from stackhull.core.db import now_iso
from stackhull.core.settings import (
    AGENT_SCRAPES_MAX,
    OBSERVE_AGENTS_MAX,
    AgentScrape,
    ObserveAgent,
    ObserveSettings,
)
from stackhull.observe import legacy

log = logging.getLogger(__name__)

LEGACY_KEY = "observe_legacy"  # the staged 1.x groups (migration 2221)
FLAG_KEY = "observe_upgrade"  # {"done_at", "counts", "unmigrated"}: present means the upgrade ran
ACTION = "observe.upgrade"
PROMETHEUS_APP = "prometheus"  # its ``files`` directory holds ``scrape/``
_SECRET_NAME = re.compile(r"federation-token|federation-[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?"
                          r"|observe-target-[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?")  # fmt: skip
_STALE_FILE = re.compile(r"(?:observe_|federation-)[A-Za-z0-9_.-]+")
_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


@dataclass
class Outcome:
    """What one upgrade pass did; ``unmigrated`` holds ``{"what", "id", "reason"}`` with fixed reason texts."""

    node_agents: int = 0
    site_agents: int = 0
    scrapes_folded: int = 0
    secrets_removed: int = 0
    files_removed: int = 0
    unmigrated: list[dict[str, str]] = field(default_factory=list)

    def skip(self, what: str, raw_id: Any, reason: str) -> None:
        """List one entry as unmigrated: its id only when it is a plain slug, and a fixed reason."""
        shown = raw_id.strip() if isinstance(raw_id, str) else ""
        self.unmigrated.append({"what": what, "id": shown if _SAFE_ID.fullmatch(shown) else "?", "reason": reason})

    def counts(self) -> dict[str, int]:
        """Return the counts the activity row and the done flag carry."""
        return {"node_agents": self.node_agents, "site_agents": self.site_agents,
                "scrapes_folded": self.scrapes_folded, "unmigrated": len(self.unmigrated),
                "secrets_removed": self.secrets_removed, "files_removed": self.files_removed}  # fmt: skip


def _read_row(db: Any, key: str) -> tuple[bool, Any]:
    """Return ``(present, parsed value)``; an unparsable value is ``(True, None)``."""
    row = db.connection().execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        return False, None
    try:
        return True, json.loads(row[0])
    except (TypeError, ValueError):
        return True, None


def done(db: Any) -> bool:
    """Whether the upgrade already ran on this database."""
    return _read_row(db, FLAG_KEY)[0]


def result(db: Any) -> dict[str, Any] | None:
    """Return the stored outcome (``done_at``, ``counts``, ``unmigrated``), or None before the upgrade ran."""
    present, value = _read_row(db, FLAG_KEY)
    return value if present and isinstance(value, dict) else None


def _entries(group: Any, key: str, cap: int, what: str, out: Outcome) -> list[dict[str, Any]]:
    """Return the list ``group[key]`` holds, as dicts; anything else (and anything past the 1.x cap) is skipped."""
    if not isinstance(group, dict):
        return []
    items = group.get(key)
    if not isinstance(items, list):
        if items is not None:
            out.skip(what, None, "not a list")
        return []
    kept = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            out.skip(what, None, "not an object")
        elif index >= cap:
            out.skip(what, item.get("id"), "over the 1.x limit")
        else:
            kept.append(item)
    return kept


def _valid(model: Any, raw: dict[str, Any], what: str, seen: set[str], out: Outcome) -> Any:
    try:
        parsed = model.model_validate(raw)
    except (ValidationError, ValueError, TypeError):
        out.skip(what, raw.get("id"), "invalid in 1.x")
        return None
    if parsed.id in seen:
        out.skip(what, parsed.id, "duplicate id")
        return None
    seen.add(parsed.id)
    return parsed


def _pve_agent(t: legacy.ObserveTarget) -> ObserveAgent:
    scrape = AgentScrape(id=t.id, kind="pve-exporter", address="localhost", name=t.name, enabled=t.enabled,
                         host=t.host, role=t.role, alerts=t.alerts, interval_s=t.interval_s)  # fmt: skip
    return ObserveAgent(id=t.id, name=t.name or t.id, kind="node", site=t.site or t.id, expected=t.enabled,
                        scrape=[scrape])  # fmt: skip


def _node_scrape(t: legacy.ObserveTarget) -> AgentScrape:
    return AgentScrape(
        id=t.id, kind="node_exporter", address=t.address, name=t.name, enabled=t.enabled, host=t.host, role=t.role,
        alerts=t.alerts, interval_s=t.interval_s, scheme=t.scheme, tls_verify=t.tls_verify,
        metrics_path=None if t.metrics_path == "/metrics" else t.metrics_path, auth=t.auth, auth_user=t.auth_user,
    )


def plan(staged: Any, existing: list[ObserveAgent], out: Outcome) -> list[ObserveAgent]:
    """Return the agents to add for the staged 1.x groups (``existing`` are already registered), counting into ``out``."""
    if not isinstance(staged, dict):
        if staged is not None:
            out.skip("legacy settings", None, "unreadable")
        return []
    taken = {a.id for a in existing}
    new: list[ObserveAgent] = []
    seen: set[str] = set()
    targets = [t for raw in _entries(staged.get("observe"), "targets", legacy.OBSERVE_TARGETS_MAX, "observe target", out)
               if (t := _valid(legacy.ObserveTarget, raw, "observe target", seen, out)) is not None]  # fmt: skip
    for t in (t for t in targets if t.kind == "pve"):
        if t.id in taken:
            out.skip("observe target", t.id, "agent id taken")
            continue
        try:
            agent = _pve_agent(t)
        except (ValidationError, ValueError):
            out.skip("observe target", t.id, "invalid in 2.0")
            continue
        new.append(agent)
        taken.add(agent.id)
    seen_sites: set[str] = set()
    for raw in _entries(staged.get("federation"), "sites", legacy.FEDERATION_SITES_MAX, "federation site", out):
        s = _valid(legacy.FederationSite, raw, "federation site", seen_sites, out)
        if s is None:
            continue
        if s.id in taken:
            out.skip("federation site", s.id, "agent id taken")
            continue
        try:
            agent = ObserveAgent(id=s.id, name=s.name, kind="site", site=s.id, expected=s.enabled)
        except (ValidationError, ValueError):
            out.skip("federation site", s.id, "invalid in 2.0")
            continue
        new.append(agent)
        taken.add(agent.id)
    by_index = {a.id: i for i, a in enumerate(new)}
    for t in (t for t in targets if t.kind == "node"):
        if t.site is None:
            out.skip("observe target", t.id, "no site label to fold into an agent")
            continue
        homes = sorted((a for a in new if a.site == t.site), key=lambda a: a.kind != "node")
        if not homes:
            out.skip("observe target", t.id, "no agent for its site")
            continue
        home = homes[0]
        if len(home.scrape) >= AGENT_SCRAPES_MAX or any(s.id == t.id for s in home.scrape):
            out.skip("observe target", t.id, "does not fit its site's agent")
            continue
        try:
            folded = ObserveAgent.model_validate({**home.model_dump(mode="json"),
                                                  "scrape": [*home.model_dump(mode="json")["scrape"],
                                                             _node_scrape(t).model_dump(mode="json")]})  # fmt: skip
        except (ValidationError, ValueError):
            out.skip("observe target", t.id, "invalid in 2.0")
            continue
        new[by_index[home.id]] = folded
    room = OBSERVE_AGENTS_MAX - len(existing)
    for agent in new[max(room, 0):]:
        out.skip("agent", agent.id, "over the agent limit")
    return new[: max(room, 0)]


def _count(agents: list[ObserveAgent], out: Outcome) -> None:
    out.node_agents = sum(1 for a in agents if a.kind == "node")
    out.site_agents = sum(1 for a in agents if a.kind == "site")
    out.scrapes_folded = sum(1 for a in agents for s in a.scrape if s.kind == "node_exporter")


def _write_agents(rt: Any, agents: list[ObserveAgent]) -> None:
    if not agents:
        return

    def patch(current: ObserveSettings) -> dict[str, Any]:
        ids = {a.id for a in current.agents}
        rows = [a.model_dump(mode="json") for a in current.agents]
        return {"agents": rows + [a.model_dump(mode="json") for a in agents if a.id not in ids]}

    rt.store.update("observe", patch, actor="system")


def _remove_secrets(rt: Any, out: Outcome) -> None:
    for meta in rt.secrets.list():
        if not _SECRET_NAME.fullmatch(meta.name):
            continue
        try:
            if rt.secrets.delete(meta.name):
                out.secrets_removed += 1
        except Exception as exc:  # one stuck secret does not stop the rest
            log.warning("observe upgrade: could not delete a 1.x credential (%s)", type(exc).__name__)


def _remove_files(rt: Any, out: Outcome) -> None:
    scrape = rt.paths.stacks / PROMETHEUS_APP / "files" / "scrape"
    try:
        entries = list(os.scandir(scrape))
    except (FileNotFoundError, NotADirectoryError):
        return
    for entry in entries:  # names come from listing the directory, never from settings
        if not _STALE_FILE.fullmatch(entry.name) or entry.is_dir(follow_symlinks=False):
            continue
        try:
            os.unlink(scrape / entry.name)
            out.files_removed += 1
        except OSError as exc:
            log.warning("observe upgrade: could not remove a 1.x scrape file (%s)", type(exc).__name__)


def run(rt: Any) -> Outcome | None:
    """Do the upgrade once; return its outcome, or None when it already ran. Errors propagate (``upgrade`` hook).

    The cleanup comes first (repeating it is harmless); the agents, the done flag and the activity row then commit
    in one transaction, so a pass cut off before it never leaves agents without the flag (a retry would list them
    as taken ids).
    """
    if done(rt.db):
        return None
    out = Outcome()
    _remove_secrets(rt, out)
    _remove_files(rt, out)
    present, staged = _read_row(rt.db, LEGACY_KEY)
    if present and staged is None:
        out.skip("legacy settings", None, "unreadable")
    with rt.db.transaction() as conn:
        if done(rt.db):  # another process finished first
            return None
        existing = list(rt.store.get("observe").agents)
        agents = plan(staged, existing, out)
        try:
            _write_agents(rt, agents)
            written = agents
        except (ValidationError, ValueError):  # the set as a whole refused: keep what goes in one by one
            written = _write_one_by_one(rt, agents, out)
        _count(written, out)
        stamp = {"done_at": now_iso(), "counts": out.counts(), "unmigrated": out.unmigrated}
        conn.execute("INSERT INTO settings(key, value_json, updated_at) VALUES (?, ?, ?)",
                     (FLAG_KEY, json.dumps(stamp, sort_keys=True), stamp["done_at"]))  # fmt: skip
        activity.record(rt.db, actor="system", action=ACTION, detail=out.counts())
    return out


def _write_one_by_one(rt: Any, agents: list[ObserveAgent], out: Outcome) -> list[ObserveAgent]:
    written = []
    for agent in agents:
        try:
            _write_agents(rt, [agent])
        except (ValidationError, ValueError):
            out.skip("agent", agent.id, "refused by the settings")
        else:
            written.append(agent)
    return written


def upgrade(rt: Any) -> None:
    """Run the upgrade once as a startup hook; never raise (a failure is logged by type and retried next start)."""
    try:
        out = run(rt)
    except Exception as exc:
        log.warning("observe upgrade from 1.x did not finish (%s); it runs again on the next start",
                    type(exc).__name__)  # fmt: skip
        return
    if out is not None:
        log.info("observe upgrade from 1.x: %s", out.counts())
