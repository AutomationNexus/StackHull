"""The docs screenshots (docs/assets/screenshots) are public files, so what is inside them is pinned.

They are produced by ``frontend/e2e/docs-screenshots.spec.ts`` (``CS_DOCS_SHOTS=1``) and rewritten by
``frontend/e2e/png-strip.ts`` so that only the chunks a decoder needs remain: no text chunk, no timestamp, no
colour profile, no EXIF. The repo hygiene test skips binaries, so this is the check on the images themselves.
"""

from __future__ import annotations

import pathlib
import re
import struct
import zlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
SHOTS = DOCS / "assets" / "screenshots"
EXPECTED = {"store-dark.png", "apps-light.png", "update-diff-dark.png", "doctor-light.png"}
ALLOWED_CHUNKS = {b"IHDR", b"PLTE", b"IDAT", b"IEND"}
SIGNATURE = b"\x89PNG\r\n\x1a\n"
WIDTH = 1440
MAX_BYTES = 600 * 1024
SITE_EXCLUDED = {"announce.md"}  # mkdocs.yml exclude_docs: not a page of the site
IMAGE_REF = re.compile(r"!\[[^\]]*\]\(([^)\s]+)")


def _chunks(data: bytes) -> list[tuple[bytes, bytes, int]]:
    assert data[:8] == SIGNATURE, "not a PNG"
    out, pos = [], 8
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        kind = data[pos + 4 : pos + 8]
        body = data[pos + 8 : pos + 8 + length]
        (crc,) = struct.unpack(">I", data[pos + 8 + length : pos + 12 + length])
        assert crc == zlib.crc32(kind + body), f"bad CRC in {kind!r}"
        out.append((kind, body, length))
        pos += 12 + length
    return out


def _shots() -> list[pathlib.Path]:
    if not SHOTS.is_dir():
        pytest.skip("no docs/assets/screenshots (an sdist without the docs)")
    return sorted(SHOTS.glob("*.png"))


def test_the_four_shots_are_there() -> None:
    assert {p.name for p in _shots()} >= EXPECTED


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_a_shot_carries_no_metadata_and_is_1440_wide(name: str) -> None:
    path = SHOTS / name
    if not path.exists():
        pytest.skip("no docs/assets/screenshots (an sdist without the docs)")
    chunks = _chunks(path.read_bytes())
    kinds = [k for k, _, _ in chunks]
    assert set(kinds) <= ALLOWED_CHUNKS, f"{name} carries extra chunks: {sorted(set(kinds) - ALLOWED_CHUNKS)}"
    assert kinds[0] == b"IHDR" and kinds[-1] == b"IEND"
    width, height = struct.unpack(">II", chunks[0][1][:8])
    assert width == WIDTH, f"{name} is {width} px wide"
    assert height > 0


def test_a_shot_stays_under_the_size_cap() -> None:
    for path in _shots():
        assert path.stat().st_size <= MAX_BYTES, f"{path.name} is {path.stat().st_size} bytes (cap {MAX_BYTES})"


def test_every_image_the_docs_reference_exists() -> None:
    if not DOCS.is_dir():
        pytest.skip("no docs directory")
    missing = []
    for md in sorted(DOCS.rglob("*.md")):
        for ref in IMAGE_REF.findall(md.read_text(encoding="utf-8")):
            if re.match(r"[a-z]+:", ref):  # an external URL, not a file of ours
                continue
            if not (md.parent / ref.split("#")[0]).resolve().is_file():
                missing.append(f"{md.relative_to(ROOT).as_posix()} -> {ref}")
    assert missing == []


def test_every_shot_is_used_by_the_docs() -> None:
    """Each shot is embedded as a real image in a page of the site (announce.md is excluded from the build)."""
    shots = _shots()
    if not DOCS.is_dir():
        pytest.skip("no docs directory")
    used: set[str] = set()
    for md in sorted(DOCS.rglob("*.md")):
        if md.relative_to(DOCS).as_posix() in SITE_EXCLUDED:
            continue
        for ref in IMAGE_REF.findall(md.read_text(encoding="utf-8")):
            if not re.match(r"[a-z]+:", ref):
                used.add((md.parent / ref.split("#")[0]).resolve().name)
    assert sorted(p.name for p in shots if p.name not in used) == []
