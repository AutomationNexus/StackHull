import pytest

from stackhull.apps.registry import Registry
from stackhull.updates import series
from stackhull.updates.versions import bump, newest, parse, parse_bound

SEMVER = r"^v?\d+\.\d+\.\d+$"


def test_semver_with_and_without_v():
    assert parse("6.13.9", "semver", SEMVER).parts == (6, 13, 9)
    assert parse("v6.13.9", "semver", SEMVER).parts == (6, 13, 9)


def test_semver_four_parts():
    assert parse("1.2.3.400", "semver", r"^\d+\.\d+\.\d+\.\d+$").parts == (1, 2, 3, 400)


def test_series_outside_is_none():
    assert parse("6.13.9-alpine", "semver", SEMVER) is None


@pytest.mark.parametrize(
    ("tag", "series", "parts", "build"),
    [
        ("4.0.20.3014-ls5", r"^\d+\.\d+\.\d+\.\d+-ls\d+$", (4, 0, 20, 3014), 5),
        ("v1.6.2-ls373", r"^v\d+\.\d+\.\d+-ls\d+$", (1, 6, 2), 373),
        ("1.43.5.11079-b3b13e506-ls333", r"^\d+\.\d+\.\d+\.\d+-[0-9a-f]+-ls\d+$", (1, 43, 5, 11079), 333),
    ],
)
def test_lsio(tag, series, parts, build):
    v = parse(tag, "lsio", series)
    assert (v.parts, v.build) == (parts, build)


def test_semver_scheme_with_suffix_series():
    v = parse("5.3.0-libtorrentv1", "semver", r"^\d+\.\d+\.\d+-libtorrentv1$")
    assert v.parts == (5, 3, 0)
    assert parse("5.3.1-libtorrentv2", "semver", r"^\d+\.\d+\.\d+-libtorrentv1$") is None


def test_calver_and_build():
    assert parse("v2026.10.1", "calver", r"^v?\d{4}\.\d+\.\d+$").parts == (2026, 10, 1)
    assert parse("2026.10", "calver", r"^\d{4}\.\d+$").parts == (2026, 10)
    assert parse("0.4.7", "build", r"^0\.\d+\.\d+$").parts == (0, 4, 7)
    assert parse("1.4.7", "build", r".*") is None


@pytest.mark.parametrize(
    "tag",
    [
        "latest", "edge", "develop", "dev", "nightly", "beta", "rc", "alpha", "testing", "preview",
        "1.2.3-rc1", "1.2.3rc1", "1.2.3-BETA.2", "1.2.3-alpha", "1.2.3-nightly", "1.2.3-dev",
        "sha-abcdef1", "sha256-" + "a" * 64, "pr-12", "amd64-1.2.3", "arm64v8-1.2.3",
        "1.2.3-linux-amd64", "linux-1.2.3", "abcdef1234567", "0123456789abcdef",
    ],
)
def test_always_excluded(tag):
    assert parse(tag, "semver", r".*") is None


def test_floating_tags_are_not_releases_or_candidates():
    assert parse("6", "semver", r".*") is None
    assert parse("6.13", "semver", r".*") is None
    cur = parse("6.13.9", "semver", SEMVER)
    assert newest(["6", "6.13", "6.13.9"], cur, "semver", r"^v?\d+(\.\d+)*$") is None


def test_fewer_parts_than_the_pin_is_floating():
    cur = parse("1.43.5.11079", "semver", r"^\d+\.\d+\.\d+\.\d+$")
    assert newest(["1.99.0"], cur, "semver", r"^\d+\.\d+\.\d+(\.\d+)?$") is None


def test_newest_picks_highest_and_never_lower():
    tags = ["6.13.8", "6.13.9", "6.13.10", "6.14.0", "latest", "6.9.99", "rc", "7.0.0-rc1"]
    assert newest(tags, "6.13.9", "semver", SEMVER).tag == "6.14.0"
    assert newest(["6.13.8", "6.13.9"], "6.13.9", "semver", SEMVER) is None
    assert newest(["5.0.0"], "6.13.9", "semver", SEMVER) is None
    assert newest(tags, "not-a-version", "semver", SEMVER) is None


