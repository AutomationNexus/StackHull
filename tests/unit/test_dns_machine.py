"""The machine mark: a restored or copied install writes no DNS record until the operator releases the hold."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from _dns_helpers import PANEL, V4, Z, Zone, client, contents, go, setup, tag
from _forward_helpers import A6, Host, widen
from test_backups import world  # noqa: F401
from test_backups_manager_restore import Host as Manager

from stackhull.core import naming
from stackhull.core.db import Database
from stackhull.core.jobs import JobRunner
from stackhull.core.settings import SettingsStore
from stackhull.dns import doctor, machine, reconcile, restore, store

ID_A, ID_B = "a" * 32, "b" * 32
C1, C2, C3 = "02:00:00:00:00:01", "02:00:00:00:00:02", "02:00:00:00:00:03"
OLD = "192.0.2.99"  # the address the other machine's records carry


class Box(Host):
    """A host with a machine id and network cards: ``{name: address}``, or a whole ``ip link`` row."""

    def __init__(self, mid=ID_A, cards=None, *, devices=True, random=()):
        super().__init__(v6=[A6])
        self.mid, self.cards = mid, {"eth0": C1} if cards is None else cards
        self.devices, self.random = devices, random

    def ip_json(self, *args):
        if args[:1] != ("link",):
            return super().ip_json(*args)
        if self.cards is False:
            return None
        rows = [{"ifname": "lo", "link_type": "loopback", "address": "00:00:00:00:00:00"}]
        for name, got in self.cards.items():
            rows.append({"ifname": name, "link_type": "ether", **(got if isinstance(got, dict) else {"address": got})})
        return rows

    def read_text(self, path):
        path = str(path)
        if path == "/etc/machine-id":
            return None if self.mid is None else f"{self.mid}\n"
        name = path.split("/")[4] if path.startswith("/sys/class/net/") else ""
        if path.endswith("/addr_assign_type"):
            return "1\n" if name in self.random else "0\n"
        if path.endswith("/device/uevent"):
            return "DRIVER=x\n" if self.devices and name.startswith(("eth", "en")) else None
        return None


@pytest.fixture
def rt(bundled, monkeypatch):
    widen(monkeypatch)
    rt = setup(bundled)
    rt.host = Box()
    return rt


def other_zone():
    zone = Zone()
    zone.add("c1", "A", PANEL, OLD, tag("panel"))
    zone.add("c2", "AAAA", PANEL, "2001:db8::99", tag("panel"))
    return zone


def mark(rt):
    return store.get_state(rt.db, machine.MARK)


# -- what counts as the same machine -----------------------------------------------------------------------------


@pytest.mark.parametrize("now, want", [
    (Box(), "same"),
    (Box(cards={"eth0": C1, "eth1": C2}), "same"),  # a card was added
    (Box(cards={"eth9": C1}), "same"),  # another name
    (Box(cards={"eth0": {"address": C3, "permaddr": C1}, "bond0": C3}), "same"),  # the card is in a bond now
    (Box(None), "same"),  # no machine id, the card decides
    (Box(ID_B), "other"),  # a copied disk that got its own id
    (Box(cards={"eth0": C2}), "other"),  # a copied disk in another VM: the same id, another card
    (Box(ID_B, {"eth0": C2}), "other"),
    (Box(cards=False), "unsure"),
    (Box(None, False), "unsure"),
])  # fmt: skip
def test_compare_with_one_card(now, want):
    assert machine.compare(machine.present(Box()), machine.present(now)) == want


def test_a_machine_without_a_usable_card_is_known_by_its_id_alone():
    was = machine.present(Box(cards={}))
    assert was.id and not was.cards
    assert machine.compare(was, machine.present(Box())) == "same"
    assert machine.compare(was, machine.present(Box(ID_B, {}))) == "other"
    assert machine.compare(was, machine.present(Box(None))) == "unsure"


def test_only_lasting_cards_count_and_no_raw_value_is_kept():
    one = machine.present(Box(cards={"eth0": C1}))
    many = Box(cards={"eth0": C1, "eth1": C2, "docker0": C3, "vethab": C3, "br-1": C3}, random=("eth1",))
    assert machine.present(many) == one
    inside = Box(cards={"eth0": C1, "docker0": C3}, devices=False)  # a container's card has no device behind it
    assert machine.present(inside).cards == one.cards and not machine.present(inside).real
    assert C1 not in one.dump() and ID_A not in one.dump()


def test_a_host_that_answers_nothing_or_breaks_is_an_empty_machine():
    assert machine.present(SimpleNamespace()) == machine.Machine()
    assert machine.present(Box("uninitialized", False)) == machine.Machine()


# -- a run -------------------------------------------------------------------------------------------------------


def test_a_database_without_a_mark_gets_one_and_is_not_held(rt):
    zone = Zone()
    assert mark(rt) is None
    assert go(rt, zone).applied > 0
    assert mark(rt) == machine.present(rt.host).dump() and machine.held(rt) is None
    assert ("A", V4) in contents(zone)


def test_a_host_that_says_nothing_about_itself_is_never_held(rt):
    rt.host = Box(None, False)
    assert go(rt, Zone()).applied > 0
    assert mark(rt) is None and machine.held(rt) is None


@pytest.mark.parametrize("box", [Box(ID_B, {"eth0": C2}), Box(ID_B), Box(cards={"eth0": C2}), Box(cards=False)])
def test_another_machine_writes_nothing_and_says_so(rt, box):
    go(rt, Zone())
    was, zone, lines = mark(rt), other_zone(), []
    rt.host = box
    for _ in range(3):
        assert go(rt, zone, log_line=lines.append).applied == 0
    assert zone.writes() == [] and mark(rt) == was
    assert "hull dns release" in "\n".join(lines)
    rows = store.list_pending(rt.db)
    assert rows and all(machine.ITEM_WHY in r.reason for r in rows)


def test_a_preview_on_another_machine_shows_the_hold_and_stores_nothing(rt):
    go(rt, Zone())
    was, zone = mark(rt), other_zone()
    rt.host = Box(ID_B)
    s = reconcile.survey(rt, client=client(zone), fetch=lambda url: f"ip={V4}\n")
    assert s.hold and all(i.cls != "auto" for i in s.plan.items if i.action != "kept") and mark(rt) == was


def test_the_same_machine_with_a_new_address_moves_by_itself(rt):
    zone = Zone()
    go(rt, zone)
    go(rt, zone, v4="198.51.100.20")
    assert ("A", "198.51.100.20") in contents(zone) and machine.held(rt) is None


def test_a_card_can_be_added_and_the_old_one_removed_later(rt):
    for cards in ({"eth0": C1}, {"eth0": C1, "eth1": C2}, {"eth1": C2}):
        rt.host = Box(cards=cards)
        go(rt, Zone())
        assert machine.held(rt) is None
        assert mark(rt) == machine.present(rt.host).dump()


def test_a_real_card_that_appears_after_a_virtual_one_holds_nothing(rt):
    rt.host = Box(cards={"ztabcdef": C2})  # the real card was not up yet when the mark was made
    go(rt, Zone())
    rt.host = Box(cards={"ztabcdef": C2, "eth0": C1})
    assert machine.held(rt) is None
    go(rt, Zone())
    assert mark(rt) == machine.present(rt.host).dump()  # the real card is the mark from now on
    rt.host = Box(cards={"eth0": C3})
    assert machine.held(rt) == machine.WHY["other"]


def test_virtual_cards_never_stand_in_for_a_real_one():
    real, virtual = machine.present(Box()), machine.present(Box(cards={"lxdbr0": C2}))
    assert machine.compare(real, virtual) == "unsure"  # a copied disk may look like this, so it is held
    assert machine.compare(virtual, machine.present(Box(ID_B))) == "other"
    assert machine.compare(virtual, machine.present(Box(None))) == "unsure"
    assert machine.compare(virtual, machine.present(Box(cards={"lxdbr0": C3}))) == "other"


def test_the_hold_ends_by_itself_when_the_machine_is_back(rt):
    zone = Zone()
    go(rt, zone)
    rt.host = Box(cards=False)  # unreadable for one run
    assert machine.held(rt) == machine.WHY["unsure"]
    rt.host = Box()
    assert machine.held(rt) is None


def test_an_unreadable_mark_is_held_and_not_overwritten(rt):
    store.set_state(rt.db, machine.MARK, "{broken")
    zone = other_zone()
    assert go(rt, zone).applied == 0
    assert zone.writes() == [] and mark(rt) == "{broken"


# -- the release and what stays possible ---------------------------------------------------------------------------


def test_the_release_is_one_step_and_the_next_run_writes(rt, monkeypatch):
    monkeypatch.setattr(JobRunner, "accepting", property(lambda self: True))
    rt.runner = JobRunner(rt)
    go(rt, Zone())
    zone = other_zone()
    rt.host = Box(ID_B, {"eth0": C2})
    go(rt, zone)
    assert reconcile.release_hold(rt) is True
    assert mark(rt) == machine.present(rt.host).dump() and machine.held(rt) is None
    kinds = [r[0] for r in rt.db.connection().execute("SELECT kind FROM jobs WHERE status='queued'")]
    assert kinds == [reconcile.KIND]
    done = [r[0] for r in rt.db.connection().execute("SELECT action FROM activity WHERE action=?", (machine.RELEASED,))]
    assert len(done) == 1
    go(rt, zone)
    assert ("A", V4) in contents(zone)
    assert reconcile.release_hold(rt) is False  # nothing held any more


def test_a_release_on_a_host_that_says_nothing_ends_the_hold(rt):
    go(rt, Zone())
    rt.host = Box(None, False)
    assert machine.held(rt) and machine.release(rt)
    assert mark(rt) is None and machine.held(rt) is None


def test_one_queued_change_can_still_be_approved_during_the_hold(rt):
    go(rt, Zone())
    zone = other_zone()
    rt.host = Box(ID_B)
    go(rt, zone)
    row = next(r for r in store.list_pending(rt.db) if json.loads(r.record_json)["record"]["type"] == "A")
    assert reconcile.apply_pending(rt, [row.id], client=client(zone)).applied == 1
    assert ("A", V4) in contents(zone) and machine.held(rt)


def test_a_dns_backup_is_not_restored_during_the_hold(rt):
    zone = Zone()
    go(rt, zone)
    bid = reconcile._backup(rt, client(zone).list_records("z1"), reason="pre-apply")
    rt.host, zone = Box(ID_B), other_zone()
    res = restore.restore(rt, bid, force=True, client=client(zone))
    assert res.status == "skipped" and "hull dns release" in res.reason and zone.writes() == []


def test_doctor_names_the_hold_and_the_way_out_without_an_address(rt):
    go(rt, Zone())
    ctx = SimpleNamespace(db=rt.db, settings=rt.settings, host=rt.host)
    assert doctor.check_machine(ctx).status == "ok"
    ctx.host = Box(ID_B)
    got = doctor.check_machine(ctx)
    assert got.status == "warn" and "hull dns release" in got.hint
    text = json.dumps([got.summary, got.hint, got.data])
    assert Z not in text and V4 not in text and C1 not in text
    rt.store.update("dns", {"mode": "off"}, actor="operator")
    ctx.settings = rt.settings
    assert doctor.check_machine(ctx) is None


# -- the manager restore -------------------------------------------------------------------------------------------


def _edit(path, state=None, history=None, old=False, mode=None):
    """Set the DNS state, the DNS mode and the schema history; ``old``: as a version before the last migration left it."""
    db = Database(path)
    try:
        if state:
            store.set_states(db, state)
        if mode:
            SettingsStore(db).update("dns", {"mode": mode}, actor="operator")
        if history:
            db.connection().execute("UPDATE schema_version SET applied_at=?", (history,))
        if old:
            conn = db.connection()
            conn.execute("DELETE FROM schema_version WHERE version = (SELECT max(version) FROM schema_version)")
    finally:
        db.close()


HERE, THERE = machine.present(Box()).dump(), machine.present(Box(ID_B, {"eth0": C2})).dump()
RAN = {"last_run": json.dumps({"status": "ok"})}


@pytest.fixture
def restored(world, tmp_path, monkeypatch):  # noqa: F811
    """Restore a set with DNS state ``in_set`` over a live install with ``live``; return the state after it."""
    monkeypatch.setattr(machine, "SystemHostProbe", Box)

    def do(in_set, live, *, same_install, cut=None, old=False, ran=True, modes=(None, None)):
        _edit(world.rt.db.path, {**(RAN if ran else {}), **in_set}, "2026-01-01T00:00:00Z", old, modes[0])
        h = Manager(tmp_path, world)
        _edit(h.db, live, "2026-01-01T00:00:00Z" if same_install else "2026-02-02T00:00:00Z", mode=modes[1])
        if cut:
            monkeypatch.setattr(machine, "after_restore", cut)
        code = h.go()
        db = Database(h.db)
        try:
            state = {k: store.get_state(db, k) for k in (machine.MARK, machine.HOLD)}
            why = machine.held(SimpleNamespace(db=db, host=Box()))
        finally:
            db.close()
        return SimpleNamespace(code=code, mark=state[machine.MARK], hold=state[machine.HOLD], why=why, text=h.text)

    return do


def test_a_set_of_another_machine_is_held_after_the_restore(restored):
    got = restored({machine.MARK: THERE}, {}, same_install=False)
    assert got.code == 0 and got.mark == THERE and got.why == machine.WHY["other"]
    assert "DNS is on hold" in got.text and "hull dns release" in got.text


def test_an_older_set_of_another_install_without_a_mark_is_held(restored):
    got = restored({}, {}, same_install=False)
    assert got.code == 0 and got.why == machine.WHY["restored"] and "DNS is on hold" in got.text


@pytest.mark.parametrize("in_set", [{}, {machine.MARK: HERE}])
def test_a_restore_on_the_same_machine_is_not_held(restored, in_set):
    got = restored(in_set, {machine.MARK: HERE}, same_install=True)
    assert got.code == 0 and got.mark == HERE and got.why is None and "on hold" not in got.text


def test_a_set_from_before_the_last_migration_is_not_held_on_the_same_machine(restored):
    got = restored({}, {machine.MARK: HERE}, same_install=True, old=True)
    assert got.code == 0 and got.mark == HERE and got.why is None and "on hold" not in got.text


def test_a_set_from_before_the_last_migration_of_another_machine_is_held(restored):
    got = restored({}, {machine.MARK: HERE}, same_install=False, old=True)
    assert got.code == 0 and got.mark is None and got.why == machine.WHY["restored"] and "on hold" in got.text


@pytest.mark.parametrize(("was", "mine", "name", "same"), [
    ({1: "2026-01-01T00:00:00Z", 2: "2026-02-01T00:00:00Z"}, {1: "2026-01-01T00:00:00Z", 2: "2026-06-01T10:00:00Z"},
     ".pre-restore-20260601T100000Z", True),  # stamped by this restore
    ({1: "2026-01-01T00:00:00Z", 2: "2026-02-01T00:00:00Z"}, {1: "2026-01-01T00:00:00Z", 2: "2026-06-01T09:59:59Z"},
     ".pre-restore-20260601T100000Z", False),  # a copy of the install that was updated by itself
    ({1: "2026-01-01T00:00:00Z", 2: "2026-02-01T00:00:00Z"}, {1: "2026-01-01T00:00:00Z", 2: "2026-06-01T10:00:00Z"},
     "elsewhere", False),  # no start to compare with
    ({1: "2026-01-01T00:00:00Z", 2: "2026-06-01T10:00:00Z"}, {1: "2026-07-01T00:00:00Z", 2: "2026-06-01T10:00:00Z"},
     ".pre-restore-20260601T100000Z", False),  # a clock that is behind: the oldest version still has to agree
    ({1: "2026-01-01T00:00:00Z"}, {1: "2026-01-01T00:00:00Z"}, ".pre-restore-20250601T100000Z", True),
    ({}, {1: "2026-01-01T00:00:00Z"}, ".pre-restore-20260601T100000Z", False)])  # fmt: skip
def test_which_histories_are_of_one_install(tmp_path, was, mine, name, same):
    assert machine._same_install(was, mine, tmp_path / name) is same


def test_a_restore_on_a_copy_that_never_had_a_mark_is_held(restored):
    """A VM cloned before the mark existed has the same history; only the zone's machine may go on by itself."""
    got = restored({}, {}, same_install=True, modes=("auto", "off"))
    assert got.code == 0 and got.mark is None and got.why == machine.WHY["restored"]
    assert "DNS is on hold" in got.text and "hull dns release" in got.text


