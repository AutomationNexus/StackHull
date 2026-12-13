"""The managed-entry display suffix and Prowlarr proxy tag: every spelling is read, today's is written."""

from __future__ import annotations

from stackhull.core import naming
from stackhull.links.markers import (
    ADOPTED_PROXY_TAG, ADOPTED_SUFFIX, CURRENT_PROXY_TAG, CURRENT_SUFFIX, LEGACY_PROXY_TAG, LEGACY_SUFFIX,
    PROXY_TAGS, SUFFIXES, is_ours_name, is_ours_tag, strip_suffix, with_suffix,
)


def test_with_suffix_writes_todays_spelling():
    assert CURRENT_SUFFIX == f" ({naming.TAG.upper()})"
    assert LEGACY_SUFFIX == " (CS)"  # the pre-flip spelling reads keep accepting
    assert with_suffix("Sonarr") == f"Sonarr ({naming.TAG.upper()})"
    assert with_suffix("Mirror") == f"Mirror ({naming.TAG.upper()})"


def test_every_display_suffix_is_recognised():
    assert SUFFIXES == (ADOPTED_SUFFIX, CURRENT_SUFFIX, LEGACY_SUFFIX) == (" (StackHull)", " (HULL)", " (CS)")
    assert is_ours_name(f"Sonarr ({naming.TAG.upper()})")
    assert is_ours_name("Sonarr (CS)")
    assert is_ours_name("Sonarr (StackHull)")
    assert not is_ours_name("Sonarr")
    assert not is_ours_name(None)
    assert not is_ours_name("Sonarr (CS) copy")  # the suffix must end the name, not merely appear in it


def test_strip_suffix_removes_either_spelling():
    assert strip_suffix(f"Sonarr ({naming.TAG.upper()})") == "Sonarr"
    assert strip_suffix("Sonarr (CS)") == "Sonarr"
    assert strip_suffix("Sonarr (StackHull)") == "Sonarr"
    assert strip_suffix("Sonarr") == "Sonarr"


def test_proxy_tag_reads_both_spellings_and_writes_the_current_one():
    assert CURRENT_PROXY_TAG == f"{naming.PREFIX}cf"
    assert LEGACY_PROXY_TAG == "cs-cf"  # the pre-flip tag reads keep accepting
    assert PROXY_TAGS == (ADOPTED_PROXY_TAG, LEGACY_PROXY_TAG) == (f"{naming.PREFIX}cf", "cs-cf")
    assert is_ours_tag(f"{naming.PREFIX}cf")
    assert is_ours_tag("cs-cf")
    assert not is_ours_tag("other")
    assert not is_ours_tag("hull-cf-2") and not is_ours_tag("CS-CF")  # exact labels only
