"""The contract fakes and ``assert_literal_secret`` behave like the real apps where the tests rely on it."""

from __future__ import annotations

import base64
import json

import pytest
from asserts import assert_literal_secret
from fakes.qbittorrent import FakeQbit
from fakes.stalwart_jmap import FakeStalwartJmap
from fakes.servarr import MASK, FakeServarr, QBIT_SCHEMA

from stackhull.links.harvest import ConfEditor, qbit_pbkdf2


@pytest.mark.parametrize("bad", ["", "   ", "env:QBIT_PASSWORD", "${X}", "$(cat /x)"])
def test_assert_literal_secret_rejects_references_and_empties(bad):
    with pytest.raises(AssertionError):
        assert_literal_secret(bad)


def test_assert_literal_secret_accepts_a_literal():
    assert_literal_secret("s3cr3t-value")


def servarr():
    return FakeServarr("/api/v3", "k", "downloadclient", QBIT_SCHEMA)


def test_servarr_fake_requires_the_key_and_masks_secrets():
    fake = servarr()
    assert fake.handle("GET", "/api/v3/downloadclient", {}, None)[0] == 401
    entry = fake.add("x", "QBittorrent", password="pw")
    status, _, body = fake.handle("GET", "/api/v3/downloadclient", {"X-Api-Key": "k"}, None)
    assert status == 200 and MASK in body.decode() and "pw" not in body.decode() and entry["id"] == 1


def test_servarr_fake_put_with_a_masked_value_keeps_the_stored_one():
    fake = servarr()
    fake.add("x", "QBittorrent", password="pw")
    _, _, raw = fake.handle("GET", "/api/v3/downloadclient", {"X-Api-Key": "k"}, None)
    entry = json.loads(raw)[0]
    fake.handle("PUT", "/api/v3/downloadclient/1", {"X-Api-Key": "k"}, json.dumps(entry).encode())
    assert fake.value(1, "password") == "pw" and fake.writes == 1


def test_qbit_fake_login_gate_and_category_conflict():
    qb = FakeQbit(("admin", "pw"))
    assert qb.handle("GET", "/api/v2/app/version", {}, None)[0] == 403
    assert qb.handle("POST", "/api/v2/auth/login", {}, b"username=admin&password=bad")[:3:2] == (401, b"Fails.")
    status, hdr, _ = qb.handle("POST", "/api/v2/auth/login", {}, b"username=admin&password=pw")
    assert status == 204
    cookie = {"Cookie": hdr[0][1].split(";")[0]}
    assert qb.handle("GET", "/api/v2/app/version", cookie, None)[0] == 200
    assert qb.handle("POST", "/api/v2/torrents/createCategory", cookie, b"category=a&savePath=/x")[0] == 200
    assert qb.handle("POST", "/api/v2/torrents/createCategory", cookie, b"category=a&savePath=/x")[0] == 409


def test_qbit_fake_checks_the_conf_hash():
    conf = ConfEditor("[Preferences]\n")
    conf.set(r"WebUI\Username", "admin")
    conf.set(r"WebUI\Password_PBKDF2", '"' + qbit_pbkdf2("pw") + '"')
    qb = FakeQbit(conf=conf.text)
    assert qb.handle("POST", "/api/v2/auth/login", {}, b"username=admin&password=pw")[0] == 204
    assert qb.handle("POST", "/api/v2/auth/login", {}, b"username=admin&password=px")[0] == 401

def test_stalwart_jmap_fake_login_gate_singletons_and_failure_modes():
    fake = FakeStalwartJmap("admin", "pw")
    ok = {"Authorization": "Basic " + base64.b64encode(b"admin:pw").decode()}
    assert fake.handle("GET", "/jmap/session", {}, None)[0] == 401
    assert fake.handle("GET", "/.well-known/jmap", ok, None)[0] == 307
    ref = {"#ids": {"resultOf": "d", "name": "x:Domain/query", "path": "/ids"}}
    call = {"using": ["urn:ietf:params:jmap:core", "urn:stalwart:jmap"],
            "methodCalls": [["x:MtaSts/set", {"update": {"singleton": {"mode": "enforce"}}}, "a"],
                            ["x:MtaSts/get", {"ids": ["singleton"]}, "b"],
                            ["x:Domain/set", {"create": {"n": {"name": "example.com"}}}, "c"],
                            ["x:Domain/query", {}, "d"],
                            ["x:Domain/get", ref, "e"]]}
    status, _, raw = fake.handle("POST", "/jmap/", ok, json.dumps(call).encode())
    out = json.loads(raw)["methodResponses"]
    assert status == 200 and out[1][1]["list"][0]["mode"] == "enforce" and fake.writes == 2
    assert "dnsZoneFile" in out[4][1]["list"][0]
    fake.mode = "5xx"
    assert fake.handle("GET", "/jmap/session", ok, None)[0] == 503