@pytest.mark.parametrize("same", [True, False])
def test_a_set_that_never_managed_a_zone_is_not_held(restored, same):
    got = restored({}, {}, same_install=same, ran=False)
    assert got.code == 0 and got.why is None and got.hold is None and "on hold" not in got.text


def test_the_mark_a_set_of_the_same_install_carries_decides_when_the_live_state_has_none(restored):
    got = restored({machine.MARK: HERE}, {}, same_install=True)
    assert got.code == 0 and got.mark == HERE and got.why is None and "on hold" not in got.text


def test_a_restore_on_a_held_copy_stays_held(restored):
    got = restored({}, {machine.MARK: THERE}, same_install=True)
    assert got.code == 0 and got.mark == THERE and got.why == machine.WHY["other"]


@pytest.mark.parametrize(("in_set", "live", "modes", "mark", "why"), [
    # a hold of the machine stays, whatever the set says
    ({machine.MARK: HERE}, {machine.MARK: HERE, machine.HOLD: "restored"}, ("auto", "auto"), HERE, "restored"),
    ({machine.MARK: HERE}, {machine.MARK: THERE}, ("auto", "auto"), THERE, "other"),
    # a set that names another machine, or this one before its card was replaced, says so itself
    ({machine.MARK: THERE}, {machine.MARK: HERE}, ("auto", "auto"), THERE, "other"),
    ({machine.MARK: THERE}, {machine.MARK: HERE}, ("auto", "off"), THERE, "other"),
    # the set would make DNS more active than it was here
    ({machine.MARK: HERE}, {machine.MARK: HERE}, ("auto", "off"), None, "restored"),
    ({}, {machine.MARK: HERE}, ("auto", "review"), None, "restored"),
    ({}, {machine.MARK: HERE}, ("auto", "off"), None, "restored"),
    ({}, {machine.MARK: HERE}, ("review", "off"), None, "restored"),
    # an ordinary restore on the same machine
    ({machine.MARK: HERE}, {machine.MARK: HERE}, ("auto", "auto"), HERE, None),
    ({machine.MARK: HERE}, {machine.MARK: HERE}, ("off", "auto"), HERE, None),
    ({}, {machine.MARK: HERE}, ("auto", "auto"), HERE, None),
    ({}, {machine.MARK: HERE}, ("off", "off"), HERE, None),
    ({}, {machine.MARK: HERE}, ("off", "auto"), HERE, None)])  # fmt: skip
