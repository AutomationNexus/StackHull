"""``cs adopt``: the app links are synced through the running service and checked when an adoption finishes."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from _adopt_helpers import build
from stackhull.adopt.apply import AdoptError, LinksBroken, apply
from stackhull.adopt.ledger import Ledger
from stackhull.adopt.resume import resume
from stackhull.cli import adopt_links
from stackhull.cli.client import CallTimeout, DaemonDown
from stackhull.cli.commands import _common, adoption
from stackhull.links.reconcile import JOIN_DEFERRED


def _row(consumer, provider, status, *, mode="auto", error=None, hint=None, cap="indexer"):
    return {"id": 1, "consumer": consumer, "provider": provider, "capability": cap, "mode": mode,
            "status": status, "last_error": error, "hint": hint, "last_sync": None, "last_writes": 0}  # fmt: skip


BROKEN = [_row("sonarr", "prowlarr", "ok"),
          _row("qbittorrent", "radarr", "error", cap="webhook-sink", error="radarr returned 401")]  # fmt: skip
INTENDED = [
    _row("sonarr", "prowlarr", "ok"),
    _row("radarr", "prowlarr", "checklist", error="set the API key in Prowlarr first"),
    _row("lidarr", "prowlarr", "pending", error=JOIN_DEFERRED, hint="Redeploy the consumer"),
    _row("readarr", "prowlarr", "pending"),  # created, not attempted yet
    _row("bazarr", "sonarr", "error", mode="manual", error="the operator's own entry"),
    _row("bazarr", "radarr", "inactive", mode="off"),
]


class FakeClient:
    """The local API: queues the sync job, answers its status in turn, then lists the links."""

    def __init__(self, rows, statuses=("running", "succeeded"), error=None):
        self.rows, self.statuses, self.error = rows, list(statuses), error
        self.posted: list[tuple[str, dict]] = []

    def post(self, path, body=None):
        self.posted.append((path, body))
        return {"job_id": 7}

    def get(self, path):
        if path == "/api/links":
            return self.rows
        status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        if isinstance(status, Exception):
            raise status
        return {"status": status, "error": self.error}


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(adopt_links, "_sleep", lambda s: None)


def _check(client):
    return lambda out: adopt_links.check(lambda: client, out)


def _apply(host, links):
    return apply(layout=host.layout, root=host.run_root, systemd=host.systemd, docker=host.docker,
                 health=lambda port: True, out=host.say, links=links)  # fmt: skip


def test_a_broken_link_fails_the_adoption_but_leaves_it_applied(tmp_path):
    host = build(tmp_path)
    client = FakeClient(BROKEN)
    with pytest.raises(LinksBroken, match="cs links sync") as err:
        _apply(host, _check(client))
    assert isinstance(err.value, AdoptError)  # the CLI maps it to a non-zero exit
    assert Ledger.newest(host.run_root).state == "applied"
    assert client.posted == [("/api/links/sync-all", {})]
    text = "\n".join(host.out)
    assert "qbittorrent ← radarr (webhook-sink): error — radarr returned 401" in text
    assert "1 of 2 broken" in text and "`cs links sync`" in text
    assert text.index("adoption complete") < text.index("1 of 2 broken")


def test_intended_states_only_warn_and_the_adoption_succeeds(tmp_path):
    host = build(tmp_path)
    ledger = _apply(host, _check(FakeClient(INTENDED)))
    assert ledger.state == "applied"
    warnings = [line for line in host.out if line.startswith("warning: link ")]
    assert len(warnings) == 5  # every row but the ok one
    assert any("bazarr ← sonarr" in w and "set to manual by the operator" in w for w in warnings)
    assert any("lidarr ← prowlarr" in w and "intended" in w for w in warnings)
    assert "  Redeploy the consumer" in host.out
    assert "links: 6 checked, none broken" in host.out


@pytest.mark.parametrize("failure", [DaemonDown(), CallTimeout(10.0)])
def test_an_unreachable_service_only_warns(tmp_path, failure):
    host = build(tmp_path)

    def factory():
        raise failure

    ledger = _apply(host, lambda out: adopt_links.check(factory, out))
    assert ledger.state == "applied"
    assert any(line.startswith("warning: the app links could not be synced") and "`cs links sync`" in line
               for line in host.out)  # fmt: skip


def test_a_sync_that_does_not_finish_in_time_only_warns(tmp_path, monkeypatch):
    ticks = iter(range(0, 10_000, 100))
    monkeypatch.setattr(adopt_links, "_clock", lambda: next(ticks))
    host = build(tmp_path)
    client = FakeClient(BROKEN, statuses=("running", CallTimeout(10.0), "running"))
    ledger = _apply(host, lambda out: adopt_links.check(lambda: client, out, wait=300))
    assert ledger.state == "applied"
    assert any("job 7" in line and "did not finish within 300s" in line for line in host.out)
    assert not any("broken" in line for line in host.out), "stored rows are not judged without a finished sync"


def test_a_failed_sync_job_only_warns(tmp_path):
    host = build(tmp_path)
    ledger = _apply(host, _check(FakeClient(BROKEN, statuses=("failed",))))
    assert ledger.state == "applied"
    assert any("job 7) ended failed" in line for line in host.out)


def test_resume_prints_the_same_link_report_and_fails_on_a_broken_link(tmp_path):
    host = build(tmp_path)
    with pytest.raises(AdoptError, match="not answering"):  # a verify failure leaves the run unfinished
        apply(layout=host.layout, root=host.run_root, systemd=host.systemd, docker=host.docker,
              health=lambda port: False, out=host.say)  # fmt: skip
    host.out.clear()
    with pytest.raises(LinksBroken):
        resume(layout=host.layout, root=host.run_root, systemd=host.systemd, docker=host.docker,
               health=lambda port: True, out=host.say, links=_check(FakeClient(BROKEN)))  # fmt: skip
    assert Ledger.newest(host.run_root).state == "applied"
    assert "  qbittorrent ← radarr (webhook-sink): error — radarr returned 401" in host.out


def _args(**kw):
    base = dict(dry_run=False, apply=False, resume=False, rollback=False, purge_old=False, json=False,
                confirm=["adopt cognitivesystems"], yes=False)  # fmt: skip
    return SimpleNamespace(**{**base, **kw})


@pytest.mark.parametrize("flag", ["apply", "resume"])
@pytest.mark.parametrize(("rows", "code"), [(BROKEN, 1), (INTENDED, 0)])
def test_the_cli_exits_non_zero_only_on_a_broken_link(monkeypatch, capsys, flag, rows, code):
    from stackhull.adopt.apply import check_links

    led = SimpleNamespace(run_dir="/var/lib/stackhull-adoption/run")
    monkeypatch.setattr(_common, "make_docker", lambda: None)
    monkeypatch.setattr(adoption, "LocalClient", SimpleNamespace(from_state=lambda: FakeClient(rows)))
    run = lambda **kw: check_links(led, kw["links"], kw["out"])  # noqa: E731
    monkeypatch.setattr(adoption, flag, run)
    assert adoption.adopt(_args(**{flag: True})) == code
    seen = capsys.readouterr()
    assert ("radarr (webhook-sink): error" in seen.out) is (code == 1)  # the arrow depends on the console encoding
    if code:
        assert "the adoption is applied" in seen.err
