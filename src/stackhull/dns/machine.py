"""The machine mark: which machine manages the zone, so a copy of the install never takes it over unasked.

The ownership note of a record names no install, so a restored or copied StackHull would see the records as its
own and move them to itself. The mark (hashes of the machine id and of the network cards' own addresses) is kept in
``dns_state``. A run on a machine that does not match it holds every automatic change for review (``guard.apply``)
until the operator releases it (``release``). A public address is no part of the mark: a machine that gets a new one
still moves its records by itself.

What counts as the same machine: an equal machine id and at least one network card in common, so an added card, a
new order or a bond (the cards' permanent addresses count) holds nothing. Another machine id, or not one card in
common, is another machine. A card without a device behind it (the only kind inside a container) counts only while
there is no real one, and the two kinds are never compared: with the same machine id, a real card that appears later
takes over, and real cards that are gone are ``unsure``. Something that could be read before and cannot be read now
is ``unsure`` too: held for as long as it lasts. A card whose address is made up at every boot is left out; without
any other card the machine id decides alone. No mark yet (a new install, or one updated from a version without it) is recorded and not held.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from stackhull.core import activity, naming, state_migration
from stackhull.core.checks import SystemHostProbe
from stackhull.core.db import Database
from stackhull.core.settings import SettingsStore
from stackhull.dns import store
from stackhull.dns.facts import BRIDGE_PREFIXES

log = logging.getLogger(__name__)

MARK, HOLD = "machine_mark", "machine_hold"  # dns_state: the machine that manages the zone; a restore's own hold
RELEASED = "dns.machine_released"
SAME, OTHER, UNSURE = "same", "other", "unsure"
ID_FILES = ("/etc/machine-id", "/var/lib/dbus/machine-id")
VIRTUAL = (*BRIDGE_PREFIXES, "podman", "tap", "tun", "wg", "dummy", "cali", "bond", "vmbr", "fwbr", "fwpr", "fwln")

WHY = {
    OTHER: "this is not the machine that last managed the zone (a restored or copied install, or its network card "
           "or machine id was replaced)",
    UNSURE: "the machine id or the network cards could not be read, so StackHull cannot tell whether this is the "
            "machine that manages the zone",
    "restored": "this install was restored from a set that does not say which machine made it, or that would make DNS "
                "more active than it was here",
}  # fmt: skip
WAY_OUT = (f"No DNS change is written without your review. If no other install manages the zone, release the hold with "
           f"`{naming.cmd('dns', 'release')}` or under Settings, DNS.")  # fmt: skip
ITEM_WHY = f"the zone may belong to another machine (see `{naming.cmd('dns', 'release')}`)"  # a queue row's reason


@dataclass(frozen=True)
class Machine:
    """What identifies a machine, hashed; ``None`` or empty where the host does not say."""

    id: str | None = None
    cards: frozenset[str] = frozenset()
    real: bool = False  # the cards have a device behind them

    def dump(self) -> str:
        """Return the stored form."""
        return json.dumps({"id": self.id, "cards": sorted(self.cards), "real": self.real}, sort_keys=True)


def _hash(kind: str, value: str) -> str:
    return hashlib.sha256(f"stackhull {kind} {value.strip().lower()}".encode()).hexdigest()[:20]


def _cards(host: Any) -> tuple[frozenset[str], bool]:
    real, other = set(), set()
    for row in host.ip_json("link", "show") or []:
        name, addr = str(row.get("ifname") or ""), row.get("permaddr") or row.get("address")
        if not name or not addr or row.get("link_type") != "ether":
            continue
        base = f"/sys/class/net/{name}"
        if (host.read_text(f"{base}/addr_assign_type") or "").strip() == "1":  # made up at every boot
            continue
        if host.read_text(f"{base}/device/uevent") is not None:
            real.add(_hash("card", addr))
        elif not name.startswith(VIRTUAL):  # a container's own card has no device behind it
            other.add(_hash("card", addr))
    return frozenset(real or other), bool(real)


def present(host: Any) -> Machine:
    """Read the machine StackHull runs on; whatever cannot be read is left empty (never raises)."""
    mid, cards, real = None, frozenset(), False
    try:
        text = next((t.strip() for f in ID_FILES if (t := host.read_text(f)) and t.strip()), "")
        mid = _hash("id", text) if text and text != "uninitialized" else None
    except Exception:
        log.debug("the machine id could not be read", exc_info=True)
    try:
        cards, real = _cards(host)
    except Exception:
        log.debug("the network cards could not be read", exc_info=True)
    return Machine(mid, cards, real)


def compare(was: Machine, now: Machine) -> str:
    """Return ``same``, ``other`` or ``unsure`` (module docstring)."""
    if was.id and now.id and was.id != now.id:
        return OTHER
    if was.cards and now.cards:
        if was.cards & now.cards:
            return SAME
        if was.real == now.real:
            return OTHER
        return SAME if now.real and was.id and was.id == now.id else UNSURE
    if not was.cards and was.id and was.id == now.id:
        return SAME
    return UNSURE


def _parse(raw: str | None) -> Machine | None:
    if not raw:
        return None
    try:
        got = json.loads(raw)
        return Machine(got["id"], frozenset(got["cards"]), bool(got.get("real", True)))
    except (ValueError, TypeError, KeyError):
        return Machine()  # unreadable: matches nothing, so it is held and not overwritten


def _judge(mark: str | None, hold: str | None, host: Any) -> str | None:
    """Return the key in ``WHY`` for a stored mark and hold on ``host``, or ``None`` when nothing is held."""
    if hold:
        return "restored"
    was = _parse(mark)
    if was is None:
        return None
    got = compare(was, present(host))
    return None if got == SAME else got


def _state(rt: Any) -> str | None:
    return _judge(store.get_state(rt.db, MARK), store.get_state(rt.db, HOLD), rt.host)


def held(rt: Any) -> str | None:
    """Return why every DNS change waits on this machine, or ``None`` (reads only; needs ``db`` and ``host``)."""
    state = _state(rt)
    return None if state is None else WHY[state]


def note(rt: Any) -> None:
    """Record the mark where there is none and follow an added or removed card; a held machine changes nothing."""
    if _state(rt) is not None:
        return
    was, now = _parse(store.get_state(rt.db, MARK)) or Machine(), present(rt.host)
    new = Machine(now.id or was.id, now.cards or was.cards, now.real if now.cards else was.real)
    if new != was:
        store.set_state(rt.db, MARK, new.dump())


def release(rt: Any, *, actor: str = "operator") -> bool:
    """Make this machine the one that manages the zone; return whether anything was held."""
    if (why := _state(rt)) is None:
        return False
    now = present(rt.host)
    store.set_states(rt.db, {MARK: now.dump() if now != Machine() else None, HOLD: None})
    activity.record(rt.db, actor=actor, action=RELEASED, detail={"held": why})
    return True


# -- the manager restore ---------------------------------------------------------------------------------------


def _replaced(root: Path) -> tuple[dict[int, str], str | None, str | None]:
    """Return ``(schema history, mark, hold)`` of the database a restore replaced; all empty without one."""
    db = state_migration.existing_db(root)
    if not db.is_file():
        return {}, None, None
    try:
        with closing(sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)) as conn:
            history = dict(conn.execute("SELECT version, applied_at FROM schema_version"))
            state = dict(conn.execute("SELECT key, value FROM dns_state WHERE key IN (?,?)", (MARK, HOLD)))
    except sqlite3.Error:
        return {}, None, None
    return history, state.get(MARK), state.get(HOLD)


def _mode(path: Path) -> str | None:
    """Return the DNS mode in the database at ``path``; ``None`` when it cannot be read."""
    with contextlib.suppress(Exception), closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        db: Any = SimpleNamespace(connection=lambda: conn)
        return SettingsStore(db).get("dns").mode
    return None


def _more_active(now: str | None, was: str | None) -> bool:
    """Say whether the DNS mode ``now`` does more than ``was``; a mode that could not be read counts as more."""
    order = {"off": 0, "review": 1, "auto": 2}
    return now not in order or was not in order or order[now] > order[was]


def _same_install(was: dict[int, str], mine: dict[int, str], replaced: Path) -> bool:
    """Say whether two schema histories are of one install: no two installs share theirs.

    The restore has migrated the set's database by now, so the versions an older set lacked carry the time of the
    restore. Those say nothing; the restore's start is in the name of ``replaced``. The oldest version must agree.
    """
    m = re.fullmatch(r"\.pre-restore-(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)Z", replaced.name)
    since = "{}-{}-{}T{}:{}:{}Z".format(*m.groups()) if m else None  # as ``applied_at`` is written
    both = sorted(was.keys() & mine.keys())
    return bool(both) and was[both[0]] == mine[both[0]] and all(
        was[v] == mine[v] or (since is not None and mine[v] >= since) for v in both)


def after_restore(path: Path, replaced: Path) -> str | None:
    """Settle the hold of a database just restored to ``path``; return what to tell the operator, if held.

    ``replaced`` is the directory with the state it replaced. When that was the same install (the two databases
    share their schema history, see ``_same_install``), a machine that was on hold stays on hold. Otherwise the mark
    of another machine in the set decides, and a set that would make DNS more active than it was here is held, with
    or without a mark (a VM cloned before the mark existed shares the history too). So is a set that is not ``off``
    when neither side has a mark. In any other case the machine keeps its mark.
    A set of another install keeps the mark it carries, which decides at the next run; one without a mark is held,
    and so is one that would make DNS more active where DNS was managed before (a mark or a hold): a set from before
    an earlier restore looks like one of another install. A StackHull installed again has neither, so its own set
    is not held. A hold counts as ``review`` here, since it writes only what the operator approves.
    Only a set that did manage a zone is held here. Settling twice ends the same (``finish-restore --go-on``).
    """
    history, mark, hold = _replaced(replaced)
    db = Database(path)
    try:
        mine = dict(tuple(r) for r in db.connection().execute("SELECT version, applied_at FROM schema_version"))
        rt, ran = SimpleNamespace(db=db, host=SystemHostProbe()), store.has_state(db, "last_run")
        own = {k: store.get_state(db, k) for k in (MARK, HOLD)}
        same = _same_install(history, mine, replaced)
        was, now = _mode(state_migration.existing_db(replaced)), _mode(path)
        if was == "auto" and _judge(mark, hold, rt.host) in ("restored", OTHER):
            was = "review"
        more = bool(same or mark or hold) and _more_active(now, was)
        with db.transaction():
            if same and (mark or hold):
                store.set_states(db, {MARK: mark, HOLD: hold})
                if _state(rt) not in ("restored", OTHER) and own[MARK] not in (None, mark):
                    store.set_states(db, own)
            if ran and _state(rt) not in ("restored", OTHER):
                nobody = not own[MARK] and not (same and mark)  # neither side says which machine it is
                if (nobody and not (same and now == "off")) or more:
                    store.set_states(db, {MARK: None, HOLD: "restored"})
        why = held(rt)
        return f"DNS is on hold: {why}. {WAY_OUT}" if why and ran else None
    finally:
        db.close()
