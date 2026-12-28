"""``hull storage`` through the local API."""

from __future__ import annotations

import json

import pytest
from test_cli_client import Fake, jdoc, run_with

ROUTE = "/api/settings/storage/virtual-library"


@pytest.mark.parametrize(("flags", "body"), [([], (False, False)), (["--preview"], (True, False)), (["--accept"], (False, True))])
def test_a_run_shows_its_log(cli, capsys, flags, body):
    done = [b"id: 1", b'data: {"type": "log", "line": "preview, nothing is changed: 2 linked"}', b"",
            b"id: 2", b'data: {"type": "status", "status": "succeeded"}', b""]  # fmt: skip
    fake = Fake({("POST", ROUTE): [jdoc({"job_id": 5}, 202)], ("GET", "/api/jobs/5/events"): [(200, done)],
                 ("GET", "/api/jobs/5"): [jdoc({"status": "succeeded", "error": None, "log_path": None})]})  # fmt: skip
    assert run_with(cli, fake, "storage", "library", *flags) == 0
    out = capsys.readouterr().out
    assert "2 linked" in out and "job 5 succeeded" in out
    (sent,) = [c[3] for c in fake.calls if c[0] == "POST"]
    assert json.loads(sent) == {"preview": body[0], "accept": body[1]}


def test_preview_and_accept_do_not_go_together(cli, capsys):
    assert run_with(cli, Fake({}), "storage", "library", "--preview", "--accept") == 2
    assert "not allowed with" in capsys.readouterr().err


def test_a_new_library_report_shows_its_counts(cli, capsys):
    done = [b"id: 1", b'data: {"type": "log", "line": "films, a local file, but no streamed copy: 3"}', b"",
            b"id: 2", b'data: {"type": "status", "status": "succeeded"}', b""]  # fmt: skip
    fake = Fake({("POST", "/api/system/library-report"): [jdoc({"job_id": 5}, 202)], ("GET", "/api/jobs/5/events"): [(200, done)],
                 ("GET", "/api/jobs/5"): [jdoc({"status": "succeeded", "error": None, "log_path": None})]})  # fmt: skip
    assert run_with(cli, fake, "storage", "report") == 0
    out = capsys.readouterr().out
    assert "no streamed copy: 3" in out and "job 5 succeeded" in out
