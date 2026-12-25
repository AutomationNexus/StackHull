"""Render the reader-facing brand images in ``docs/assets/``: the social card and the README lockups.

Run from ``frontend/`` after ``npm ci``: ``python scripts/make-brand-images.py``. It needs Pillow and a Chrome or
Chromium binary (``CHROME=/path/to/chrome`` overrides the search): the page is laid out in headless Chrome with the
panel's own Archivo file (``@fontsource-variable/archivo``, latin slice from ``node_modules``) so the wordmark is
real Archivo, not a system fallback, then screenshotted and re-saved through Pillow, which keeps only the chunks a
decoder needs (no text chunk, timestamp or colour profile).

Outputs:

* ``social-card.png``: 1280 x 640, opaque, the lockup and one line of description on the dark page colour
  (also the size of a repository's social preview).
* ``lockup-light.png`` and ``lockup-dark.png``: the lockup on a transparent ground at 4x (544 x 128), for the
  README header (``<picture>`` picks the dark one in a dark scheme).

The mark's path data comes from ``make-icons.py`` (one drawing for every file). The colours are the design
system's: ``#5fc4d6`` glyph and ``#e5e9f0`` word on dark, ``#157a8e`` glyph and ``#111827`` word on light.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
FRONTEND = HERE.parent
DOCS_ASSETS = FRONTEND.parent / "docs" / "assets"
FONT = FRONTEND / "node_modules" / "@fontsource-variable" / "archivo" / "files" / "archivo-latin-wdth-normal.woff2"

DESCRIPTION = "Install and run self-hosted apps on one Linux host with Docker."
DARK = {"glyph": "#5fc4d6", "word": "#e5e9f0", "page": "#0b0f17", "muted": "#adb6c4"}
LIGHT = {"glyph": "#157a8e", "word": "#111827"}


def _load_shapes():
    spec = importlib.util.spec_from_file_location("make_icons", HERE / "make-icons.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def lockup_svg(width: int, height: int, glyph: str, word: str) -> str:
    """Return the lockup (mark, then ``StackHull`` in Archivo 700) on a 136 x 32 grid, drawn at ``width`` x ``height``."""
    shapes = _load_shapes()
    paths = "".join(f'<path d="{d}"/>' for d in (shapes.SLAB + shapes.SLOT, *shapes.CHEVRONS))
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 136 32">'
        f'<g fill="{glyph}">{paths}</g>'
        f'<text x="36" y="22.5" fill="{word}" font-family="\'Archivo Variable\'" font-size="17" font-weight="700" '
        f'letter-spacing="-0.2">StackHull</text></svg>'
    )


def page(body: str, width: int, height: int, background: str) -> str:
    """Return the HTML page that draws ``body`` on ``background`` with the Archivo font inlined."""
    return (
        "<!doctype html><meta charset=utf-8><style>"
        f"@font-face{{font-family:'Archivo Variable';font-weight:100 900;font-stretch:62% 125%;"
        f"src:url('{FONT.as_uri()}') format('woff2')}}"
        f"html,body{{margin:0;width:{width}px;height:{height}px;background:{background};overflow:hidden}}"
        "</style>" + body
    )


def chrome() -> str:
    """Return the path of an installed Chrome or Chromium."""
    candidates = [
        os.environ.get("CHROME", ""),
        shutil.which("google-chrome") or "",
        shutil.which("chromium") or "",
        shutil.which("chrome") or "",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ]
    for c in candidates:
        if c and Path(c).exists():
            return c
    sys.exit("no Chrome or Chromium found: set CHROME=/path/to/chrome")


def shoot(html: str, width: int, height: int, *, transparent: bool) -> Image.Image:
    """Take a headless browser screenshot of ``html`` at ``width`` x ``height``."""
    with tempfile.TemporaryDirectory() as tmp:
        src, shot = Path(tmp) / "page.html", Path(tmp) / "shot.png"
        src.write_text(html, encoding="utf-8")
        cmd = [chrome(), "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
               f"--window-size={width},{height}", "--virtual-time-budget=3000", f"--screenshot={shot}"]
        if transparent:
            cmd.append("--default-background-color=00000000")
        subprocess.run([*cmd, src.as_uri()], check=True, capture_output=True)
        return Image.open(shot).copy()


def save(img: Image.Image, name: str) -> None:
    """Write ``img`` as an optimised PNG to the docs assets."""
    path = DOCS_ASSETS / name
    img.save(path, "PNG", optimize=True)
    print(f"wrote {path} ({path.stat().st_size} bytes)")


if __name__ == "__main__":
    if not FONT.exists():
        sys.exit(f"missing {FONT}: run `npm ci` in frontend/ first")
    # Social card: the lockup centred, one line of description under it, a 120 px margin all round.
    card = (
        '<div style="display:flex;flex-direction:column;align-items:center;justify-content:center;gap:44px;'
        'width:1280px;height:640px;box-sizing:border-box;padding:0 120px;text-align:center">'
        + lockup_svg(680, 160, DARK["glyph"], DARK["word"])
        + f'<div style="font:500 30px/1.35 \'Archivo Variable\';color:{DARK["muted"]}">{DESCRIPTION}</div></div>'
    )
    save(shoot(page(card, 1280, 640, DARK["page"]), 1280, 640, transparent=False).convert("RGB"), "social-card.png")
    for name, colours in (("lockup-light.png", LIGHT), ("lockup-dark.png", DARK)):
        body = lockup_svg(544, 128, colours["glyph"], colours["word"])
        save(shoot(page(body, 544, 128, "transparent"), 544, 128, transparent=True).convert("RGBA"), name)
