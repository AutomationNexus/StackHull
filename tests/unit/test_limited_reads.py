"""Files an app can write are read up to a limit: by hooks, by the database copy and by the doctor's own readers."""

from __future__ import annotations

import os
import sqlite3
import sys

import pytest
from _hook_helpers import make_ctx

from stackhull.core import limitedread
from stackhull.lifecycle import hookctx
from stackhull.lifecycle.hookctx import READ_MAX, Files

posix = pytest.mark.skipif(sys.platform == "win32", reason="needs links and pipes")


@pytest.fixture
def env(tmp_path):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    ctx, _ = make_ctx()
    ctx.files = Files(ctx, {"config": cfg}, {}, {}, 911, 911)
    return ctx, cfg


def big(path, size):
    """Make a file of ``size`` bytes without writing them."""
    with open(path, "wb") as f:
        f.truncate(size)


def test_a_read_stops_at_the_limit_and_names_file_and_limit(env):
    ctx, cfg = env
    big(cfg / "ok.bin", READ_MAX)
    assert len(ctx.files.read("config", "ok.bin")) == READ_MAX
    big(cfg / "big.xml", READ_MAX + 1)
    with pytest.raises(OSError) as exc:
        ctx.files.read("config", "big.xml")
    assert str(exc.value) == "big.xml is larger than 16 MiB, the most StackHull reads of this file"
    assert len(ctx.files.read("config", "big.xml", max_bytes=READ_MAX + 1)) == READ_MAX + 1


def test_a_file_that_grows_after_its_size_was_read_is_refused(tmp_path, monkeypatch):
    (tmp_path / "f").write_bytes(b"x" * 11)
    real = os.fstat

    class Small:
        def __init__(self, st):
            self.st_mode, self.st_size = st.st_mode, 5

    fd = limitedread.open_regular(tmp_path / "f")
    monkeypatch.setattr(limitedread.os, "fstat", lambda n: Small(real(n)))
    with pytest.raises(limitedread.FileTooLarge):
        limitedread.read_fd(fd, 10, "f")


def test_exists_and_write_do_not_read_a_large_file(env, monkeypatch):
    ctx, cfg = env
    big(cfg / "big.xml", READ_MAX + 1)
    monkeypatch.setattr(hookctx, "read_fd", lambda *a: pytest.fail("the file was read"))
    assert ctx.files.exists("config", "big.xml") is True
    assert ctx.files.write("config", "big.xml", b"new") is True  # a hook can still replace it
    assert (cfg / "big.xml").read_bytes() == b"new"


def test_a_database_may_be_larger_than_a_read(env):
    ctx, cfg = env
    con = sqlite3.connect(cfg / "app.db")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE t (b BLOB)")
    con.commit()
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.execute("INSERT INTO t VALUES (zeroblob(?))", (READ_MAX + (1 << 20),))
    con.commit()
    assert (cfg / "app.db-wal").stat().st_size > READ_MAX  # the row is in the side file only
    assert ctx.files.sqlite_query("config", "app.db", "SELECT length(b) FROM t") == [(READ_MAX + (1 << 20),)]
    con.close()


def test_the_database_copy_has_its_own_limit(env, monkeypatch):
    ctx, cfg = env
    sqlite3.connect(cfg / "app.db").close()
    big(cfg / "app.db", 2 << 20)
    monkeypatch.setattr(hookctx, "SQLITE_MAX", 1 << 20)
    with pytest.raises(OSError, match=r"app\.db is larger than 1 MiB"):
        ctx.files.sqlite_query("config", "app.db", "SELECT 1")


def test_a_database_that_does_not_fit_the_temp_folder_is_refused_before_the_copy(tmp_path, monkeypatch):
    big(tmp_path / "app.db", 1 << 20)
    monkeypatch.setattr(limitedread.shutil, "disk_usage", lambda p: type("U", (), {"free": 10})())
    with pytest.raises(OSError, match="not enough free space"):
        limitedread.copy_fd(limitedread.open_regular(tmp_path / "app.db"), tmp_path / "copy", 4 << 20, "app.db")
    assert (tmp_path / "copy").stat().st_size == 0


def test_a_folder_with_too_many_files_is_refused(env, monkeypatch):
    ctx, cfg = env
    (cfg / "d").mkdir()
    for i in range(4):
        (cfg / "d" / str(i)).touch()
    monkeypatch.setattr(hookctx, "LIST_MAX", 4)
    assert ctx.files.listdir("config", "d") == ["0", "1", "2", "3"]
    monkeypatch.setattr(hookctx, "LIST_MAX", 3)
    with pytest.raises(OSError, match="d holds more than 3 files"):
        ctx.files.listdir("config", "d")


def test_the_mark_reader_of_the_mail_check_stops_at_its_limit(tmp_path):
    from stackhull.apps import stalwart_exchange_check as check

    (tmp_path / "mark").write_text("v1", encoding="ascii")
    assert check._read(tmp_path, "mark") == "v1"
    big(tmp_path / "large", check._MAX + 1)
    assert check._read(tmp_path, "large") is None


@posix
def test_a_link_and_a_pipe_are_refused_without_blocking(tmp_path):
    (tmp_path / "f").write_bytes(b"x")
    (tmp_path / "link").symlink_to(tmp_path / "f")
    os.mkfifo(tmp_path / "pipe")
    for name in ("link", "pipe"):
        with pytest.raises(OSError):
            limitedread.read_regular(tmp_path / name, 10)


@posix
def test_a_linked_folder_below_the_base_is_refused_and_a_linked_base_is_not(tmp_path):
    (tmp_path / "real" / "etc").mkdir(parents=True)
    (tmp_path / "real" / "etc" / "f").write_bytes(b"x")
    (tmp_path / "base").symlink_to(tmp_path / "real")
    (tmp_path / "real" / "link").symlink_to(tmp_path / "real" / "etc")
    (tmp_path / "real" / "etc" / "g").symlink_to(tmp_path / "real" / "etc" / "f")
    before = len(os.listdir("/proc/self/fd")) if os.path.isdir("/proc/self/fd") else 0
    assert limitedread.read_fd(limitedread.open_below(tmp_path / "base", "etc/f"), 10, "f") == b"x"
    for rel in ("link/f", "etc/g"):
        with pytest.raises(OSError):
            limitedread.open_below(tmp_path / "base", rel)
    with pytest.raises(FileNotFoundError):
        limitedread.open_below(tmp_path / "base", "none/f")
    assert not before or len(os.listdir("/proc/self/fd")) == before  # every folder is closed again


def test_a_linked_folder_is_refused_where_folders_cannot_be_opened(tmp_path, monkeypatch):
    (tmp_path / "etc").mkdir()
    (tmp_path / "etc" / "f").write_bytes(b"x")
    monkeypatch.setattr(limitedread.os, "supports_dir_fd", set())
    assert limitedread.read_fd(limitedread.open_below(tmp_path, "etc/f"), 10, "f") == b"x"
    monkeypatch.setattr(limitedread.Path, "is_symlink", lambda self: self.name == "etc")
    with pytest.raises(OSError, match="symbolic link"):
        limitedread.open_below(tmp_path, "etc/f")
