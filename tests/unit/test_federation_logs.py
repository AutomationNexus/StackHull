"""The hub job that pulls each spoke's logs into the hub's own Loki.

Every site fetch and every Loki push is faked: no test opens a socket. The job is called with a
small stand-in for a ``JobContext`` so the tests exercise ``run`` directly, without a runner.
"""

from __future__ import annotations

from types import SimpleNamespace

from stackhull.lifecycle import federation_logs as mod
from stackhull.lifecycle import records

SITE_A = {"id": "alpha", "name": "Alpha", "target": "https://alpha.example.com"}
SITE_B = {"id": "beta", "name": "Beta", "target": "https://beta.example.com"}
NEXT = "2026-01-01T00:05:00.000000Z"


class Ctx:
    """The slice of ``JobContext`` the job uses."""

    def __init__(self, rt) -> None:
        self.runtime = rt
        self.lines: list[str] = []
        self.acted = False

    def log(self, message: str) -> None:
        self.lines.append(message)

    def check_cancel(self) -> None:
        pass

    def mark_acted(self) -> None:
        self.acted = True


def _hub(rt, sites) -> None:
    rt.store.update("federation", {"role": "hub", "sites": sites}, actor="operator")


def _loki(rt) -> None:
    records.upsert_app(rt.db, "loki", options={}, exposure="internal", auth_mode="sso")
    records.mark_installed(rt.db, "loki", 1)


def _token(rt, site_id: str) -> None:
    rt.secrets.generate(f"federation-{site_id}", kind="api_key")


def _page(items, next_since=NEXT, truncated=False):
    return {"items": items, "next_since": next_since, "truncated": truncated}


def _item(line="hello", ts="1700000000123456789"):
    return {"ts": ts, "site": "alpha", "stream": {"container": "web", "app": "web"}, "line": line}


def _cursor(rt, site_id):
    row = rt.db.connection().execute(
        "SELECT since FROM federation_cursors WHERE site = ?", (site_id,)
    ).fetchone()
    return row["since"] if row is not None else None


def test_one_site_advances_the_cursor_only_after_a_successful_push(cli, monkeypatch):
    rt = cli.build()
    _loki(rt)
    _hub(rt, [SITE_A])
    _token(rt, "alpha")
    fetched, pushed = {}, {}

    def fetch(site, token, since, until, limit):
        fetched.update({"site": site.id, "since": since, "limit": limit})
        return _page([_item()])

    def push(ctx, site_id, items):
        pushed.update({"site": site_id, "items": items})

    monkeypatch.setattr(mod, "_fetch", fetch)
    monkeypatch.setattr(mod, "_push", push)
    assert mod.run(Ctx(rt)) is True
    assert fetched["site"] == "alpha" and fetched["limit"] == mod.PAGE_LIMIT
    assert pushed["site"] == "alpha" and pushed["items"] == [_item()]
    assert _cursor(rt, "alpha") == NEXT


def test_a_failed_push_keeps_the_cursor_and_does_not_count_as_a_change(cli, monkeypatch):
    rt = cli.build()
    _loki(rt)
    _hub(rt, [SITE_A])
    _token(rt, "alpha")
    monkeypatch.setattr(mod, "_fetch", lambda *a, **k: _page([_item()]))

    def boom(ctx, site_id, items):
        raise OSError("loki down")

    monkeypatch.setattr(mod, "_push", boom)
    ctx = Ctx(rt)
    assert mod.run(ctx) is False
    assert _cursor(rt, "alpha") is None
    assert ctx.acted is False  # nothing changed, so no trace an operator must see
    assert any("not collected" in line for line in ctx.lines)


