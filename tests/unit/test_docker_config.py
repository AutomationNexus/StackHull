import base64
import json
import os
import stat

import pytest

from stackhull.core import redaction
from stackhull.core.db import Database
from stackhull.core.secrets import SecretStore
from stackhull.core.settings import RegistriesSettings, RegistryEntry, Settings
from stackhull.docker.registry_client import (
    HUB_CONFIG_KEY,
    RegistryError,
    write_docker_config,
)

PASSWORD = "hunter2-very-secret-pw"


@pytest.fixture
def store(state_dir):
    db = Database(state_dir.db)
    db.migrate()
    s = SecretStore(state_dir, db)
    s.set("ghcr.pw", PASSWORD, kind="registry")
    s.set("hub.pw", PASSWORD + "-hub", kind="registry")
    yield s
    db.close()


def settings_for(*entries):
    return Settings(registries=RegistriesSettings(entries=list(entries)))


def read(state_dir):
    return json.loads((state_dir.docker_config / "config.json").read_text())


def test_auths_shape_and_hub_key(state_dir, store):
    s = settings_for(
        RegistryEntry(host="ghcr.io", username="bob", secret="ghcr.pw"),
        RegistryEntry(host="docker.io", username="alice", secret="hub.pw"),
    )
    assert write_docker_config(s, store, state_dir) is True
    data = read(state_dir)
    assert set(data) == {"auths"}  # no credsStore / credHelpers
    assert set(data["auths"]) == {"ghcr.io", HUB_CONFIG_KEY}
    assert base64.b64decode(data["auths"]["ghcr.io"]["auth"]) == f"bob:{PASSWORD}".encode()
    assert base64.b64decode(data["auths"][HUB_CONFIG_KEY]["auth"]) == f"alice:{PASSWORD}-hub".encode()


def test_empty_registry_list_writes_empty_auths(state_dir, store):
    assert write_docker_config(settings_for(), store, state_dir) is True
    assert read(state_dir) == {"auths": {}}


def test_missing_secret_names_secret_not_value(state_dir, store):
    s = settings_for(RegistryEntry(host="ghcr.io", username="bob", secret="absent.pw"))
    with pytest.raises(RegistryError) as e:
        write_docker_config(s, store, state_dir)
    assert e.value.kind == "auth"
    assert "absent.pw" in str(e.value) and PASSWORD not in str(e.value)
    assert not (state_dir.docker_config / "config.json").exists()


def test_unchanged_config_returns_false_and_keeps_mtime(state_dir, store):
    s = settings_for(RegistryEntry(host="ghcr.io", username="bob", secret="ghcr.pw"))
    assert write_docker_config(s, store, state_dir) is True
    target = state_dir.docker_config / "config.json"
    os.utime(target, (1_000_000, 1_000_000))
    assert write_docker_config(s, store, state_dir) is False
    assert target.stat().st_mtime == 1_000_000
    store.set("ghcr.pw", PASSWORD + "2", kind="registry")  # rotation changes the bytes
    assert write_docker_config(s, store, state_dir) is True


def test_auth_string_is_masked_by_redact(state_dir, store):
    s = settings_for(RegistryEntry(host="ghcr.io", username="bob", secret="ghcr.pw"))
    redaction.reset()
    write_docker_config(s, store, state_dir)
    auth = read(state_dir)["auths"]["ghcr.io"]["auth"]
    assert auth not in redaction.redact(f"leaked {auth}")


@pytest.mark.linux
def test_docker_config_mode_0600(state_dir, store):
    s = settings_for(RegistryEntry(host="ghcr.io", username="bob", secret="ghcr.pw"))
    write_docker_config(s, store, state_dir)
    assert stat.S_IMODE((state_dir.docker_config / "config.json").stat().st_mode) == 0o600
    assert stat.S_IMODE(state_dir.docker_config.stat().st_mode) == 0o700
