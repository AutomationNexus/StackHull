import os
import stat

import pytest
from _render_helpers import ctx, manifest, templates

from stackhull.core.db import Database
from stackhull.core.secrets import SecretStore
from stackhull.render import stack as stack_mod
from stackhull.render.compose import render_app
from stackhull.render.files import RenderError
from stackhull.render.stack import write_stack

SECRETS = ("api_key", "db_pass", "token")


@pytest.fixture
def store(state_dir):
    db = Database(state_dir.db)
    db.migrate()
    s = SecretStore(state_dir, db)
    for n in SECRETS:
        s.set(f"goldenfix.{n}", f"value-{n}-0123456789", kind="token")
    yield s
    db.close()


def go(state_dir, store, tpl=None, **over):
    m = manifest()
    r = render_app(m, ctx(**over), templates() if tpl is None else tpl)
    return write_stack(r, m, store, state_dir, files_gid=os.getgid() if hasattr(os, "getgid") else 0)


def stack_dir(state_dir):
    return state_dir.stacks / "goldenfix"


@pytest.mark.linux
def test_stack_files_mode_0600(state_dir, store):
    old = os.umask(0o022)
    try:
        go(state_dir, store)
    finally:
        os.umask(old)
    mode = lambda p: stat.S_IMODE(p.stat().st_mode)  # noqa: E731
    assert mode(stack_dir(state_dir)) == 0o700
    assert mode(stack_dir(state_dir) / "compose.yml") == 0o600
    assert mode(stack_dir(state_dir) / ".env") == 0o600


@pytest.mark.linux
def test_files_dir_modes_and_group(state_dir, store):
    go(state_dir, store)
    files = stack_dir(state_dir) / "files"
    mode = lambda p: stat.S_IMODE(p.stat().st_mode)  # noqa: E731
    assert mode(files) == 0o750 and mode(files / "conf") == 0o750
    assert mode(files / "conf" / "app.conf") == 0o640
    if os.geteuid() != 0:
        pytest.skip("group ownership is only set when running as root")
    assert (files / "entrypoint.sh").stat().st_gid == os.getgid()


def test_env_content_and_templates_get_real_values(state_dir, store):
    go(state_dir, store)
    env = (stack_dir(state_dir) / ".env").read_text()
    assert "HULL_SECRET__API_KEY='value-api_key-0123456789'\n" in env
    assert env.splitlines()[0].startswith("#")
    conf = (stack_dir(state_dir) / "files" / "conf" / "app.conf").read_text()
    assert "db_pass = value-db_pass-0123456789" in conf


def test_write_order(state_dir, store, monkeypatch):
    order = []
    real = stack_mod.atomic_write

    def spy(path, data, mode=0o600):
        order.append(path.name)
        real(path, data, mode)

    monkeypatch.setattr(stack_mod, "atomic_write", spy)
    go(state_dir, store)
    assert order.index(".env") < order.index("compose.yml")
    assert order[-1] == "compose.yml"
    assert order.index("app.conf") < order.index(".env")


def test_second_write_changes_nothing(state_dir, store):
    first = go(state_dir, store)
    assert first.changed and first.compose_changed and first.env_changed and first.files_changed
    paths = [p for p in stack_dir(state_dir).rglob("*") if p.is_file()]
    mtimes = {p: p.stat().st_mtime_ns for p in paths}
    second = go(state_dir, store)
    assert not second.changed
    assert {p: p.stat().st_mtime_ns for p in paths} == mtimes


def test_missing_secret_writes_nothing(state_dir, store):
    store.delete("goldenfix.token")
    with pytest.raises(RenderError, match="goldenfix.token is not set"):
        go(state_dir, store)
    assert not stack_dir(state_dir).exists()
    store.set("goldenfix.token", "back-0123456789", kind="token")
    store.delete("goldenfix.api_key")
    with pytest.raises(RenderError, match="goldenfix.api_key is not set"):
        go(state_dir, store)
    assert not stack_dir(state_dir).exists()