def test_a_failing_site_does_not_stop_the_others_and_keeps_its_cursor(cli, monkeypatch):
    rt = cli.build()
    _loki(rt)
    _hub(rt, [SITE_A, SITE_B])
    _token(rt, "alpha")
    _token(rt, "beta")
    with rt.db.transaction() as conn:
        conn.execute("INSERT INTO federation_cursors (site, since, updated_at) VALUES (?, ?, ?)",
                     ("alpha", "2025-12-31T23:00:00.000000Z", "2025-12-31T23:00:00Z"))  # fmt: skip
    pushed = []

    def fetch(site, token, since, until, limit):
        if site.id == "alpha":
            raise OSError("down")
        return _page([_item()])

    monkeypatch.setattr(mod, "_fetch", fetch)
    monkeypatch.setattr(mod, "_push", lambda ctx, site_id, items: pushed.append(site_id))
    ctx = Ctx(rt)
    assert mod.run(ctx) is True
    assert _cursor(rt, "alpha") == "2025-12-31T23:00:00.000000Z"  # untouched
    assert _cursor(rt, "beta") == NEXT
    assert pushed == ["beta"]
    assert any("alpha" in line and "not collected" in line for line in ctx.lines)


def test_a_site_removed_from_the_roster_loses_its_cursor_row(cli, monkeypatch):
    # Cursors are classified "permanent", so the row for a site the roster no longer lists must be
    # dropped by the job itself; otherwise an old site id would sit in the table forever.
    rt = cli.build()
    _loki(rt)
    _hub(rt, [SITE_A])
    _token(rt, "alpha")
    with rt.db.transaction() as conn:
        conn.execute("INSERT INTO federation_cursors (site, since, updated_at) VALUES (?, ?, ?)",
                     ("gone", "2025-12-31T23:00:00.000000Z", "2025-12-31T23:00:00Z"))  # fmt: skip
    monkeypatch.setattr(mod, "_fetch", lambda site, token, since, until, limit: _page([_item()]))
    monkeypatch.setattr(mod, "_push", lambda ctx, site_id, items: None)
    assert mod.run(Ctx(rt)) is True
    assert _cursor(rt, "alpha") == NEXT
    assert _cursor(rt, "gone") is None


def test_a_missing_token_is_reported_and_the_site_is_skipped(cli, monkeypatch):
    rt = cli.build()
    _loki(rt)
    _hub(rt, [SITE_A, SITE_B])
    _token(rt, "beta")
    called = []

    def fetch(site, token, since, until, limit):
        called.append(site.id)
        return _page([_item()])

    monkeypatch.setattr(mod, "_fetch", fetch)
    monkeypatch.setattr(mod, "_push", lambda ctx, site_id, items: None)
    ctx = Ctx(rt)
    assert mod.run(ctx) is True
    assert called == ["beta"]
    assert _cursor(rt, "alpha") is None
    assert any("alpha" in line and "no token" in line for line in ctx.lines)


def test_off_a_hub_the_job_does_nothing(cli, monkeypatch):
    rt = cli.build()
    _loki(rt)
    rt.store.update("federation", {"role": "spoke"}, actor="operator")
    called = []
    monkeypatch.setattr(mod, "_fetch", lambda *a, **k: called.append(1) or _page([]))
    assert mod.run(Ctx(rt)) is False
    assert called == []


def test_a_hub_without_loki_does_nothing(cli, monkeypatch):
    rt = cli.build()
    _hub(rt, [SITE_A])
    _token(rt, "alpha")
    called = []
    monkeypatch.setattr(mod, "_fetch", lambda *a, **k: called.append(1) or _page([]))
    assert mod.run(Ctx(rt)) is False
    assert called == []


def test_the_push_payload_keeps_labels_and_adds_the_site_and_source():
    streams = mod._payload("alpha", [_item(line="a", ts="1700000000000000002"),
                                     _item(line="b", ts="1700000000000000001")])  # fmt: skip
    assert len(streams) == 1
    stream = streams[0]
    assert stream["stream"] == {"app": "web", "container": "web",
                                "federation_source": "spoke", "site": "alpha"}  # fmt: skip
    # values are ordered by timestamp, whatever order the page arrived in
    assert stream["values"] == [["1700000000000000001", "b"], ["1700000000000000002", "a"]]


def test_the_trigger_exists_only_on_a_hub():
    assert mod._trigger(SimpleNamespace(federation=SimpleNamespace(role="hub"))) is not None
    assert mod._trigger(SimpleNamespace(federation=SimpleNamespace(role="spoke"))) is None
    assert mod._trigger(SimpleNamespace(federation=SimpleNamespace(role="off"))) is None
