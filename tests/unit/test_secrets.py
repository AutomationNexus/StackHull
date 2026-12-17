import json
import logging
import os
import pickle
import re
import sqlite3
import stat

import pytest
from pydantic import BaseModel

from stackhull.core import redaction
from stackhull.core.db import Database
from stackhull.core.secrets import (
    InvalidSecret,
    Secret,
    SecretNotFound,
    SecretStore,
    api_key_conforms,
    generated_value,
)

VALUE = "s3cr3t-value-0123456789"


@pytest.fixture
def db(state_dir):
    d = Database(state_dir.db)
    d.migrate()
    yield d
    d.close()


@pytest.fixture
def store(state_dir, db):
    return SecretStore(state_dir, db)


def test_secret_repr_str_json_never_reveal_value():
    s = Secret("app.key", VALUE)

    class M(BaseModel):
        s: Secret

    for text in (repr(s), str(s), f"{s}", f"{s:>40}", M(s=s).model_dump_json()):
        assert VALUE not in text
    assert repr(s) == "Secret(name='app.key', value='****')"
    assert json.loads(M(s=s).model_dump_json()) == {"s": "****"}
    assert s.reveal() == VALUE
    with pytest.raises(TypeError):
        json.dumps({"s": s})
    with pytest.raises(TypeError):
        pickle.dumps(s)
    with pytest.raises(TypeError):
        hash(s)
    assert s == Secret("other", VALUE)
    assert s != Secret("app.key", VALUE + "x")


def test_set_get_round_trip_and_file_content(store, state_dir):
    store.set("app.key", VALUE, kind="api_key", owner_app="app")
    assert store.get("app.key").reveal() == VALUE
    assert (state_dir.secrets / "app.key").read_bytes() == VALUE.encode()
    assert store.exists("app.key")
    [meta] = store.list()
    assert (meta.name, meta.kind, meta.owner_app, meta.rotated_at) == (
        "app.key",
        "api_key",
        "app",
        None,
    )
    assert VALUE not in repr(meta)


def test_rotated_at_updated_and_created_at_kept(store):
    store.set("app.key", VALUE, kind="token")
    created = store.list()[0].created_at
    store.set("app.key", VALUE + "2", kind="token")
    meta = store.list()[0]
    assert meta.rotated_at is not None
    assert meta.created_at == created
    assert store.get("app.key").reveal() == VALUE + "2"


@pytest.mark.parametrize(
    "name", ["../x", "a/b", "a\\b", "Upper", ".hidden", "a..b", "", "-lead", "x" * 129]
)
def test_name_validation_rejects(store, name):
    with pytest.raises(InvalidSecret):
        store.set(name, VALUE, kind="token")
    with pytest.raises(InvalidSecret):
        store.get(name)


@pytest.mark.parametrize("value", ["a\0bcdefgh", "abc\ndef", "abc\rdef", ""])
def test_bad_values_rejected(store, value):
    with pytest.raises(InvalidSecret):
        store.set("app.key", value, kind="token")
    assert not store.exists("app.key")


def test_bad_kind_rejected(store):
    with pytest.raises(InvalidSecret):
        store.set("app.key", VALUE, kind="nope")


def test_store_errors_never_contain_value(store):
    with pytest.raises(InvalidSecret) as e:
        store.set("app.key", "line1\n" + VALUE, kind="token")
    assert VALUE not in str(e.value)
    with pytest.raises(InvalidSecret) as e:
        store.set("app.key", VALUE, kind="bogus")
    assert VALUE not in str(e.value)
    with pytest.raises(SecretNotFound):
        store.get("missing")


def test_failed_index_write_removes_new_file(store, state_dir, db):
    db.connection().execute("DROP TABLE secrets_index")
    with pytest.raises(Exception, match="secrets_index"):
        store.set("app.key", VALUE, kind="token")
    assert not (state_dir.secrets / "app.key").exists()


def test_failed_index_write_restores_old_value_on_rotation(store, db):
    store.set("app.key", VALUE, kind="token")
    db.connection().execute("DROP TABLE secrets_index")
    with pytest.raises(Exception, match="secrets_index"):
        store.set("app.key", VALUE + "2", kind="token")
    assert store.get("app.key").reveal() == VALUE


def test_delete_removes_row_and_file(store):
    store.set("app.key", VALUE, kind="token")
    assert store.delete("app.key") is True
    assert store.list() == [] and not store.exists("app.key")
    assert store.delete("app.key") is False