def test_a_restore_on_the_same_install_weighs_both_marks_and_modes(restored, in_set, live, modes, mark, why):
    got = restored(in_set, live, same_install=True, modes=modes)
    assert got.code == 0 and got.mark == mark and got.why == (why and machine.WHY[why])
    assert ("DNS is on hold" in got.text) is bool(why)


def test_a_set_that_never_managed_a_zone_is_not_held_where_dns_was_off(restored):
    got = restored({}, {machine.MARK: HERE}, same_install=True, ran=False, modes=("auto", "off"))
    assert got.code == 0 and got.mark == HERE and got.why is None


@pytest.fixture
def judge(tmp_path, monkeypatch):
    """Settle a set's database against a replaced one, without the rest of the restore; return the hold's reason."""
    monkeypatch.setattr(machine, "SystemHostProbe", Box)
    old = tmp_path / ".pre-restore-20260601T100000Z"
    old.mkdir()
    paths = tmp_path / naming.DB_FILE, old / naming.DB_FILE

    def do(in_set, live, modes, spoil=None, history="2026-01-01T00:00:00Z"):
        for path, state, mode, since in zip(
                paths, (in_set, live), modes, ("2026-01-01T00:00:00Z", history), strict=True):  # fmt: skip
            db = Database(path)
            db.migrate()
            db.close()
            _edit(path, state, since, mode=mode)
        if spoil is not None:
            db = Database(paths[spoil])
            db.connection().execute("UPDATE settings SET value_json='{\"mode\": 7}' WHERE key='dns'")
            db.close()
        whys = []
        for _ in range(2):  # going on after a cut settles again what was settled
            machine.after_restore(paths[0], old)
            db = Database(paths[0])
            whys.append(machine.held(SimpleNamespace(db=db, host=Box())))
            db.close()
        assert whys[0] == whys[1]
        return whys[0]

    return do


