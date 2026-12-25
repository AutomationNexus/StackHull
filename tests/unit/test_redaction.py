import io
import json
import logging

import pytest

from stackhull.core import redaction
from stackhull.core.redaction import (
    RedactingFormatter,
    install_log_redaction,
    redact,
    redact_leaves,
    register_secret_value,
)

SECRET = "s3cr3t-value-ABCDEF"


@pytest.fixture(autouse=True)
def _clean():
    redaction.reset()
    yield
    redaction.reset()


def _logger(name, fmt="%(message)s | %(tag)s"):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(RedactingFormatter(logging.Formatter(fmt)))
    lg = logging.getLogger(name)
    lg.handlers = [handler]
    lg.propagate = False
    lg.setLevel(logging.DEBUG)
    return lg, stream


def test_registered_secret_never_in_formatted_log():
    register_secret_value(SECRET)
    lg, stream = _logger("t.red.formats")
    lg.info("arg %s", SECRET, extra={"tag": "x"})
    lg.info(f"fstring {SECRET}", extra={"tag": "x"})
    lg.info("extra", extra={"tag": SECRET})
    out = stream.getvalue()
    assert SECRET not in out
    assert out.count("****") == 3


def test_secret_in_exception_traceback_is_masked():
    register_secret_value(SECRET)
    lg, stream = _logger("t.red.exc", "%(message)s")
    try:
        raise RuntimeError(f"failed with {SECRET}")
    except RuntimeError:
        lg.exception("boom")
    out = stream.getvalue()
    assert "Traceback" in out and SECRET not in out
    lg.info("stack", stack_info=True)
    assert SECRET not in stream.getvalue()


def test_url_userinfo_authorization_and_keyvalue():
    assert redact("get https://bob:hunter22@host.example/x") == "get https://****@host.example/x"
    assert redact("Authorization: Bearer abc.def.ghi") == "Authorization: Bearer ****"
    assert redact("authorization=Basic dXNlcjpwYXNz") == "authorization=Basic ****"
    assert redact("api_key=abc123 user=bob") == "api_key=**** user=bob"
    assert redact("X-Api-Key: zzz") == "X-Api-Key: ****"
    assert redact('{"password": "p w d", "name": "ok"}') == '{"password": ****, "name": "ok"}'
    assert redact("client_secret='abc def'") == "client_secret=****"
    assert redact("nothing to see") == "nothing to see"


def test_longest_match_first():
    register_secret_value("abcdefgh")
    register_secret_value("abcdefghijkl")
    assert redact("x abcdefghijkl y") == "x **** y"


def test_short_values_are_not_value_scanned():
    assert register_secret_value("abc12") is False
    assert redact("abc12 is fine") == "abc12 is fine"
    assert register_secret_value("abc123") is True
    assert redact("abc123 is not") == "**** is not"


def test_reset_clears_registry():
    register_secret_value(SECRET)
    redaction.reset()
    assert redact(SECRET) == SECRET


def test_install_log_redaction_is_idempotent():
    lg = logging.getLogger("uvicorn.access")
    old = lg.handlers
    handler = logging.StreamHandler(io.StringIO())
    handler.setFormatter(logging.Formatter("%(message)s"))
    lg.handlers = [handler]
    try:
        install_log_redaction()
        first = handler.formatter
        assert isinstance(first, RedactingFormatter)
        install_log_redaction()
        assert handler.formatter is first
        register_secret_value(SECRET)
        record = logging.LogRecord("n", logging.INFO, "p", 1, "v=%s", (SECRET,), None)
        assert SECRET not in handler.format(record)
    finally:
        lg.handlers = old


def test_an_observe_push_token_is_masked_by_its_shape_without_registration():
    from stackhull.observe import tokens

    assert redaction.PUSH_TOKEN_PREFIX == tokens.TOKEN_PREFIX  # the two must never drift apart
    token = tokens.new_token()
    masked = tokens.TOKEN_PREFIX + redaction.MASK
    assert redact(f"agent pve1 pushed with {token} and got 401") == f"agent pve1 pushed with {masked} and got 401"
    assert redact(f"HULL_INGEST_TOKEN={token}") == f"HULL_INGEST_TOKEN={redaction.MASK}"
    assert redact(f'{{"credentials": "{token}"}}') == f'{{"credentials": "{masked}"}}'
    assert redact(f"Authorization: Bearer {token}") == "Authorization: Bearer ****"
    assert redact(f"curl -H 'X-Push: {token}' https://ingest.example.com") == (
        f"curl -H 'X-Push: {masked}' https://ingest.example.com")  # fmt: skip
    # a cut-off token is still masked; the bare prefix in prose is left alone
    assert redact(f"token starts {token[:14]}...") == f"token starts {masked}..."
    assert redact("push tokens start with hullpush_ and are shown once") == (
        "push tokens start with hullpush_ and are shown once")  # fmt: skip
    assert token[len(tokens.TOKEN_PREFIX):] not in redact("\n".join([token] * 3))


def test_an_observe_push_token_never_reaches_a_formatted_log_or_traceback():
    from stackhull.observe import tokens

    token = tokens.new_token()
    lg, stream = _logger("t.red.push", "%(message)s")
    lg.warning("refused push from %s", token)
    try:
        raise RuntimeError(f"the hub answered 401 for {token}")
    except RuntimeError:
        lg.exception("boom")
    out = stream.getvalue()
    assert "Traceback" in out and token not in out and token[len(tokens.TOKEN_PREFIX):] not in out


def test_leaves_keep_their_types_and_shape_and_lose_their_secrets():
    register_secret_value(SECRET)
    doc = {
        "secret": False, "token": {"set": True}, "secrets": ["DB_PASSWORD"], "password": None, "api_key": 7,
        "token_expires": "", "note": f"see {SECRET}", SECRET: 1, "url": "https://bob:hunter22@example.com/",
        "env": [{"name": "A", "password": "plain-text"}], "Authorization": "Bearer abc.def",
    }  # fmt: skip
    got = json.loads(json.dumps(redact_leaves(doc)))
    assert got == {
        "secret": False, "token": {"set": True}, "secrets": ["DB_PASSWORD"], "password": None, "api_key": 7,
        "token_expires": "", "note": "see ****", "****": 1, "url": "https://****@example.com/",
        "env": [{"name": "A", "password": "****"}], "Authorization": "****",
    }  # fmt: skip


def test_say_json_prints_json_that_parses_and_hides_nested_secrets(capsys):
    from pathlib import PurePosixPath

    from stackhull.cli.output import say_json

    register_secret_value(SECRET)
    say_json({"extra": [{"secret": True, "value": {"set": True}}], "deep": {"a": [{"b": f"x {SECRET}"}]},
              "client_secret": "never-registered", "path": PurePosixPath("/srv") / SECRET})  # fmt: skip
    out = capsys.readouterr().out
    assert SECRET not in out and "never-registered" not in out
    assert json.loads(out) == {"extra": [{"secret": True, "value": {"set": True}}], "deep": {"a": [{"b": "x ****"}]},
                               "client_secret": "****", "path": "/srv/****"}  # fmt: skip