def test_a_stamped_delete_removes_only_the_write_it_was_taken_from(store):
    assert store.stamp("app.key") is None
    first = store.set("app.key", VALUE, kind="token")
    assert first == store.stamp("app.key") and VALUE not in first and str(len(VALUE)) not in first.split(":")
    same_length = VALUE[::-1]  # a new file renamed into place: a new stamp, whatever the length
    assert len(same_length) == len(VALUE) and same_length != VALUE
    second = store.set("app.key", same_length, kind="token")
    assert second != first
    assert store.delete("app.key", stamp=first) is False
    assert store.get("app.key").reveal() == same_length
    assert store.delete("app.key", stamp=second) is True
    assert not store.exists("app.key") and store.list() == []


def test_verify_reports_orphans_both_ways(store, state_dir):
    assert store.verify().ok
    store.set("a.one", VALUE, kind="token")
    store.set("a.two", VALUE, kind="token")
    (state_dir.secrets / "stray").write_text("x")
    (state_dir.secrets / "a.two").unlink()
    r = store.verify()
    assert (r.orphan_files, r.missing_files, r.ok) == (["stray"], ["a.two"], False)


def test_verify_skips_the_backup_key_but_not_a_foreign_file(store, state_dir):
    """The secrets/backups.key has no index row by design; a stray file still fails."""
    from stackhull.backups import keys

    assert keys.NAME in SecretStore.NON_INDEX_FILES
    assert store.verify().ok  # no key yet (no admin): not a failure either
    (state_dir.secrets / keys.NAME).write_bytes(b"\0" * keys.SIZE)  # synthetic, not a real key
    r = store.verify()
    assert (r.orphan_files, r.missing_files, r.ok) == ([], [], True)
    (state_dir.secrets / "stray").write_text("x")
    r = store.verify()
    assert (r.orphan_files, r.missing_files, r.ok) == (["stray"], [], False)


def test_generate_length_and_alphabet(store):
    s = store.generate("app.gen", kind="api_key", nbytes=24)
    assert len(s.reveal()) == 32  # token_hex(16): the shape exportarr accepts
    alphabet = set("0123456789abcdef")
    assert set(s.reveal()) <= alphabet
    assert store.get("app.gen") == s
    assert store.generate("app.gen2", kind="api_key") != s


def test_every_generated_api_key_is_one_exportarr_accepts():
    for nbytes in (8, 24, 32):
        value = generated_value("api_key", nbytes)
        assert len(value) == 32 and re.fullmatch(r"[0-9a-f]{32}", value)
        assert api_key_conforms(value)  # the nbytes argument never changes an api_key's shape


def test_password_and_token_generation_keeps_the_url_safe_form(store):
    for kind in ("password", "token", "registry"):
        value = store.generate(f"app.{kind}", kind=kind).reveal()
        assert len(value) == 43  # token_urlsafe(32)
        alphabet = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
        assert set(value) <= alphabet


@pytest.mark.parametrize(("value", "ok"), [
    ("a" * 20, True), ("a" * 32, True), ("A1" * 10, True),
    ("a" * 19, False), ("a" * 33, False), ("a" * 31 + "-", False), ("a" * 31 + "_", False),
    ("", False), (None, False),
])  # fmt: skip
def test_api_key_conforms_is_exactly_20_to_32_letters_or_digits(value, ok):
    assert api_key_conforms(value) is ok


def test_every_value_is_registered_for_redaction(store):
    store.set("app.a", VALUE, kind="token")
    assert VALUE not in redaction.redact(f"leak {VALUE}")
    redaction.reset()
    assert store.get("app.a").reveal() == VALUE
    assert VALUE not in redaction.redact(f"leak {VALUE}")
    redaction.reset()
    gen = store.generate("app.b", kind="token").reveal()
    assert gen not in redaction.redact(f"leak {gen}")


def test_short_value_warns_without_value(store, caplog):
    with caplog.at_level(logging.WARNING, logger="stackhull.core.secrets"):
        store.set("app.short", "xqz", kind="password")
    assert "app.short" in caplog.text
    assert "xqz" not in caplog.text


def test_get_tightens_wide_file(store, state_dir):
    if os.name != "posix":
        pytest.skip("POSIX modes")
    store.set("app.key", VALUE, kind="token")
    os.chmod(state_dir.secrets / "app.key", 0o644)
    store.get("app.key")
    assert stat.S_IMODE((state_dir.secrets / "app.key").stat().st_mode) == 0o600



def _other_writer_is_locked_out(state_dir) -> bool:
    """Whether another connection (another process) is refused the database write lock right now."""
    other = sqlite3.connect(state_dir.db, timeout=0)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.execute("ROLLBACK")
        return False
    except sqlite3.OperationalError:
        return True
    finally:
        other.close()