@pytest.mark.parametrize("spoil", [0, 1], ids=["set", "replaced"])
@pytest.mark.parametrize("ran", [True, False])
def test_a_mode_that_cannot_be_read_holds_only_a_set_that_managed_a_zone(judge, spoil, ran):
    got = judge(RAN if ran else {}, {machine.MARK: HERE}, ("auto", "auto"), spoil)
    assert got == (machine.WHY["restored"] if ran else None)


MODES = ("off", "review", "auto")


@pytest.mark.parametrize("live", [{machine.MARK: HERE}, {}], ids=["marked", "unmarked"])
@pytest.mark.parametrize("in_set", [{}, {machine.MARK: HERE}, {machine.MARK: THERE}], ids=["none", "here", "there"])
@pytest.mark.parametrize("was", MODES)
@pytest.mark.parametrize("now", MODES)
def test_a_set_of_the_same_install_that_makes_dns_more_active_is_held(judge, in_set, live, was, now):
    """``judge`` settles twice, as ``finish-restore --go-on`` does after a cut-off restore."""
    more = (was, now) in {("off", "review"), ("off", "auto"), ("review", "auto")}
    nobody = not in_set and not live and now != "off"  # neither side says which machine it is
    why = "other" if in_set.get(machine.MARK) == THERE else "restored" if more or nobody else None
    assert judge({**RAN, **in_set}, live, (now, was)) == (why and machine.WHY[why])


