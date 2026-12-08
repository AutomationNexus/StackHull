import os
import stat

import pytest

from stackhull.core import paths
from stackhull.core.db import Database
from stackhull.core.secrets import SecretStore

pytestmark = pytest.mark.linux


def _mode(p):
    return stat.S_IMODE(p.stat().st_mode)


def test_state_tree_modes(tmp_path, monkeypatch):
    root = tmp_path / "state"
    root.mkdir(mode=0o755)
    os.chmod(root, 0o755)
    (root / "stacks").mkdir(mode=0o755)
    os.chmod(root / "stacks", 0o755)
    monkeypatch.setenv("CS_STATE_DIR", str(root))
    old = os.umask(0o022)
    try:
        tree = paths.ensure_state_tree()
        db = Database(tree.db)
        db.migrate()
        db.connection().execute("CREATE TABLE t(x)")  # leaves -wal/-shm present
        store = SecretStore(tree, db)
        store.set("app.key", "value-0123456789", kind="token")
        store.generate("app.gen", kind="api_key")
        assert _mode(root) == 0o700
        for d in (tree.secrets, tree.docker_config, tree.stacks, tree.jobs, tree.locks):
            assert _mode(d) == 0o700, d
        for suffix in ("", "-wal", "-shm"):
            f = tree.db.with_name(tree.db.name + suffix)
            assert f.exists(), f
            assert _mode(f) == 0o600, f
        for name in ("app.key", "app.gen"):
            assert _mode(tree.secrets / name) == 0o600, name
        db.close()
    finally:
        os.umask(old)
