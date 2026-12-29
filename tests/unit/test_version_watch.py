"""Tests for ``tools/version_watch.py``: saved example answers, no network."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import tomllib
import urllib.error
import urllib.request
from datetime import date
from email.message import Message
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from stackhull.apps.registry import Registry

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools" / "version_watch.py"
TODAY = date(2026, 6, 30)


def _load_tool():
    spec = importlib.util.spec_from_file_location("version_watch_under_test", TOOL)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve the class's module through sys.modules
    spec.loader.exec_module(module)
    return module


watch = _load_tool()


# An answer of GET /repos/{owner}/{repo}/security-advisories, cut to the fields the tool reads.
ANSWER = json.loads("""[
  {"ghsa_id": "GHSA-aaaa-aaaa-aaaa", "severity": "high", "state": "published", "withdrawn_at": null,
   "vulnerabilities": [{"package": {"ecosystem": "go", "name": "example"}, "vulnerable_version_range": ">= 1.0.0, <= 1.2.3",
                        "patched_versions": "1.2.4", "vulnerable_functions": []}]},
  {"ghsa_id": "GHSA-bbbb-bbbb-bbbb", "severity": "critical", "state": "published", "withdrawn_at": null,
   "vulnerabilities": [{"package": {"ecosystem": "", "name": ""}, "vulnerable_version_range": "< 1.0.0",
                        "patched_versions": "1.0.0", "vulnerable_functions": []},
                       {"package": {"ecosystem": "", "name": ""}, "vulnerable_version_range": ">= 1.2.0, < 1.2.9",
                        "patched_versions": "1.2.9", "vulnerable_functions": []}]},
  {"ghsa_id": "GHSA-cccc-cccc-cccc", "severity": "low", "state": "published", "withdrawn_at": null,
   "vulnerabilities": [{"package": {"ecosystem": "", "name": ""}, "vulnerable_version_range": "< 1.2.0",
                        "patched_versions": "1.2.0", "vulnerable_functions": []}]},
  {"ghsa_id": "GHSA-dddd-dddd-dddd", "severity": "high", "state": "published", "withdrawn_at": "2026-01-02T00:00:00Z",
   "vulnerabilities": [{"package": {"ecosystem": "", "name": ""}, "vulnerable_version_range": "All",
                        "patched_versions": "", "vulnerable_functions": []}]}
]""")


def _advisory(text, patched="", ghsa="GHSA-aaaa-aaaa-aaaa", severity="high"):
    return {"ghsa_id": ghsa, "severity": severity, "withdrawn_at": None,
            "vulnerabilities": [{"vulnerable_version_range": text, "patched_versions": patched}]}


def _container(tag="1.2.3", repo="example/app", image="example.com/app", scheme="semver"):
    update = SimpleNamespace(scheme=scheme, series=r"^v?\d+\.\d+\.\d+", notes=SimpleNamespace(repo=repo) if repo else None)
    return SimpleNamespace(image=image, tag=tag, update=update)


class FakeRegistry:
    """The three registry methods the tool uses; a list of container tables is one per generation."""

    def __init__(self, **apps):
        self._generations = {name: found if isinstance(found, list) else [found] for name, found in apps.items()}
        self._apps = {name: SimpleNamespace(id=name) for name in apps}

    def all(self):
        return tuple(self._apps.values())

    def generations_of(self, app_id):
        return tuple(range(len(self._generations[app_id])))

    def get_generation(self, app_id, generation):
        return SimpleNamespace(all_containers=self._generations[app_id][generation])


class FakeWeb:
    """Answers from a table; an exception in it is raised, as an API that is down."""

    def __init__(self, advisories, pages=None):
        self._advisories, self._pages, self.asked = advisories, pages or {}, []

    def advisories(self, repo):
        self.asked.append(repo)
        answer = self._advisories[repo]
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, tuple) else (answer, False)

    def get(self, url):
        return self._pages[url]


def _run(tmp_path, capsys, registry, advisories, accepted="", *flags):
    path = tmp_path / "accepted.toml"
    path.write_text(accepted, encoding="utf-8")
    web = FakeWeb(advisories)
    code = watch.main(["--accepted", str(path), *flags], registry=registry, web=web, lock_day=lambda: TODAY, today=TODAY)
    captured = capsys.readouterr()
    ERR[:] = [captured.err]
    return code, captured.out, web.asked


ERR = [""]  # what the last ``_run`` wrote to stderr


ACCEPT = '[[accepted]]\nadvisory = "{}"\napp = "{}"\nreason = "The feature is off."\nuntil = 2026-06-30\n'


# --- ranges ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(("pin", "text", "expected"), [
    ("2.18.2", "<= 2.18.2", True),
    ("2.18.3", "<= 2.18.2", False),
    ("1.0.0", ">= 1.0.0, < 1.3.2", True),
    ("1.3.2", ">= 1.0.0, < 1.3.2", False),
    ("1.10.0", "< 1.9.0", False),
    ("1.3.0", "= 1.3.0", True),
    ("1.3.0", "1.3.0", True),
    ("1.3.1", "1.3.0", False),
    ("1.3.1", "1.3.0, 1.3.1", True),
    ("3.7.20", ">= v3.0.0, <= v3.7.20", True),
    ("1.16.0", ">= 1.15.0 && <= 1.23.16", True),
    ("9.2.9", ">=9.2.0 <9.2.10 >=9.3.0 <9.3.4", True),
    ("9.2.11", ">=9.2.0 <9.2.10 >=9.3.0 <9.3.4", False),
    ("9.3.3", ">=9.2.0 <9.2.10 >=9.3.0 <9.3.4", True),
    ("9.3.3", "<9.2.10, >=9.3.0 <9.3.4", True),
    ("9.2.11", "<9.2.10 || >=9.3.0 <9.3.4", False),
    ("2.5.0", "< 2.0.0, >= 1.0.0", False),
    ("1.5.0", "< 2.0.0, >= 1.0.0", True),
    ("9.3.1", "6.3.0-beta1 - 9.3.1", True),
    ("9.3.2", "6.3.0-beta1 - 9.3.1", False),
    ("7.4.12", "All", True),
    ("7.4.12", "*", True),
    ("9.0.0", ">=8.1", True),
    ("8.0.9", ">=8.1", False),
    # a pre-release comes before its release
    ("3.8.0", ">= v3.8.0-rc.1, <= v3.8.0", True),
    ("3.8.0", "< 3.8.0-rc.1", False),
    ("5.1.3", "<=5.2.0b2", True),
    ("3.7.19", ">= v3.7.0-ea.1, <= v3.7.0-ea.2", False),
    # a short bound says nothing about the releases that extend it, but still about all others
    ("2.18.5", "<= 2.18", None),
    ("2.18.0", "<= 2.18", True),
    ("2.17.5", "<= 2.18", True),
    ("2.19.0", "<= 2.18", False),
    # not guessed
    ("9.1.0", "<9.x, <8.x", None),
    ("9.1.0", "<= 9.+,  <= 8.+", None),
    ("9.1.0", "< 9.4.0, < 8.5.0", None),
    ("9.1.0", "> main@0a1b2c3d", None),
    ("9.1.0", "versions before the fix", None),
    ("9.1.0", "", None),
])
def test_a_range_is_read_or_named_unreadable(pin, text, expected):
    assert watch.affected(tuple(int(p) for p in pin.split(".")), text, "") is expected


@pytest.mark.parametrize(("pin", "text", "patched", "expected"), [
    ("7.4.12", "All", "6.2.20, 7.2.11, 7.4.6, 8.0.4, 8.2.2", False),  # fixed in its own line
    ("7.4.5", "All", "6.2.20, 7.2.11, 7.4.6, 8.0.4, 8.2.2", True),
    ("7.3.9", "All", "6.2.20, 7.2.11, 7.4.6, 8.0.4, 8.2.2", True),  # a line without a fix
    ("8.4.0", ">= 7.0.0", "8.2.2", False),
    ("8.4.0", ">= 7.0.0", "TBD", True),
    ("9.3.4", "<9.x, <8.x", ">= 9.3.4", False),
    # a build that is a security fix comes after its release; every other build is the release
    ("13.3.2", "All", "12.4.5, 13.3.2+security-01", True),
    ("13.3.3", "All", "12.4.5, 13.3.2+security-01", False),
    ("1.2.4", "All", "1.2.4+build.7", False),
    ("1.2.3", "< 1.2.3+security-01", "", True),
    # a word with a digit that is not a version can be the fix, so nothing is said
    ("2.0.5", ">= 1.0.0", "1.9.9, 3.x", None),
    ("2.0.5", ">= 1.0.0", "3.x", None),
    ("1.9.10", ">= 1.0.0", "1.9.9, 3.x", False),  # fixed in its own line, whatever 3.x is
    ("2.0.5", "<= 2.0.5", "3.x", True),  # a clear range needs no fixed version
    ("2.0.5", "<= 2.0", "3.x", None),
    ("9.3.3", "<9.x, <8.x", ">= 9.3.4", None),  # below the fix, but the range is still not readable
    ("1.2.3", "<= 1.2.3", "1.2.0", True),  # a clear range wins over the list of fixes
])
def test_the_fixed_versions_count_where_the_range_has_no_end(pin, text, patched, expected):
    assert watch.affected(tuple(int(p) for p in pin.split(".")), text, patched) is expected


@pytest.mark.parametrize("word", ["1.2.4", "1.2.4.", "(1.2.4)", "(1.2.4).", "`1.2.4`", "1.2.4+", "\u22651.2.4", ">= 1.2.4", "v1.2.4,",
                                  "1.2.4+build.7"])  # fmt: skip
def test_the_punctuation_around_a_fixed_version_does_not_hide_it(word):
    assert watch.fixed_versions(word) == [(1, 2, 4)]
    assert watch.affected((1, 2, 3), "All", word) is True
    assert watch.affected((1, 2, 4), "All", word) is False


@pytest.mark.parametrize(("tag", "expected"), [
    ("v2-2.3.0-release.455", (2, 3, 0)), ("13.3.2-security-01", (13, 3, 2, 1)),
    ("v1.2.3", (1, 2, 3)), ("1.2.3-alpine", (1, 2, 3)), ("12.4.20261026-211555", (12, 4)),
    ("14-extension0.4.3", None), ("latest", None), ("14", None),
])
def test_only_a_full_version_is_compared(tag, expected):
    assert watch.pin_parts(_container(tag)) == expected
    assert watch.pin_parts(SimpleNamespace(tag=tag, update=None)) == expected


def test_a_build_of_stackhull_is_compared_as_the_release_it_is_made_from():
    own = _container("10.2.3.4", image="ghcr.io/automationnexus/stackhull-app")
    assert watch.pin_parts(own) == (10, 2, 3)
    assert watch.affected(watch.pin_parts(own), "<= 10.2.3", "10.2.4") is True
    assert watch.pin_parts(_container("10.2.3.4")) == (10, 2, 3, 4)  # another project's fourth number is its own


# --- the check ------------------------------------------------------------------------------------


def test_an_affected_pin_ends_red_and_stands_first(tmp_path, capsys):
    code, out, asked = _run(tmp_path, capsys, FakeRegistry(alpha={"main": _container(), "b": _container("1.2.4")}),
                            {"example/app": ANSWER})
    assert code == 1
    assert asked == ["example/app"]  # once for both containers
    assert out.index("3 findings on 2 pinned versions turn the weekly run red") < out.index("| critical |") < out.index("| high |") < out.index("## ")
    assert ("| alpha | 0 | main | 1.2.3 | [GHSA-aaaa-aaaa-aaaa](https://github.com/example/app/security/advisories/"
            "GHSA-aaaa-aaaa-aaaa) | high | &gt;= 1.0.0, &lt;= 1.2.3 | 1.2.4 |") in out
    assert "GHSA-cccc" not in out  # fixed before the pin
    assert "GHSA-dddd" not in out  # withdrawn


def test_an_unaffected_pin_ends_green(tmp_path, capsys):
    code, out, _ = _run(tmp_path, capsys, FakeRegistry(alpha={"main": _container("1.3.0")}), {"example/app": ANSWER})
    assert code == 0
    assert "Nothing turns the weekly run red." in out and "| pins compared with at least one advisory | 1 |" in out and "GHSA-" not in out


def test_an_accepted_finding_is_green_for_its_app_only(tmp_path, capsys):
    accepted = ACCEPT.format("GHSA-aaaa-aaaa-aaaa", "alpha")
    answers = {"example/app": [ANSWER[0]]}
    code, out, _ = _run(tmp_path, capsys, FakeRegistry(alpha={"main": _container()}), answers, accepted)
    assert code == 0
    assert "## Accepted" in out and "| The feature is off. | 2026-06-30 |" in out
    code, out, _ = _run(tmp_path, capsys, FakeRegistry(alpha={"main": _container()}, beta={"main": _container()}),
                        answers, accepted)  # fmt: skip
    assert code == 1
    assert "1 findings on 1 pinned versions" in out


def test_an_accepted_entry_that_no_longer_matches_is_listed(tmp_path, capsys):
    code, out, _ = _run(tmp_path, capsys, FakeRegistry(alpha={"main": _container("1.3.0")}), {"example/app": ANSWER},
                        ACCEPT.format("GHSA-aaaa-aaaa-aaaa", "alpha"))
    assert code == 0
    assert "| GHSA-aaaa-aaaa-aaaa | alpha | 2026-06-30 |" in out.partition("no longer found")[2]


@pytest.mark.parametrize(("answer", "why", "row"), [
    ([], "no published advisories", "pins of a program without published advisories"),
    ([_advisory("All") | {"withdrawn_at": "2026-01-02T00:00:00Z"}], "no published advisories",
     "pins of a program without published advisories"),
    ([_advisory("<9.x, <8.x")], "cannot be read (&lt;9.x, &lt;8.x, fixed in none given)",
     "pins with an advisory whose range or fixed version cannot be read"),
    ([_advisory("All", "3.x")], "cannot be read (All, fixed in 3.x)",
     "pins with an advisory whose range or fixed version cannot be read"),
    ([_advisory("")], "cannot be read (none given", "pins with an advisory whose range or fixed version cannot be read"),
    ([_advisory("All") | {"vulnerabilities": []}], "cannot be read (none given)",
     "pins with an advisory whose range or fixed version cannot be read"),
])  # fmt: skip
def test_what_cannot_be_judged_is_listed_and_counted_and_stays_green(tmp_path, capsys, answer, why, row):
    registry, answers = FakeRegistry(alpha={"main": _container()}), {"example/app": answer}
    code, out, _ = _run(tmp_path, capsys, registry, answers)
    assert code == 0
    assert "| alpha (main, 1.2.3) |" in out.partition("## Not checked")[2] and why in out
    code, out, _ = _run(tmp_path, capsys, registry, answers, "", "--summary")
    assert code == 0 and f"| {row} | 1 |" in out and f"| {FAILED_ROW} | 0 |" in out


FAILED_ROW = "of these without a complete answer (turns the run red)"


@pytest.mark.parametrize(("answer", "why"), [
    (TimeoutError("private detail"), "no answer (TimeoutError)"),
    (urllib.error.HTTPError("https://example.com", 403, "private detail", Message(), None), "no answer (HTTP 403)"),
    (urllib.error.HTTPError("https://example.com", 404, "private detail", Message(), None), "no answer (HTTP 404)"),
    (None, "no answer (TypeError)"),
    ([_advisory("< 1.0.0", ghsa="](https://example.com)")], "an advisory without a readable id"),
    ([ANSWER[2], "nonsense"], "an advisory without a readable id"),
    (([ANSWER[2]], True), "the list of advisories was cut short"),
])
def test_an_answer_that_is_missing_or_not_complete_ends_red(tmp_path, capsys, answer, why):
    registry, answers = FakeRegistry(alpha={"main": _container()}), {"example/app": answer}
    code, out, _ = _run(tmp_path, capsys, registry, answers)
    assert code == 3 and "1 of 1 repositories gave no complete answer" in ERR[0]
    assert f"| example/app | {why} |" in out and "private detail" not in out + ERR[0]
    code, out, _ = _run(tmp_path, capsys, registry, answers, "", "--summary")
    assert code == 3 and f"| {FAILED_ROW} | 1 |" in out and "example/" not in out + ERR[0]


def test_an_outage_ends_red_for_the_bundled_apps(tmp_path, capsys):
    class Down(dict):
        def __missing__(self, repo):
            return TimeoutError()

    code, out, asked = _run(tmp_path, capsys, Registry.load(), Down(), "", "--summary")
    assert code == 3 and len(asked) > 10
    assert f"| {FAILED_ROW} | {len(asked)} |" in out and "| pins compared with at least one advisory | 0 |" in out


def test_an_accepted_entry_is_not_called_unneeded_while_its_source_is_down(tmp_path, capsys):
    accepted = ACCEPT.format("GHSA-aaaa-aaaa-aaaa", "alpha")
    code, out, _ = _run(tmp_path, capsys, FakeRegistry(alpha={"main": _container()}), {"example/app": TimeoutError()}, accepted)
    assert code == 3 and "| accepted entries no longer needed | 0 |" in out


@pytest.mark.parametrize("flags", [(), ("--summary",)])
def test_an_old_generation_is_counted_and_not_compared(tmp_path, capsys, flags):
    old, new = {"main": _container()}, {"main": _container("1.3.0")}
    code, out, _ = _run(tmp_path, capsys, FakeRegistry(alpha=[old, new]), {"example/app": ANSWER}, "", *flags)
    assert code == 0
    assert "| pins | 1 |" in out and "| pins of an old generation, kept for the upgrade and left out | 1 |" in out
    assert ("| alpha (main, 1.2.3) | 0 |" in out) is (not flags)
    assert _run(tmp_path, capsys, FakeRegistry(alpha=[new, old]), {"example/app": ANSWER}, "", *flags)[0] == 1


@pytest.mark.parametrize(("severity", "patched", "code"), [
    ("critical", "1.2.4", 1), ("high", "1.2.4", 1), ("high", ">= 1.3.0-beta.2", 1),
    ("medium", "1.2.4", 0), ("low", "1.2.4", 0), (None, "1.2.4", 0),
    ("critical", "", 0), ("critical", "TBD", 0), ("high", "1.2.X", 0),
])
@pytest.mark.parametrize("flags", [(), ("--summary",)])
def test_only_a_serious_finding_with_a_fixed_version_ends_red(tmp_path, capsys, severity, patched, code, flags):
    answer = [_advisory("<= 1.2.3", patched, severity=severity)]
    got, out, _ = _run(tmp_path, capsys, FakeRegistry(alpha={"main": _container()}), {"example/app": answer}, "", *flags)
    assert got == code
    if not flags:  # what stays green is still listed
        assert ("## Other findings" in out) is (code == 0) and "GHSA-aaaa-aaaa-aaaa" in out


def test_the_range_with_a_fixed_version_counts_when_an_advisory_names_several(tmp_path, capsys):
    item = _advisory("<= 1.2.3")
    item["vulnerabilities"] += _advisory("< 1.2.9", "1.2.9")["vulnerabilities"]
    code, out, _ = _run(tmp_path, capsys, FakeRegistry(alpha={"main": _container()}), {"example/app": [item]})
    assert code == 1 and "| &lt; 1.2.9 | 1.2.9 |" in out


@pytest.mark.parametrize("flags", [(), ("--summary",)])
def test_an_accepted_finding_is_open_again_after_its_end_date(tmp_path, capsys, flags):
    registry, answers = FakeRegistry(alpha={"main": _container()}), {"example/app": [ANSWER[0]]}
    entry = ACCEPT.format("GHSA-aaaa-aaaa-aaaa", "alpha")
    assert _run(tmp_path, capsys, registry, answers, entry, *flags)[0] == 0  # TODAY is the last day
    code, out, _ = _run(tmp_path, capsys, registry, answers, entry.replace("06-30", "06-29"), *flags)
    assert code == 1
    if not flags:
        assert "## Accepted\n" not in out
        assert "| GHSA-aaaa-aaaa-aaaa | alpha | 2026-06-29 |" in out.partition("open again")[2]


def test_the_public_form_has_numbers_and_no_names(tmp_path, capsys):
    registry = FakeRegistry(alpha={"main": _container()}, beta={"main": _container(repo="example/down")},
                            gamma={"main": _container("latest")}, delta={"main": _container(repo="example/part")},
                            epsilon={"main": _container(repo="example/other")})  # fmt: skip
    answers = {"example/app": [*ANSWER, _advisory("All", ghsa="GHSA-eeee-eeee-eeee", severity="medium")],
               "example/down": TimeoutError("private detail"), "example/part": [_advisory("<9.x, <8.x")],
               "example/other": [ANSWER[0]]}  # fmt: skip
    path = tmp_path / "accepted.toml"
    path.write_text(ACCEPT.format("GHSA-aaaa-aaaa-aaaa", "epsilon") + ACCEPT.format("GHSA-ffff-ffff-ffff", "epsilon")
                    + 2 * ACCEPT.format("GHSA-ffff-ffff-ffff", "alpha").replace("06-30", "06-29"), encoding="utf-8")
    code = watch.main(["--accepted", str(path), "--summary"], registry=registry, web=FakeWeb(answers),
                      lock_day=lambda: TODAY, today=TODAY)  # fmt: skip
    out, err = capsys.readouterr()
    assert code == 3
    for row in ("| critical | 1 | 1 | 0 |", "| high | 1 | 1 | 1 |", "| medium | 1 | 0 | 0 |", "| low | 0 | 0 | 0 |",
                "| repositories asked | 4 |", f"| {FAILED_ROW} | 1 |", "| pins | 5 |",
                "| pins compared with at least one advisory | 3 |",
                "| pins with an advisory whose range or fixed version cannot be read | 1 |",
                "| pins that cannot be looked up (no public repository, no full version) | 1 |",
                "| accepted entries past their end date | 2 |", "| accepted entries no longer needed | 1 |"):  # fmt: skip
        assert row in out
    assert "`python tools/version_watch.py`" in out and "| requirements.lock |" in out
    assert "2 critical or high findings" in err
    for name in ("GHSA", "example/", "alpha", "beta", "gamma", "delta", "epsilon", "1.2.3", "private detail"):
        assert name not in out + err, name


def test_a_source_that_is_down_does_not_hide_a_finding(tmp_path, capsys):
    registry = FakeRegistry(alpha={"main": _container(repo="example/down")}, beta={"main": _container()},
                            gamma={"main": _container("latest")}, delta={"main": _container(repo=None)})
    code, out, asked = _run(tmp_path, capsys, registry, {"example/down": TimeoutError(), "example/app": ANSWER})
    assert code == 3 and asked == ["example/down", "example/app"]
    assert "2 critical or high findings" in ERR[0] and "1 of 2 repositories" in ERR[0]
    assert "2 findings on 1 pinned versions turn the weekly run red" in out
    assert "gamma (main, latest) | the pin is not a full version" in out
    assert "delta (main, 1.2.3) | no public source repository is known" in out


def test_text_from_outside_cannot_write_markup_into_the_summary():
    text = watch.cell('<img src=x>|`[a](b)`\n# head')
    assert not set('<>`[]|\n"#') & set(text)
    assert len(watch.cell("a" * 5000)) < 200


@pytest.mark.parametrize("text", [
    '[[accepted]]\nadvisory = "GHSA-aaaa-aaaa-aaaa"\napp = "alpha"\nuntil = 2026-06-30\n',
    '[[accepted]]\nadvisory = "GHSA-aaaa-aaaa-aaaa"\napp = "alpha"\nreason = "The feature is off."\n',
    ACCEPT.format("GHSA-aaaa-aaaa-aaaa", "alpha").replace("The feature is off.", " "),
    ACCEPT.format("GHSA-aaaa-aaaa-aaaa", "alpha").replace("2026-06-30", '"soon"'),
    ACCEPT.format("GHSA-aaaa-aaaa-aaaa", "alpha") + 'apps = "beta"\n',
    'accept = "all"\n',
    "[[accepted]\n",
])
@pytest.mark.parametrize("flags", [(), ("--summary",)])
def test_an_incomplete_accepted_list_is_refused(tmp_path, capsys, text, flags):
    path = tmp_path / "accepted.toml"
    path.write_text(text, encoding="utf-8")
    assert watch.main(["--accepted", str(path), *flags], registry=FakeRegistry(), web=FakeWeb({})) == 2
    assert "version watch:" in capsys.readouterr().err


def test_the_shipped_accepted_list_is_valid_and_names_bundled_apps():
    apps = {app.id for app in Registry.load().all()}
    assert {entry.app for entry in watch.load_accepted(watch.ACCEPTED)} <= apps


def test_every_bundled_container_has_a_source_or_a_reason_why_not():
    pins = watch.pins_of(Registry.load())
    assert [pin.app for pin in pins if pin.old] == ["stalwart"]
    assert [pin for pin in pins if pin.app == "whisparr" and pin.parts is None] == []
    images = {pin.image for pin in pins}
    assert [pin for pin in pins if pin.repo is None and pin.image not in watch.NO_SOURCE] == []
    assert set(watch.SOURCES) | set(watch.NO_SOURCE) <= images  # no entry for an image that is gone


# --- pinned tools ---------------------------------------------------------------------------------

INSTALLER = 'UV_VERSION="0.9.2"\nPYTHON_VERSION="3.12"\nPYTHON_FLOOR="3.12.11"\n'
UV = f"{watch.API}/repos/astral-sh/uv/releases/latest"
TAGS = f"{watch.API}/repos/python/cpython/git/matching-refs/tags/v3.12."
PAGES = {UV: {"tag_name": "0.10.0"},
         TAGS: [{"ref": f"refs/tags/v3.12.{n}"} for n in ("0rc1", "9", "13", "2")],
         watch.PYTHON_LINES: {"3.12": {"status": "security", "end_of_life": "2028-10"}}}


def _tools(pages=PAGES, lock=TODAY, today=TODAY, installer=INSTALLER):
    rows = watch.tools(installer, FakeWeb({}, pages).get, lambda: lock, today)
    return {row.name: (row.pinned, row.newest, row.state) for row in rows}


def test_the_pinned_tools_are_shown_against_their_newest():
    assert _tools() == {
        "uv": ("0.9.2", "0.10.0", "newer release"),
        "Python": ("3.12, at least 3.12.11", "3.12.13", "supported until 2028-10"),
        "requirements.lock": ("-", "-", "0 days old")}
    assert _tools({**PAGES, UV: {"tag_name": "0.9.2"}})["uv"][2] == "current"
    assert _tools(today=date(2028, 10, 1))["Python"][2] == "out of support since 2028-10"


def test_a_lock_file_older_than_a_month_asks_for_a_rebuild():
    assert _tools(lock=date(2026, 5, 30))["requirements.lock"][2] == "31 days old"
    assert _tools(lock=date(2026, 5, 29))["requirements.lock"][2] == "32 days old; rebuild it before the next release"


def test_a_tool_that_cannot_be_looked_up_is_a_line():
    rows = _tools({TAGS: [], watch.PYTHON_LINES: {}})
    assert {name: row[2] for name, row in rows.items()} == {
        "uv": "not checked (KeyError)", "Python": "not checked (KeyError)", "requirements.lock": "0 days old"}


def test_the_pins_are_found_in_the_real_installer():
    rows = _tools(installer=(ROOT / "install.sh").read_text(encoding="utf-8"))
    assert "?" not in rows["uv"][0] + rows["Python"][0]


def test_a_shallow_clone_does_not_date_the_lock_file(monkeypatch):
    answers = {"rev-parse": "true\n", "log": "2026-06-01T23:30:00-05:00\n"}
    monkeypatch.setattr(watch.subprocess, "run", lambda argv, **kw: SimpleNamespace(stdout=answers[argv[1]]))
    with pytest.raises(watch.ShallowClone):
        watch._lock_day()
    answers["rev-parse"] = "false\n"
    assert watch._lock_day() == date(2026, 6, 2)


# --- GitHub ---------------------------------------------------------------------------------------


class FakeOpener:
    """Serves (status, body, link) by URL and records which requests carried a token."""

    def __init__(self, answers):
        self._answers, self.seen = answers, []

    def open(self, request, timeout):
        token = request.get_header("Authorization")
        self.seen.append((request.full_url, token))
        answer = self._answers[request.full_url]
        status, body, link = answer.pop(0) if isinstance(answer, list) else answer
        if isinstance(status, Exception):
            raise status
        if status == "token refused":
            if token:
                raise urllib.error.HTTPError(request.full_url, 403, "no", Message(), None)
        elif status != 200:
            raise urllib.error.HTTPError(request.full_url, status, "no", Message(), None)
        answer = io.BytesIO(body)
        answer.headers = {"Link": link} if link else {}
        return answer


FIRST = f"{watch.API}/repos/example/app/security-advisories?per_page=100&state=published"
NEXT = f"{watch.API}/repositories/1/security-advisories?after=x"


def test_all_pages_are_read_with_the_token():
    opener = FakeOpener({FIRST: (200, b"[1]", f'<{NEXT}>; rel="next"'), NEXT: (200, b"[2]", None)})
    assert watch.Web("t0ken", opener).advisories("example/app") == ([1, 2], False)
    assert opener.seen == [(FIRST, "Bearer t0ken"), (NEXT, "Bearer t0ken")]


def test_a_next_page_on_another_host_is_not_followed():
    opener = FakeOpener({FIRST: (200, b"[1]", '<https://example.com/next>; rel="next"')})
    assert watch.Web("t0ken", opener).advisories("example/app") == ([1], False)


def test_an_endless_list_is_cut_and_said_so():
    opener = FakeOpener({FIRST: (200, b"[1]", f'<{FIRST}>; rel="next"')})
    items, cut = watch.Web(None, opener).advisories("example/app")
    assert len(items) == watch.PAGES_MAX and cut
    assert watch._ask(lambda repo: ([ANSWER[0]], True), "example/app")[1] == "the list of advisories was cut short"


def test_a_refused_token_is_dropped_for_public_data():
    opener = FakeOpener({FIRST: ("token refused", b"[1]", None)})
    assert watch.Web("t0ken", opener).advisories("example/app") == ([1], False)
    assert [token for _, token in opener.seen] == ["Bearer t0ken", None]


@pytest.mark.parametrize("problem", [TimeoutError(), urllib.error.URLError("reset"), 502])
def test_a_short_break_is_tried_once_more(problem):
    waits = []
    opener = FakeOpener({FIRST: [(problem, b"", None), (200, b"[1]", None)]})
    assert watch.Web("t0ken", opener, waits.append).advisories("example/app") == ([1], False)
    assert waits == [watch.RETRY_AFTER]
    opener = FakeOpener({FIRST: [(problem, b"", None)] * 2})
    with pytest.raises(OSError):
        watch.Web("t0ken", opener, waits.append).advisories("example/app")
    assert len(opener.seen) == 2


def test_a_repository_that_is_not_there_is_not_asked_again():
    opener = FakeOpener({FIRST: (404, b"", None)})
    with pytest.raises(urllib.error.HTTPError):
        watch.Web(None, opener, lambda s: pytest.fail("waited")).advisories("example/app")
    assert len(opener.seen) == 1


def test_the_token_goes_to_github_only():
    opener = FakeOpener({watch.PYTHON_LINES: (200, b"{}", None)})
    assert watch.Web("t0ken", opener).get(watch.PYTHON_LINES) == {}
    assert opener.seen == [(watch.PYTHON_LINES, None)]
    request = urllib.request.Request(FIRST, headers={"Authorization": "Bearer t0ken"})  # noqa: S310
    follow = watch._SameHost().redirect_request
    assert follow(request, None, 301, "", Message(), NEXT).full_url == NEXT
    for elsewhere in ("https://example.com/x", "http://api.github.com/x"):
        with pytest.raises(urllib.error.HTTPError):
            follow(request, None, 301, "", Message(), elsewhere)


def test_an_answer_that_is_too_large_or_no_list_is_an_error(monkeypatch):
    monkeypatch.setattr(watch, "ANSWER_MAX", 8)
    for body in (b'["123456789"]', b"{}"):
        with pytest.raises(watch.Unreadable):
            watch.Web(None, FakeOpener({FIRST: (200, body, None)})).advisories("example/app")


# --- where it runs --------------------------------------------------------------------------------


def test_the_weekly_job_reads_only_and_shows_the_numbers_first():
    doc = yaml.safe_load((ROOT / ".github" / "workflows" / "app-pack-versions.yml").read_text(encoding="utf-8"))
    assert doc["permissions"] == {"contents": "read"}
    [job] = doc["jobs"].values()
    steps = job["steps"]
    [watching] = [n for n, s in enumerate(steps) if "version_watch.py" in s.get("run", "")]
    [listing] = [n for n, s in enumerate(steps) if "ceiling_report.py" in s.get("run", "")]
    assert watching < listing
    assert "version_watch.py --summary >>" in steps[watching]["run"]  # a public run shows numbers only
    assert steps[watching]["env"]["GITHUB_TOKEN"] == "${{ github.token }}"
    assert "continue-on-error" not in steps[watching] and "||" not in steps[watching]["run"]  # a finding has to end red
    assert steps[listing]["if"] == "${{ !cancelled() }}"
    assert steps[0]["with"]["fetch-depth"] == 0


def test_the_release_steps_rebuild_the_lock_with_the_command_in_its_head():
    head = (ROOT / watch.LOCK).read_text(encoding="utf-8").splitlines()[1].lstrip("# ")
    assert head.startswith("uv pip compile pyproject.toml ")
    wanted = head.replace("pyproject.toml ", "pyproject.toml --upgrade ", 1)
    assert wanted in (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")


def test_the_tool_stays_outside_the_package():
    build = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["hatch"]["build"]
    assert build["targets"]["wheel"]["packages"] == ["src/stackhull"]
    assert [p for p in (ROOT / "src").rglob("*.py") if "version_watch" in p.read_text(encoding="utf-8")] == []