@pytest.mark.parametrize(("was", "why"), [("off", machine.WHY["restored"]), ("auto", None)])
def test_a_set_with_other_cards_of_this_machine_does_not_switch_dns_on(judge, was, why):
    fewer = {machine.MARK: HERE}
    more = {machine.MARK: machine.present(Box(cards={**Box().cards, "eth9": C2})).dump()}
    assert more != fewer
    assert judge({**RAN, **more}, fewer, ("auto", was)) == why


@pytest.mark.parametrize(("live", "modes", "waits"), [
    ({machine.MARK: HERE}, ("auto", "off"), True),  # switched off here since the set was made
    ({machine.MARK: HERE}, ("auto", "review"), True),
    ({machine.HOLD: "restored"}, ("review", "off"), True),
    ({machine.HOLD: "restored"}, ("auto", "auto"), True),  # a hold ends only with a release
    ({machine.MARK: THERE}, ("auto", "auto"), True),
    ({machine.MARK: THERE}, ("review", "auto"), False),  # the set's own mark is right, and review writes nothing
    ({machine.MARK: HERE}, ("auto", "auto"), False),
    ({}, ("auto", "off"), False)])  # fmt: skip  # StackHull was installed again: its own set brings DNS back
def test_another_history_does_not_hide_that_a_set_makes_dns_more_active(judge, live, modes, waits):
    """A set from before an earlier restore has another history than the install it comes back to."""
    got = judge({**RAN, machine.MARK: HERE}, live, modes, history="2026-02-02T00:00:00Z")
    assert got == (machine.WHY["restored"] if waits else None)


