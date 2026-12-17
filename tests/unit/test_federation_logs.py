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


def test_off_a_hub_the_job_does_nothing(cli, monkeypatch):
    rt = cli.build()
    _loki(rt)
    rt.store.update("federation", {"role": "spoke"}, actor="operator")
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