def test_a_write_and_a_stamped_delete_change_the_file_under_the_database_write_lock(store, state_dir, monkeypatch):
    """No write from another process can land between a stamped delete's check and its removal."""
    import stackhull.core.secrets as mod

    seen = []
    real_write, real_bury = mod.atomic_write, store._bury
    monkeypatch.setattr(mod, "atomic_write", lambda *a, **k: (seen.append(_other_writer_is_locked_out(state_dir)),
                                                               real_write(*a, **k))[1])
    monkeypatch.setattr(store, "_bury", lambda *a: (seen.append(_other_writer_is_locked_out(state_dir)),
                                                    real_bury(*a))[1])
    stamp = store.set("app.key", VALUE, kind="token")
    assert len(stamp) == 32 and store.stamp("app.key") == stamp
    assert store.delete("app.key", stamp=stamp) is True
    assert seen == [True, True]


def test_a_stamped_delete_keeps_a_write_made_through_another_connection(store, state_dir):
    """Another process (its own Database connection) writing the same name after us is never removed."""
    mine = store.set("app.key", VALUE, kind="token")
    other_db = Database(state_dir.db)
    try:
        theirs = SecretStore(state_dir, other_db).set("app.key", VALUE + "2", kind="token")
    finally:
        other_db.close()
    assert store.stamp("app.key") == theirs != mine
    assert store.delete("app.key", stamp=mine) is False
    assert store.get("app.key").reveal() == VALUE + "2"


def _fail_commit_on(db, event: str) -> None:
    """Make the next COMMIT after ``event`` on secrets_index fail (a deferred foreign key left unresolved)."""
    db.connection().executescript(
        "CREATE TABLE t_parent(id INTEGER PRIMARY KEY);"
        "CREATE TABLE t_child(pid INTEGER REFERENCES t_parent(id) DEFERRABLE INITIALLY DEFERRED);"
        f"CREATE TRIGGER t_fail AFTER {event} ON secrets_index BEGIN INSERT INTO t_child VALUES (42); END;"
    )


def test_a_failed_commit_on_rotation_restores_the_old_value_and_its_stamp(store, db):
    old = store.set("app.key", VALUE, kind="token")
    _fail_commit_on(db, "UPDATE")
    with pytest.raises(sqlite3.IntegrityError):
        store.set("app.key", VALUE + "2", kind="token")
    assert store.get("app.key").reveal() == VALUE and store.stamp("app.key") == old
    db.connection().execute("DROP TRIGGER t_fail")
    assert store.delete("app.key", stamp=old) is True and not store.exists("app.key")


def test_a_failed_commit_on_a_first_write_removes_the_file(store, db, state_dir):
    _fail_commit_on(db, "INSERT")
    with pytest.raises(sqlite3.IntegrityError):
        store.set("app.key", VALUE, kind="token")
    assert not store.exists("app.key") and store.list() == []
    assert [p.name for p in state_dir.secrets.iterdir() if p.name.startswith(".app.key")] == []


@pytest.mark.parametrize("stamped", [True, False])
def test_a_failed_commit_on_delete_puts_the_file_back(store, db, state_dir, stamped):
    stamp = store.set("app.key", VALUE, kind="token")
    _fail_commit_on(db, "DELETE")
    with pytest.raises(sqlite3.IntegrityError):
        store.delete("app.key", stamp=stamp if stamped else None)
    assert store.get("app.key").reveal() == VALUE and store.stamp("app.key") == stamp
    assert [p.name for p in state_dir.secrets.iterdir() if p.name.startswith(".")] == []
    assert store.verify().ok


def test_a_delete_leaves_no_moved_aside_file(store, state_dir):
    store.set("app.key", VALUE, kind="token")
    assert store.delete("app.key") is True
    assert list(state_dir.secrets.iterdir()) == []


def test_a_stamp_from_before_the_write_ids_never_deletes(store):
    store.set("app.key", VALUE, kind="token")
    assert store.delete("app.key", stamp="1234:1700000000000000000") is False
    assert store.exists("app.key")


def test_migration_2210_gives_existing_rows_distinct_write_ids(tmp_path):
    from stackhull.core.db import load_migrations

    d = Database(tmp_path / "hull.db")
    try:
        d.migrate([m for m in load_migrations() if m[0] < 2210])
        conn = d.connection()
        for n in ("a.one", "a.two"):
            conn.execute("INSERT INTO secrets_index(name, kind, created_at) VALUES (?, 'token', '2026-01-01')", (n,))
        assert d.migrate() == [2210, 2220, 2221, 2222]
        ids = [r[0] for r in conn.execute("SELECT write_id FROM secrets_index ORDER BY name")]
        assert len(set(ids)) == 2 and all(len(i) == 32 for i in ids)
    finally:
        d.close()


