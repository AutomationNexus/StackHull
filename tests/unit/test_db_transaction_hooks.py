import pytest

from stackhull.core.db import Database


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "hull.db")
    d.migrate()
    yield d
    d.close()


def test_after_commit_runs_only_once_the_commit_succeeded(db):
    calls = []
    with db.transaction(undo=lambda: calls.append("undo"), after_commit=lambda: calls.append("after")):
        assert calls == []
    assert calls == ["after"]


def test_undo_runs_before_the_rollback_and_the_error_propagates(db):
    calls = []

    def undo():
        calls.append(("undo", db.connection().in_transaction))

    with pytest.raises(RuntimeError, match="boom"):
        with db.transaction(undo=undo, after_commit=lambda: calls.append("after")):
            raise RuntimeError("boom")
    assert calls == [("undo", True)]


def test_a_nested_transaction_hands_its_hooks_to_the_outer_one(db):
    calls = []
    with pytest.raises(RuntimeError):
        with db.transaction(undo=lambda: calls.append("outer")):
            with db.transaction(undo=lambda: calls.append("inner"), after_commit=lambda: calls.append("after")):
                pass
            assert calls == []  # the inner block ended, but nothing committed yet
            raise RuntimeError("outer fails")
    assert calls == ["inner", "outer"]  # reverse order, and no after-commit


def test_a_failing_hook_is_logged_and_never_masks_the_outcome(db, caplog):
    def bad():
        raise OSError("disk")

    with db.transaction(after_commit=bad):
        pass
    with pytest.raises(RuntimeError, match="original"):
        with db.transaction(undo=bad):
            raise RuntimeError("original")
    assert caplog.text.count("hook failed: OSError: disk") == 2
    assert db.transaction  # the connection still works
    with db.transaction() as conn:
        conn.execute("SELECT 1")
