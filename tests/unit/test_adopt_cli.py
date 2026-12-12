"""FU-1: ``hull adopt --resume`` and ``--purge-old`` hand the real Docker controller to the adopt code."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from stackhull.cli.commands import _common, adoption


def _args(**kw):
    base = dict(dry_run=False, apply=False, resume=False, rollback=False, purge_old=False, json=False,
                confirm=[], yes=False)  # fmt: skip
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.mark.parametrize("flag", ["resume", "purge_old"])
def test_resume_and_purge_receive_docker(monkeypatch, flag):
    sentinel = object()
    seen: dict = {}
    monkeypatch.setattr(_common, "make_docker", lambda: sentinel)
    monkeypatch.setattr(adoption, "resume", lambda **kw: seen.update(resume=kw))
    monkeypatch.setattr(adoption, "purge", lambda **kw: seen.update(purge=kw))
    args = _args(**{flag: True}, confirm=["purge the old install"])
    assert adoption.adopt(args) == 0
    (kind,) = seen
    assert kind == ("resume" if flag == "resume" else "purge")
    assert seen[kind]["docker"] is sentinel
