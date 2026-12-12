"""``hull remove``: the preview is printed first, and the job starts only after a confirmation or ``--yes``."""

from __future__ import annotations

import pytest
from test_cli_client import Fake, data, jdoc, job_doc, run_with

from stackhull.cli import commands

PREVIEW = ("POST", "/api/apps/a/remove/preview")
REMOVE = ("POST", "/api/apps/a/remove")
DOC = {
    "app": "a", "lines": ["containers removed: hull-a", "config kept: /srv/config/A"], "required_by": [],
    "links": [{"link_id": 1, "consumer": "b", "provider": "a", "capability": "indexer",
               "managed_refs": [{"kind": "indexer", "id": 3, "name": "A"}]}],
    "releases": {"ports": ["hull-a 8080/tcp -> 0.0.0.0:8080 (v4)"], "addresses": []},
    "keeps": "config and data stay",
}  # fmt: skip


def routes(preview=DOC) -> dict:
    return {
        PREVIEW: [jdoc(preview)],
        REMOVE: [jdoc({"job_id": 7}, 202)],
        ("GET", "/api/jobs/7/events"): [(200, data({"type": "status", "status": "succeeded"}))],
        ("GET", "/api/jobs/7"): [jdoc(job_doc(status="succeeded"))],
    }


def test_remove_off_a_terminal_without_yes_refuses_after_the_preview(cli, capsys):
    fake = Fake(routes())
    assert run_with(cli, fake, "remove", "a") == 2
    out, err = capsys.readouterr()
    assert "containers removed: hull-a" in out and "link deleted: b -> a (indexer)" in out
    assert "kept: config and data stay" in out
    assert "remove a is destructive: pass --yes to confirm" in err
    assert fake.paths("POST") == [PREVIEW[1]]  # the preview only: no remove was posted


def test_remove_with_yes_prints_the_preview_then_follows_the_job(cli, capsys):
    fake = Fake(routes())
    assert run_with(cli, fake, "remove", "a", "--yes") == 0
    out = capsys.readouterr().out
    assert out.index("containers removed: hull-a") < out.index("job 7: app.remove a")
    assert fake.paths("POST") == [PREVIEW[1], REMOVE[1]]


@pytest.mark.parametrize(("answer", "code", "posts"), [("y", 0, [PREVIEW[1], REMOVE[1]]), ("n", 2, [PREVIEW[1]])])
def test_remove_on_a_terminal_asks(cli, capsys, monkeypatch, answer, code, posts):
    monkeypatch.setattr(commands._common, "interactive", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": print(prompt, end="") or answer)
    fake = Fake(routes())
    assert run_with(cli, fake, "remove", "a") == code
    assert "Remove a? Its config and data are kept. [y/N]" in capsys.readouterr().out
    assert fake.paths("POST") == posts


def test_a_required_app_is_refused_before_any_question(cli, capsys):
    fake = Fake(routes({**DOC, "required_by": ["web"]}))
    assert run_with(cli, fake, "remove", "a", "--yes") == 1
    assert "a is required by: web" in capsys.readouterr().err
    assert fake.paths("POST") == [PREVIEW[1]]


def test_no_wait_still_needs_the_confirmation(cli, capsys):
    fake = Fake(routes())
    assert run_with(cli, fake, "remove", "a", "--no-wait") == 2
    assert fake.paths("POST") == [PREVIEW[1]]
    assert run_with(cli, fake, "remove", "a", "--no-wait", "--yes") == 0
    assert capsys.readouterr().out.strip().splitlines()[-1] == "7"