def test_a_failed_index_write_inside_a_caught_nested_call_restores_the_file(store, db):
    old = store.set("app.key", VALUE, kind="token")
    db.connection().execute(
        "CREATE TRIGGER t_fail BEFORE UPDATE ON secrets_index BEGIN SELECT RAISE(ABORT, 'no'); END")
    with db.transaction():
        with pytest.raises(sqlite3.IntegrityError):
            store.set("app.key", VALUE + "2", kind="token")
    assert store.get("app.key").reveal() == VALUE and store.stamp("app.key") == old


def _crash_mid_delete(state_dir, name: str, suffix: str = "0123456789abcdef", mtime_ns: int | None = None) -> None:
    """Leave the file as a delete moves it aside, as if the process died before removing it."""
    tomb = state_dir.secrets / f".{name}.del-{suffix}"
    (state_dir.secrets / name).rename(tomb)
    if mtime_ns is not None:
        os.utime(tomb, ns=(mtime_ns, mtime_ns))


def test_an_interrupted_delete_that_never_committed_gets_its_file_back(store, state_dir):
    stamp = store.set("app.key", VALUE, kind="token")
    _crash_mid_delete(state_dir, "app.key")
    r = store.verify()
    assert (r.missing_files, r.interrupted_deletes, r.ok) == (["app.key"], ["app.key"], False)
    assert store.recover_interrupted_deletes() == ["app.key"]
    assert store.get("app.key").reveal() == VALUE and store.stamp("app.key") == stamp
    assert store.verify().ok and [p.name for p in state_dir.secrets.iterdir()] == ["app.key"]


def test_an_interrupted_delete_that_committed_loses_its_copy(store, state_dir, db):
    store.set("app.key", VALUE, kind="token")
    _crash_mid_delete(state_dir, "app.key")
    db.connection().execute("DELETE FROM secrets_index WHERE name='app.key'")
    assert store.recover_interrupted_deletes() == ["app.key"]
    assert list(state_dir.secrets.iterdir()) == [] and store.verify().ok


def test_a_newer_file_wins_over_a_moved_aside_copy(store, state_dir):
    store.set("app.key", VALUE, kind="token")
    _crash_mid_delete(state_dir, "app.key")
    store.set("app.key", VALUE + "2", kind="token")
    assert store.recover_interrupted_deletes() == ["app.key"]
    assert store.get("app.key").reveal() == VALUE + "2" and store.verify().ok


def test_with_two_copies_the_newest_comes_back_and_the_older_goes(store, state_dir):
    store.set("app.key", "old-" + VALUE, kind="token")
    # The newer copy sorts first by name, the older one last: the choice must follow the write time, not the name.
    _crash_mid_delete(state_dir, "app.key", "ffffffffffffffff", mtime_ns=1_000_000_000_000_000_000)
    stamp = store.set("app.key", VALUE, kind="token")
    _crash_mid_delete(state_dir, "app.key", "0000000000000000", mtime_ns=2_000_000_000_000_000_000)
    assert store.verify().interrupted_deletes == ["app.key"]
    assert store.recover_interrupted_deletes() == ["app.key"]
    assert store.get("app.key").reveal() == VALUE and store.stamp("app.key") == stamp
    assert [p.name for p in state_dir.secrets.iterdir()] == ["app.key"] and store.verify().ok


def test_a_copy_that_cannot_be_moved_does_not_stop_the_others(store, state_dir, monkeypatch):
    store.set("a.key", VALUE, kind="token")
    store.set("b.key", VALUE, kind="token")
    _crash_mid_delete(state_dir, "a.key")
    _crash_mid_delete(state_dir, "b.key")
    real = os.replace

    def flaky(src, dst):
        if os.path.basename(dst) == "a.key":
            raise PermissionError(13, "Permission denied")
        return real(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    assert store.recover_interrupted_deletes() == ["b.key"]
    assert store.get("b.key").reveal() == VALUE and store.verify().interrupted_deletes == ["a.key"]


def test_a_moved_aside_file_with_an_invalid_name_is_neither_touched_nor_reported(store, state_dir):
    odd = state_dir.secrets / ".BAD NAME.del-0123456789abcdef"
    odd.write_text("x")
    assert store.recover_interrupted_deletes() == [] and store.verify().interrupted_deletes == []
    assert odd.exists()


def test_recovery_ignores_other_dot_files(store, state_dir):
    (state_dir.secrets / ".app.key.tmp-abc").write_text("x")
    (state_dir.secrets / ".notes").write_text("x")
    assert store.recover_interrupted_deletes() == [] and store.verify().ok
