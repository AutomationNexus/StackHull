import pytest

from stackhull.core import paths
from stackhull.core.paths import DEFAULT_STATE_DIR, ensure_state_tree, state_dir


def _toml(tmp_path, value, name="hull.toml"):
    f = tmp_path / name
    f.write_text(f'state_dir = "{value}"\n', encoding="utf-8")
    return f


def test_env_wins_over_toml_and_toml_over_default(tmp_path):
    toml_dir = (tmp_path / "from_toml").as_posix()
    env_dir = (tmp_path / "from_env").as_posix()
    toml = _toml(tmp_path, toml_dir)
    assert state_dir({"CS_STATE_DIR": env_dir}, toml) == tmp_path / "from_env"
    assert state_dir({}, toml) == tmp_path / "from_toml"
    both = {"HULL_STATE_DIR": (tmp_path / "next").as_posix(), "CS_STATE_DIR": env_dir}
    assert state_dir(both, toml) == tmp_path / "next"
    assert state_dir({"HULL_STATE_DIR": "", "CS_STATE_DIR": env_dir}, toml) == tmp_path / "from_env"
    assert state_dir({}, tmp_path / "missing.toml") == DEFAULT_STATE_DIR


def test_two_differing_state_dir_variables_log_one_warning(tmp_path, caplog, monkeypatch):
    monkeypatch.setattr(paths, "_WARNED", set())
    nxt, now, same = ((tmp_path / n).as_posix() for n in ("next", "now", "same"))
    with caplog.at_level("WARNING", logger="stackhull.core.paths"):
        for _ in range(3):
            assert state_dir({"HULL_STATE_DIR": nxt, "CS_STATE_DIR": now}, tmp_path / "none.toml") == tmp_path / "next"
        state_dir({"HULL_STATE_DIR": same, "CS_STATE_DIR": same}, tmp_path / "none.toml")
    warned = [r.getMessage() for r in caplog.records]
    assert warned == [f"HULL_STATE_DIR={nxt} and CS_STATE_DIR={now} differ; HULL_STATE_DIR is used"]


def test_relative_path_rejected(tmp_path):
    with pytest.raises(ValueError, match="absolute"):
        state_dir({"CS_STATE_DIR": "relative/dir"}, tmp_path / "none.toml")
    with pytest.raises(ValueError, match="absolute"):
        state_dir({}, _toml(tmp_path, "rel"))


def test_default_returned_but_never_created(tmp_path):
    assert state_dir({}, tmp_path / "none.toml") == DEFAULT_STATE_DIR
    assert not DEFAULT_STATE_DIR.exists()


def test_state_dir_fixture_overrides_default(state_dir):
    assert state_dir.root != DEFAULT_STATE_DIR
    assert paths.state_dir() == state_dir.root


def test_tree_created_and_idempotent(state_dir):
    ensure_state_tree()
    for p in (state_dir.secrets, state_dir.docker_config, state_dir.stacks,
              state_dir.jobs, state_dir.locks):
        assert p.is_dir()
    assert state_dir.db == state_dir.root / "hull.db"


def test_the_old_config_file_is_read_when_the_new_one_is_absent(tmp_path, monkeypatch):
    """A host upgraded from the pre-rename release keeps a custom state_dir in cs.toml (H1.3)."""
    _toml(tmp_path, (tmp_path / "custom").as_posix(), "cs.toml")
    new = tmp_path / "hull.toml"
    assert paths.config_source(new) == tmp_path / "cs.toml"
    assert state_dir({}, new) == tmp_path / "custom"
    _toml(tmp_path, (tmp_path / "newer").as_posix(), "hull.toml")
    assert paths.config_source(new) == new  # the new file wins once it exists
    assert state_dir({}, new) == tmp_path / "newer"


def test_adopting_the_config_file_renames_it_atomically(tmp_path):
    old = _toml(tmp_path, (tmp_path / "custom").as_posix(), "cs.toml")
    new = tmp_path / "hull.toml"
    assert paths.adopt_config(new) == new
    assert new.is_file() and not old.exists()
    assert "custom" in new.read_text(encoding="utf-8")
    # idempotent, and a host with both files keeps the new one and leaves the old one alone
    assert paths.adopt_config(new) == new
    old.write_text("state_dir = \"/elsewhere\"\n", encoding="utf-8")
    assert paths.adopt_config(new) == new
    assert old.is_file() and "custom" in new.read_text(encoding="utf-8")
