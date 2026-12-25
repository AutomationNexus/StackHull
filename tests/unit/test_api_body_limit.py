"""The request body limit: 413 before any login check, by header and by count."""

from __future__ import annotations

import asyncio
import json

import pytest
from _api_helpers import make_api
from starlette.exceptions import HTTPException

from stackhull.api.app import MAX_BODY, BodyLimit
from stackhull.api.hosts import INGEST_LOGS_PATH, INGEST_METRICS_PATH

JSON = {"Content-Type": "application/json"}
BIG = b" " * (MAX_BODY + 1)


def chunks(total=MAX_BODY + 1, size=256 * 1024):
    """A body without a length: the client sends it in chunks."""
    while total > 0:
        yield b" " * min(size, total)
        total -= size


@pytest.fixture
def api(cli, cheap_hash):
    return make_api(cli, apps={"web": {}})


@pytest.mark.parametrize("token", [True, False])
@pytest.mark.parametrize("body", [lambda: BIG, chunks], ids=["content-length", "no length"])
def test_a_too_large_body_is_413_with_and_without_a_login(api, token, body):
    r = api.client(token=token).post("/api/apps/web/install", content=body(), headers=JSON)
    assert r.status_code == 413 and r.json()["code"] == "too_large"
    assert r.headers["x-content-type-options"] == "nosniff"  # the answer passes the outer middleware


def test_a_public_route_has_the_limit_too(api):
    r = api.client(token=False).post("/api/auth/login", content=chunks(), headers=JSON)
    assert r.status_code == 413


def test_a_body_at_the_limit_still_reaches_the_route(api):
    body = json.dumps({"import": "../x.tar"}).encode()
    body += b" " * (MAX_BODY - len(body))
    r = api.client().post("/api/apps/web/install", content=body, headers=JSON)
    assert r.status_code == 422 and r.json()["detail"]["errors"][0]["loc"][-1] == "import"


def test_the_largest_compose_import_still_works(api):
    compose = "services:\n  web:\n    image: example/web:1.0\n"
    compose += "#" + '"' * (256 * 1024 - len(compose) - 1)  # a quote doubles in JSON
    r = api.client().post("/api/custom-apps/import", json={"compose": compose})
    assert r.status_code == 200 and r.json()["services"][0]["service"] == "web"


def test_reading_stops_at_the_limit():
    asked = 0

    async def receive():
        nonlocal asked
        asked += 1
        return {"type": "http.request", "body": b"x" * (MAX_BODY // 2), "more_body": True}

    async def reads_all(scope, receive, send):
        while True:
            await receive()

    with pytest.raises(HTTPException) as exc:
        asyncio.run(BodyLimit(reads_all)({"type": "http", "path": "/api/x", "headers": []}, receive, None))
    assert exc.value.status_code == 413 and asked == 3


@pytest.mark.parametrize("path", [INGEST_METRICS_PATH, INGEST_LOGS_PATH])
def test_the_observe_push_routes_keep_their_own_cap(path):
    seen = []

    async def inner(scope, receive, send):
        seen.append(receive)

    async def receive():
        raise AssertionError("not read here")

    headers = [(b"content-length", str(MAX_BODY + 1).encode())]
    asyncio.run(BodyLimit(inner)({"type": "http", "path": path, "headers": headers}, receive, None))
    assert seen == [receive]
