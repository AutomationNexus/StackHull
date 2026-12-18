"""Push-token lifetime, https-only push URLs, the read-only agents field and after-commit settings listeners."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from stackhull.core.db import Database
from stackhull.core.settings import FederationSettings, ObserveAgent, SettingsStore
from stackhull.observe import auth, registry, tokens

AGENT = {"id": "pve-a", "name": "pve-a", "kind": "node", "site": "pve-a"}


@pytest.fixture
def store(tmp_path):
    db = Database(tmp_path / "hull.db")
    db.migrate()
    yield SettingsStore(db)
    db.close()


def _auth(store, token):
    return auth.resolve(store.db, f"Bearer {token}", [a.id for a in store.get("observe").agents])


def test_a_token_never_outlives_its_agent_even_when_the_id_comes_back(store):
    registry.add(store, AGENT, actor="operator")
    old = tokens.mint(store.db, "pve-a")
    assert _auth(store, old.token) == "pve-a"
    assert registry.retire(store, "PVE-A", actor="operator") == (True, 1)  # the id is matched case-insensitively
    registry.add(store, AGENT, actor="operator")
    assert _auth(store, old.token) is None
    fresh = tokens.mint(store.db, "pve-a")
    assert _auth(store, fresh.token) == "pve-a"


def test_a_token_of_an_agent_dropped_at_load_does_not_revive_on_re_add(store):
    registry.add(store, AGENT, actor="operator")
    old = tokens.mint(store.db, "pve-a")
    with store.db.transaction() as conn:  # as if a later build's rules refused the stored agent
        conn.execute("UPDATE settings SET value_json = ? WHERE key = 'observe'", ('{"agents": [{"id": "pve-a"}]}',))
    assert store.get("observe").agents == [] and _auth(store, old.token) is None
    registry.add(store, AGENT, actor="operator")
    assert _auth(store, old.token) is None


def test_remove_is_one_transaction(store, monkeypatch):
    registry.add(store, AGENT, actor="operator")
    tokens.mint(store.db, "pve-a")

    def boom(db, agent_id):
        raise RuntimeError("cut off")

    monkeypatch.setattr(registry.state, "forget", boom)
    with pytest.raises(RuntimeError):
        registry.retire(store, "pve-a", actor="operator")
    assert [a.id for a in store.get("observe").agents] == ["pve-a"]
    assert len(tokens.list_tokens(store.db, "pve-a", include_revoked=False)) == 1


@pytest.mark.parametrize("url", ["http://hub.example.com", "http://10.0.0.5:8443"])
def test_push_urls_must_be_https(url):
    with pytest.raises(ValidationError):
        FederationSettings(role="spoke", hub_url=url)
    with pytest.raises(ValidationError):
        ObserveAgent.model_validate({**AGENT, "ingest_url": url})
    assert FederationSettings(role="spoke", hub_url="https://hub.example.com").hub_url == "https://hub.example.com"


def test_listeners_run_after_the_outer_commit_only(store):
    seen = []
    store.add_listener(lambda group, keys, actor: seen.append((group, keys, store.db.connection().in_transaction)))
    with pytest.raises(RuntimeError), store.db.transaction():
        store.update("observe", {"agent_silent_s": 300}, actor="operator")
        raise RuntimeError("rolled back")
    assert seen == []
    with store.db.transaction():
        store.update("observe", {"agent_silent_s": 300}, actor="operator")
        assert seen == []
    assert seen == [("observe", ["agent_silent_s"], False)]


@pytest.mark.parametrize("url", ["https://hub\\evil.example.com", "https://hub.example.com\\", "https://hub example.com",
                                 "https://hub_x.example.com", "https://[2001:db8::1%25eth0]", "https://-hub.example.com",
                                 "https://hub..example.com", "https://hub.exa\nmple.com", "https://h\tub.example.com",
                                 "https://hub.ex\rample.com","https://hub.exa\x7fmple.com"])  # fmt: skip
def test_push_urls_refuse_odd_host_characters_and_say_https(url):
    with pytest.raises(ValidationError) as exc:
        FederationSettings(role="spoke", hub_url=url)
    assert "must be an https:// URL" in str(exc.value) and "http:// or" not in str(exc.value)
    with pytest.raises(ValidationError):
        ObserveAgent.model_validate({**AGENT, "ingest_url": url})


@pytest.mark.parametrize("url", ["https://hub.example.com:8443", "https://10.0.0.5", "https://[2001:db8::1]:8443",
                                 "https://Hub.Example.com."])  # fmt: skip
def test_push_urls_accept_names_and_addresses(url):
    assert FederationSettings(role="spoke", hub_url=url).hub_url == url


def test_a_stored_hub_url_the_rules_refuse_is_dropped_on_load_not_fatal(store, caplog, monkeypatch):
    import json

    from stackhull.core import settings

    monkeypatch.setattr(settings, "_HUB_URL_DROPPED", set())  # the warning is once per process

    with store.db.transaction() as conn:
        conn.execute("INSERT INTO settings(key, value_json, updated_at) VALUES ('federation', ?, 'x')",
                     (json.dumps({"role": "spoke", "hub_url": "https://hub\\evil.example.com", "push_logs": False}),))
    with caplog.at_level("WARNING"):
        fed = store.load().federation
    assert (fed.role, fed.hub_url, fed.push_logs) == ("spoke", None, False)
    assert "dropping the stored hub_url" in caplog.text and "evil" not in caplog.text
    with pytest.raises(ValidationError):  # a write stays strict
        store.update("federation", {"hub_url": "https://hub\\evil.example.com"}, actor="operator")
    store.update("federation", {"hub_url": "https://hub.example.com"}, actor="operator")
    assert store.load().federation.hub_url == "https://hub.example.com"
