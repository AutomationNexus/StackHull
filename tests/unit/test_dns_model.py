"""WP-196: the DNS record model (identity, owner comment, normalisation)."""

from __future__ import annotations

import pytest

from stackhull.dns.model import (
    OWNER_TAG,
    Record,
    comment_for,
    key,
    normalize_content,
    parse_comment,
)


def test_key_is_type_name_source():
    r = Record("A", "app.example.com", "192.0.2.1", source="app:demo")
    assert key(r) == ("A", "app.example.com", "app:demo")


def test_comment_round_trips_and_is_short():
    r = Record("AAAA", "a.example.com", "2001:db8::1", source="route:media")
    c = comment_for(r)
    assert c == f"{OWNER_TAG} [route:media]" and len(c) <= 100
    assert parse_comment(c) == "route:media"


@pytest.mark.parametrize("c", [None, "", "hand made", f"{OWNER_TAG}", f"{OWNER_TAG} []", "x " + OWNER_TAG + " [a]"])
def test_a_foreign_comment_is_not_ours(c):
    assert parse_comment(c) is None


def test_an_oversized_source_is_refused():
    with pytest.raises(ValueError):
        comment_for(Record("TXT", "a.example.com", "x", source="s" * 90))


def test_normalize_ipv6_compresses():
    assert normalize_content("AAAA", "2001:0db8:0000:0000:0000:0000:0000:0001") == "2001:db8::1"


def test_normalize_txt_unquotes_and_joins():
    assert normalize_content("TXT", '"v=spf1 " "-all"') == "v=spf1 -all"
    assert normalize_content("TXT", "plain") == "plain"


def test_normalize_targets_lowercase_without_trailing_dot():
    assert normalize_content("CNAME", "Host.Example.COM.") == "host.example.com"
    assert normalize_content("MX", "Mail.Example.com.") == "mail.example.com"