def test_an_old_database_that_cannot_be_read_does_not_hold_the_set_of_this_machine(tmp_path, monkeypatch):
    monkeypatch.setattr(machine, "SystemHostProbe", Box)
    old, path = tmp_path / ".pre-restore-20260601T100000Z", tmp_path / naming.DB_FILE
    old.mkdir()
    (old / naming.DB_FILE).write_bytes(b"not a database" * 100)
    db = Database(path)
    db.migrate()
    db.close()
    _edit(path, {**RAN, machine.MARK: HERE}, mode="auto")
    assert machine.after_restore(path, old) is None


@pytest.mark.parametrize("spoil", [0, 1], ids=["set", "replaced"])
def test_a_mode_that_cannot_be_read_holds_without_any_mark_too(judge, spoil):
    assert judge(RAN, {}, ("auto", "auto"), spoil) == machine.WHY["restored"]


def test_a_set_of_another_install_with_dns_off_is_held_as_before(restored):
    got = restored({}, {}, same_install=False, modes=("off", "off"))
    assert got.code == 0 and got.why == machine.WHY["restored"]


def test_a_fault_while_settling_the_hold_keeps_the_restore_and_holds_dns(restored):
    def broken(*a):
        raise RuntimeError("synthetic")

    got = restored({}, {machine.MARK: HERE}, same_install=False, cut=broken)
    assert got.code == 0 and "restored the manager" in got.text and got.why == machine.WHY["restored"]
    assert "DNS is on hold: StackHull could not tell" in got.text and "hull dns release" in got.text


