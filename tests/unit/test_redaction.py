import io
import logging

import pytest

from stackhull.core import redaction
from stackhull.core.redaction import (
    RedactingFormatter,
    install_log_redaction,
    redact,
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
