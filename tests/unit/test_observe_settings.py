"""The ``observe`` settings group: targets a hub's Prometheus scrapes, checked before anything reaches a file."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from stackhull.core.db import Database
from stackhull.core.settings import (
    GROUPS,
    OBSERVE_TARGETS_MAX,
    ObserveSettings,
    ObserveTarget,
    Settings,
    SettingsStore,
    observe_address_is_v6,
)

# an address in 0.0.0.0/8 ("this network"), split so the public-IPv4 scan of the repo does not read it
THIS_NETWORK = "0." + "1.2.3"
NODE = {"id": "web-1", "kind": "node", "address": "10.0.0.5:9100"}
PVE = {"id": "pve-a", "kind": "pve", "address": "pve.example.com", "pve_user": "monitor@pve",
       "pve_key_name": "hull"}  # fmt: skip


def test_the_group_is_registered_and_empty_by_default():
    assert GROUPS["observe"] is ObserveSettings
    assert Settings().observe == ObserveSettings()
    assert ObserveSettings().targets == [] and ObserveSettings().scrape_interval_s == 60


def test_a_node_target_keeps_its_defaults():
    t = ObserveTarget(**NODE)
    assert (t.scheme, t.tls_verify, t.metrics_path, t.auth, t.enabled, t.alerts) == (
        "http", True, "/metrics", "none", True, True)
    assert t.needs_secret is False


@pytest.mark.parametrize(("kind", "given", "stored"), [
    ("node", "host.example.com", "host.example.com:9100"),
    ("node", "Host.Example.COM:9200", "host.example.com:9200"),
    ("node", "192.168.1.10", "192.168.1.10:9100"),
    ("pve", "192.168.1.10", "192.168.1.10:8006"),
    ("pve", "pve.example.com:8443", "pve.example.com:8443"),
    ("node", "[2001:db8:0::1]:9100", "[2001:db8::1]:9100"),
    ("node", "[2001:db8::1]", "[2001:db8::1]:9100"),
])  # fmt: skip
def test_the_address_is_stored_with_the_kind_default_port(kind, given, stored):
    extra = {"pve_user": "monitor@pve", "pve_key_name": "hull"} if kind == "pve" else {}
    t = ObserveTarget(id="x", kind=kind, address=given, **extra)
    assert t.address == stored
    assert ObserveTarget.model_validate(t.model_dump()).address == stored  # a stored row reloads unchanged


@pytest.mark.parametrize("bad", [
    "http://host.example.com", "host.example.com/metrics", "host.example.com:0", "host.example.com:70000",
    "user@host.example.com", "a b", "", "[not-v6]:9100", "2001:db8::1", "1.2.3", "host_name.example.com",
    "-bad.example.com",
])  # fmt: skip
def test_an_address_that_is_not_host_and_port_is_refused(bad):
    with pytest.raises(ValidationError):
        ObserveTarget(id="x", kind="node", address=bad)


@pytest.mark.parametrize("bad", [
    "127.0.0.1", "127.8.9.10:9100", "[::1]", "[::1]:9100", "[::ffff:127.0.0.1]", "localhost", "LOCALHOST:9100",
    "localhost.", "node.localhost", "0.0.0.0", "0.0.0.0:9100", "[::]", "[::ffff:0.0.0.0]", "ip6-localhost",
    "IP6-LOOPBACK:9100",
])  # fmt: skip
@pytest.mark.parametrize("kind", ["node", "pve"])
def test_a_loopback_address_is_refused_with_a_clear_message(bad, kind):
    extra = {"pve_user": "monitor@pve", "pve_key_name": "hull"} if kind == "pve" else {}
    with pytest.raises(ValidationError, match="loopback"):
        ObserveTarget(id="x", kind=kind, address=bad, **extra)


@pytest.mark.parametrize("bad", ["0x7f000001", "0x7f.1", "2130706433", "127.1", "0177.0.1", "0x7f.0.0.1:9100",
                                 "10.1", "0xc0a80a14"])  # fmt: skip
@pytest.mark.parametrize("kind", ["node", "pve"])
def test_an_ipv4_number_not_written_as_a_dotted_quad_is_refused(bad, kind):
    """The C resolver reads these as IPv4 addresses (127.1 is 127.0.0.1), so a name check alone would pass them."""
    extra = {"pve_user": "monitor@pve", "pve_key_name": "hull"} if kind == "pve" else {}
    with pytest.raises(ValidationError, match="four decimal numbers"):
        ObserveTarget(id="x", kind=kind, address=bad, **extra)


@pytest.mark.parametrize("bad", ["010.0.0.1", "0177.0.0.1:9100", "192.168.001.020"])
def test_an_ipv4_address_with_a_leading_zero_is_refused_with_an_octal_hint(bad):
    """The C resolver reads ``010.0.0.1`` as octal (010 is 8), not as 10.0.0.1: say why, not a generic message."""
    with pytest.raises(ValidationError, match="leading zero"):
        ObserveTarget(id="x", kind="node", address=bad)


@pytest.mark.parametrize("bad", ["224.0.0.1", "239.255.255.250:9100", "255.255.255.255", "[ff02::1]",
                                 "[ff05::fb]:9100", "[::ffff:224.0.0.251]", "[::ffff:255.255.255.255]"])  # fmt: skip
def test_a_multicast_or_broadcast_address_is_refused(bad):
    with pytest.raises(ValidationError, match="multicast or broadcast"):
        ObserveTarget(id="x", kind="node", address=bad)


@pytest.mark.parametrize("bad", ["169.254.169.254", "169.254.1.2:9100", "[fe80::1]", "[fe80::1]:9100",
                                 "[::ffff:169.254.169.254]"])  # fmt: skip
def test_a_link_local_address_is_refused(bad):
    with pytest.raises(ValidationError, match="link-local"):
        ObserveTarget(id="x", kind="node", address=bad)


@pytest.mark.parametrize("bad", [THIS_NETWORK, f"[::ffff:{THIS_NETWORK}]"])
def test_an_address_in_this_network_is_refused_like_the_unspecified_one(bad):
    with pytest.raises(ValidationError, match=r"unspecified .*0\.0\.0\.0/8"):
        ObserveTarget(id="x", kind="node", address=bad)


@pytest.mark.parametrize("good", ["10.0.0.5", "[2001:db8::1]", "localhost-1.example.com", "mylocalhost.example.com",
                                  "0x1.example.com", "123.example.com", "172.16.4.9", "203.0.113.7"])  # fmt: skip
def test_an_address_that_only_looks_like_loopback_is_kept(good):
    assert ObserveTarget(id="x", kind="node", address=good).address


def test_an_ipv6_literal_is_accepted_and_recognised():
    assert observe_address_is_v6(ObserveTarget(id="x", kind="node", address="[2001:db8::1]").address)
    assert not observe_address_is_v6(ObserveTarget(**NODE).address)


@pytest.mark.parametrize("bad", ["Bad Id", "../x", "x" * 33, "-x", "a_b", ""])
def test_a_crafted_id_is_refused(bad):
    with pytest.raises(ValidationError):
        ObserveTarget(**{**NODE, "id": bad})


def test_the_id_is_lowercased():
    assert ObserveTarget(**{**NODE, "id": "Web-1"}).id == "web-1"


@pytest.mark.parametrize("field", ["host", "role", "site"])
@pytest.mark.parametrize("bad", ["a b", 'q"x', "x" * 64, "", "a{b}"])
def test_a_label_value_that_would_need_escaping_is_refused(field, bad):
    with pytest.raises(ValidationError):
        ObserveTarget(**{**NODE, field: bad})


@pytest.mark.parametrize("bad", ["metrics", "/a b", "/a?x=1", "/a#b", "//x", "/a/../b", "/a/./b"])
def test_a_metrics_path_that_is_not_a_plain_path_is_refused(bad):
    with pytest.raises(ValidationError):
        ObserveTarget(**{**NODE, "metrics_path": bad})


def test_a_proxy_metrics_path_is_accepted():
    assert ObserveTarget(**{**NODE, "metrics_path": "/node/web-1/metrics"}).metrics_path == "/node/web-1/metrics"


@pytest.mark.parametrize("value", [14, 3601])
def test_an_interval_out_of_range_is_refused(value):
    with pytest.raises(ValidationError):
        ObserveTarget(**{**NODE, "interval_s": value})
    with pytest.raises(ValidationError):
        ObserveSettings(scrape_interval_s=value)


def test_basic_auth_needs_a_user_and_only_basic_has_one():
    assert ObserveTarget(**{**NODE, "auth": "basic", "auth_user": "scraper"}).needs_secret is True
    assert ObserveTarget(**{**NODE, "auth": "bearer"}).needs_secret is True
    with pytest.raises(ValidationError):
        ObserveTarget(**{**NODE, "auth": "basic"})
    with pytest.raises(ValidationError):
        ObserveTarget(**{**NODE, "auth": "bearer", "auth_user": "scraper"})
    with pytest.raises(ValidationError):
        ObserveTarget(**{**NODE, "auth_user": "scraper"})


def test_a_pve_target_needs_its_token_identity_and_always_a_secret():
    assert ObserveTarget(**PVE).needs_secret is True
    for missing in ("pve_user", "pve_key_name"):
        with pytest.raises(ValidationError):
            ObserveTarget(**{k: v for k, v in PVE.items() if k != missing})


@pytest.mark.parametrize(("field", "bad"), [("pve_user", "monitor"), ("pve_user", "a b@pve"),
                                            ("pve_key_name", "1abc"), ("pve_key_name", "a b")])
def test_a_crafted_pve_identity_is_refused(field, bad):
    with pytest.raises(ValidationError):
        ObserveTarget(**{**PVE, field: bad})


@pytest.mark.parametrize("extra", [{"scheme": "https"}, {"tls_verify": False}, {"metrics_path": "/x"},
                                   {"auth": "bearer"}, {"auth_user": "u"}])
def test_node_fields_on_a_pve_target_are_refused(extra):
    with pytest.raises(ValidationError):
        ObserveTarget(**{**PVE, **extra})


@pytest.mark.parametrize("extra", [{"pve_user": "monitor@pve"}, {"pve_key_name": "hull"}, {"verify_ssl": False}])
def test_pve_fields_on_a_node_target_are_refused(extra):
    with pytest.raises(ValidationError):
        ObserveTarget(**{**NODE, **extra})


def test_ids_are_unique_and_the_list_is_bounded():
    with pytest.raises(ValidationError):
        ObserveSettings(targets=[NODE, {**NODE, "address": "10.0.0.6"}])
    many = [{**NODE, "id": f"n{i}"} for i in range(OBSERVE_TARGETS_MAX + 1)]
    with pytest.raises(ValidationError):
        ObserveSettings(targets=many)
    assert len(ObserveSettings(targets=many[:-1]).targets) == OBSERVE_TARGETS_MAX


def test_unknown_keys_are_refused():
    with pytest.raises(ValidationError):
        ObserveTarget(**{**NODE, "password": "x"})


def test_the_store_round_trips_the_group(state_dir):
    db = Database(state_dir.db)
    db.migrate()
    try:
        store = SettingsStore(db)
        store.update("observe", {"targets": [NODE, PVE], "scrape_interval_s": 30}, actor="operator")
        got = store.get("observe")
        assert [t.id for t in got.targets] == ["web-1", "pve-a"]
        assert got.targets[1].address == "pve.example.com:8006"
        assert store.load().observe == got
    finally:
        db.close()


def test_a_release_without_the_group_ignores_its_stored_row(state_dir, monkeypatch):
    """Rollback safety: the store only reads the groups it knows, so an older release skips the ``observe`` row."""
    import stackhull.core.settings as settings_mod

    db = Database(state_dir.db)
    db.migrate()
    try:
        SettingsStore(db).update("observe", {"targets": [NODE]}, actor="operator")
        older = {k: v for k, v in GROUPS.items() if k != "observe"}
        monkeypatch.setattr(settings_mod, "GROUPS", older)
        loaded = {name: SettingsStore(db).get(name) for name in settings_mod.GROUPS}
        assert "observe" not in loaded
        row = db.connection().execute("SELECT value_json FROM settings WHERE key = 'observe'").fetchone()
        assert json.loads(row["value_json"])["targets"][0]["id"] == "web-1"  # kept for a later upgrade
    finally:
        db.close()


def _store_raw(db, value):
    with db.connection() as conn:  # what an older release stored, past the current rules
        conn.execute("UPDATE settings SET value_json = ? WHERE key = 'observe'", (json.dumps(value),))


@pytest.mark.parametrize("old_address", ["169.254.10.20:9100", f"{THIS_NETWORK}:9100", "[::ffff:169.254.1.1]:9100",
                                         "0x7f000001:9100", "224.0.0.1:9100"])  # fmt: skip
def test_a_stored_target_an_older_release_accepted_is_dropped_on_load_and_the_rest_kept(
        state_dir, monkeypatch, caplog, old_address):  # fmt: skip
    """Settings load on every access: one refused stored target must not make the whole load fail."""
    import stackhull.core.settings as settings_mod

    monkeypatch.setattr(settings_mod, "_OBSERVE_DROPPED", set())
    db = Database(state_dir.db)
    db.migrate()
    try:
        store = SettingsStore(db)
        store.update("observe", {"targets": [NODE, PVE]}, actor="operator")
        stored = store.get("observe").model_dump()
        stored["targets"][0]["address"] = old_address
        _store_raw(db, stored)
        caplog.set_level("WARNING")
        loaded = store.load()
        assert [t.id for t in loaded.observe.targets] == ["pve-a"]
        assert "dropping stored target 'web-1'" in caplog.text
        store.load()
        assert caplog.text.count("dropping stored target") == 1  # said once, not at every load
        with pytest.raises(ValidationError):  # a write stays strict
            store.update("observe", {"targets": [{**NODE, "address": old_address}]}, actor="operator")
        store.update("observe", {"scrape_interval_s": 30}, actor="operator")  # other writes still work
        assert [t.id for t in store.get("observe").targets] == ["pve-a"]
    finally:
        db.close()
