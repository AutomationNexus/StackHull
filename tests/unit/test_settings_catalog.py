"""The settings catalog: every declared variable is a setting or a recorded, reviewed constant.

``tools/env_catalog.py`` generates ``docs/settings-catalog.md`` from the manifests and the review
record in ``docs/settings-catalog.yml``; these tests keep both current. A new or changed constant
fails here until it is either exposed as a setting or recorded (with why) in the review record,
and an image bump fails until the catalog says which tag was actually reviewed.
"""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]


def _load():
    spec = importlib.util.spec_from_file_location("env_catalog", ROOT / "tools" / "env_catalog.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


catalog = _load()


@pytest.mark.parametrize("app_id", sorted(catalog.manifests()))
def test_every_app_has_a_review_record(app_id):
    entry = catalog.review().get(app_id)
    assert entry is not None, f"{app_id} needs an entry in docs/settings-catalog.yml"
    assert entry.get("reviewed_image"), f"{app_id} must record the image tag that was reviewed"


def test_the_review_record_matches_the_manifests():
    assert catalog.problems() == []


def test_the_catalog_document_is_current():
    assert (ROOT / "docs" / "settings-catalog.md").read_text(encoding="utf-8") == catalog.render(), (
        "docs/settings-catalog.md is stale; run: python tools/env_catalog.py --write"
    )


def test_the_check_exit_code_is_clean():
    assert catalog.main(["--check"]) == 0