def test_stale_files_removed_and_dirs_pruned(state_dir, store):
    go(state_dir, store)
    tpl = {k: v for k, v in templates().items() if not k.startswith("conf/")}
    res = go(state_dir, store, tpl=tpl)
    assert res.files_changed
    files = stack_dir(state_dir) / "files"
    assert not (files / "conf").exists() and (files / "entrypoint.sh").exists()


def test_symlink_under_stack_dir_raises(state_dir, store, tmp_path):
    go(state_dir, store)
    link = stack_dir(state_dir) / "files" / "evil"
    try:
        link.symlink_to(tmp_path, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("cannot create symlinks here")
    with pytest.raises(RenderError, match="symlink"):
        go(state_dir, store)


def test_quote_in_secret_rejected_without_leaking(state_dir, store):
    store.set("goldenfix.api_key", "bad'value-0123456789", kind="token")
    with pytest.raises(RenderError) as exc:
        go(state_dir, store)
    assert "bad'value" not in str(exc.value) and "goldenfix.api_key" in str(exc.value)
    assert not stack_dir(state_dir).exists()


def test_files_changed_alone_when_only_template_output_changes(state_dir, store):
    go(state_dir, store)
    # the token is only used by a template, so rotating it changes files/ and nothing else
    store.set("goldenfix.token", "rotated-0123456789", kind="token")
    res = go(state_dir, store)
    assert res.files_changed and not res.compose_changed and not res.env_changed


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits only")
def test_a_wrong_env_mode_is_repaired_without_touching_bytes_or_mtime(state_dir, store):
    go(state_dir, store)
    env = stack_dir(state_dir) / ".env"
    before = (env.read_bytes(), env.stat().st_mtime_ns)
    os.chmod(env, 0o644)
    res = go(state_dir, store)
    assert not res.changed  # a mode-only repair is never a content change: no restart
    assert (env.read_bytes(), env.stat().st_mtime_ns) == before
    assert stat.S_IMODE(env.stat().st_mode) == 0o600


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits only")
def test_a_wrong_files_mode_is_repaired_without_touching_bytes_or_mtime(state_dir, store):
    go(state_dir, store)
    conf = stack_dir(state_dir) / "files" / "conf" / "app.conf"
    before = (conf.read_bytes(), conf.stat().st_mtime_ns)
    os.chmod(conf, 0o644)
    res = go(state_dir, store)
    assert not res.changed and not res.files_changed
    assert (conf.read_bytes(), conf.stat().st_mtime_ns) == before
    assert stat.S_IMODE(conf.stat().st_mode) == 0o640


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits only")
def test_a_correct_mode_is_left_alone(state_dir, store):
    go(state_dir, store)
    conf = stack_dir(state_dir) / "files" / "conf" / "app.conf"
    before = conf.stat().st_mtime_ns
    assert not go(state_dir, store).changed
    assert conf.stat().st_mtime_ns == before and stat.S_IMODE(conf.stat().st_mode) == 0o640


def test_hook_names_ignore_absolute_and_dotdot_entries(state_dir, store):
    go(state_dir, store)
    (stack_dir(state_dir) / ".hook-files").write_text(
        "/etc/passwd\n../outside\nkept.conf\n", encoding="utf-8"
    )
    assert stack_mod.hook_names(stack_dir(state_dir)) == {"kept.conf"}


def test_a_normal_hook_entry_preserves_its_file_and_a_bad_one_preserves_nothing(state_dir, store):
    go(state_dir, store)
    files = stack_dir(state_dir) / "files"
    (files / "kept.conf").write_text("hook-owned", encoding="utf-8")
    (stack_dir(state_dir) / ".hook-files").write_text(
        "/etc/passwd\n../outside\nkept.conf\n", encoding="utf-8"
    )
    tpl = {k: v for k, v in templates().items() if not k.startswith("conf/")}
    res = go(state_dir, store, tpl=tpl)
    assert res.files_changed
    assert (files / "kept.conf").exists() and not (files / "conf").exists()