def test_numeric_not_lexical_order():
    assert newest(["1.9.0", "1.10.0"], "1.8.0", "semver", SEMVER).tag == "1.10.0"


def test_lsio_build_tiebreak():
    series = r"^v\d+\.\d+\.\d+-ls\d+$"
    got = newest(["v1.6.2-ls372", "v1.6.2-ls374", "v1.6.2-ls373"], "v1.6.2-ls373", "lsio", series)
    assert got.tag == "v1.6.2-ls374"
    assert newest(["v1.6.2-ls372"], "v1.6.2-ls373", "lsio", series) is None
    assert newest(["v1.6.3-ls1", "v1.6.2-ls999"], "v1.6.2-ls373", "lsio", series).tag == "v1.6.3-ls1"


def test_bump_classes():
    def v(t):
        return parse(t, "semver", SEMVER)

    assert bump(v("1.2.3"), v("1.2.4")) == "patch"
    assert bump(v("1.2.3"), v("1.3.0")) == "minor"
    assert bump(v("1.2.3"), v("2.0.0")) == "major"
    assert bump(v("1.2.3"), v("2.0.0"), "any_minor") == "minor"
    assert bump(v("1.2.3"), v("1.2.4"), "any_minor") == "minor"


def test_lsio_build_only_is_patch():
    a = parse("v1.6.2-ls1", "lsio", r".*")
    b = parse("v1.6.2-ls2", "lsio", r".*")
    assert bump(a, b) == "patch"


def test_calver_bump_with_any_minor():
    a = parse("v2026.10.1", "calver", r".*")
    b = parse("v2027.1.1", "calver", r".*")
    assert bump(a, b) == "major"
    assert bump(a, b, "any_minor") == "minor"


def test_parse_bound():
    assert parse_bound("15.0.0", "semver").parts == (15, 0, 0)
    assert parse_bound("1.6.2", "lsio").parts == (1, 6, 2)
    assert parse_bound("v1.6.2-ls3", "lsio").build == 3
    assert parse_bound("abc", "semver") is None


def test_a_build_tag_release_is_offered_above_the_bare_pin():
    """A two-part release published only as `<x.y>buildN-...-lsNNN` reads as x.y.0 and outranks the bare pin."""
    spec = Registry.load().get("firefox").all_containers["main"].update
    tag = "1162.0build1-1xtradeb1.2404.1-ls143"
    parsed = parse(tag, spec.scheme, spec.series)
    assert parsed is not None and parsed.parts == (1162, 0, 0)
    offer = series.pick([tag], ["1161.0.1"], spec)
    assert offer is not None and offer.tag == tag
    assert offer.version is not None and offer.version.split(".")[0] == "1162"


def test_a_same_version_build_tag_is_not_offered_over_a_bare_pin():
    """A bare tag names the release's canonical tag: the same release's build tag is not a phantom update."""
    spec = Registry.load().get("firefox").all_containers["main"].update
    build = "1161.0.1build1-1xtradeb1.2404.1-ls143"
    no_offer = series.pick(["1161.0.1", build], ["1161.0.1"], spec)
    assert no_offer is not None and no_offer.tag is None
    newer = "1161.0.1build1-1xtradeb1.2404.1-ls144"  # a build-tag pin still gets its own newer ls builds
    offer = series.pick([build, newer], [build], spec)
    assert offer is not None and offer.tag == newer


def test_a_real_point_release_outranks_the_build_tag_of_the_earlier_version():
    """1162.0.1 is above 1162.0, so the padded build tag of 1162.0 is never chosen over the real point release."""
    spec = Registry.load().get("firefox").all_containers["main"].update
    got = newest(["1162.0.1", "1162.0build1-1xtradeb1.2404.1-ls143"], "1161.0.1", spec.scheme, spec.series)
    assert got is not None and got.tag == "1162.0.1"


def test_the_ls_build_tie_break_orders_ten_above_nine():
    spec = Registry.load().get("firefox").all_containers["main"].update
    pin = "1161.0.1build1-1xtradeb1.2404.1-ls9"
    got = newest([pin, "1161.0.1build1-1xtradeb1.2404.1-ls10"], pin, spec.scheme, spec.series)
    assert got is not None and got.build == 10