def test_a_hold_that_cannot_be_written_is_told_and_keeps_the_restore(restored, monkeypatch):
    def broken(*a):
        raise RuntimeError("synthetic")

    monkeypatch.setattr(store, "set_state", broken)
    got = restored({}, {}, same_install=False, cut=broken)
    assert got.code == 0 and "restored the manager" in got.text
    assert "DNS could not be put on hold" in got.text and "DNS is on hold" not in got.text


def test_the_advice_for_a_hold_that_cannot_be_written_comes_before_the_start_and_at_the_end(restored, monkeypatch):
    def broken(*a):
        raise RuntimeError("synthetic")

    monkeypatch.setattr(store, "set_state", broken)
    monkeypatch.setattr(Manager, "_ctl", lambda self, action: self.out.append(f"systemctl {action}") or 0)
    lines = restored({}, {}, same_install=False, cut=broken).text.splitlines()
    start = lines.index("systemctl start")
    done = next(i for i, line in enumerate(lines) if line.startswith("restored the manager"))
    advice = [i for i, line in enumerate(lines) if "set the DNS mode to `off`" in line]
    assert len(advice) == 2 and advice[0] < start < done < advice[1]


@pytest.mark.parametrize("closed", [BrokenPipeError, ValueError])
def test_a_closed_output_does_not_keep_the_service_stopped(restored, monkeypatch, closed):
    def broken(*a):
        raise RuntimeError("synthetic")

    class Closed(list):
        def append(self, line):
            if "set the DNS mode to `off`" in line and "systemctl start" not in self:
                raise closed
            super().append(line)

    real = Manager.go
    monkeypatch.setattr(store, "set_state", broken)
    monkeypatch.setattr(Manager, "_ctl", lambda self, action: self.out.append(f"systemctl {action}") or 0)
    monkeypatch.setattr(Manager, "go", lambda self: setattr(self, "out", Closed()) or real(self))
    got = restored({}, {}, same_install=False, cut=broken)
    assert got.code == 0 and "systemctl start" in got.text and "restored the manager" in got.text


def test_the_start_records_the_mark_before_the_first_run(rt):
    rt2 = SimpleNamespace(db=rt.db, settings=rt.settings, host=rt.host, runner=SimpleNamespace(
        add_listener=lambda f: None), store=SimpleNamespace(add_listener=lambda f: None))  # fmt: skip
    reconcile.start_triggers(rt2)
    assert mark(rt) == HERE
