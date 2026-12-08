"""Render the PWA icons from the brand mark (frontend/public/favicon.svg) — the one source of truth.

Run from ``frontend/``: ``python scripts/make-icons.py``. Everything is drawn at 4x and downsampled,
so the edges stay smooth; the colours are the favicon's own Glacier values (an icon file cannot read
the page's tokens). The manifestable icons are full-bleed (``any``) and one padded ``maskable`` copy.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

PUBLIC = Path(__file__).resolve().parent.parent / "public"
TOP, BOTTOM = (0x5F, 0xC4, 0xD6), (0x15, 0x7A, 0x8E)  # favicon gradient
WHITE = (255, 255, 255, 255)
S = 4  # supersampling factor


def gradient(size: int) -> Image.Image:
    """A diagonal Glacier gradient, top-left to bottom-right (built small and scaled up)."""
    small = Image.new("RGBA", (64, 64))
    px = small.load()
    for y in range(64):
        for x in range(64):
            t = (x + y) / 126
            px[x, y] = (*[round(a + (b - a) * t) for a, b in zip(TOP, BOTTOM, strict=True)], 255)
    return small.resize((size, size), Image.BICUBIC)


def mark(size: int, *, radius_ratio: float, scale: float = 1.0) -> Image.Image:
    """The favicon mark at ``size``: a rounded gradient square, a white ring and three dots."""
    big = size * S
    base = gradient(big)
    if radius_ratio:
        mask = Image.new("L", (big, big), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), radius=round(big * radius_ratio), fill=255)
        base.putalpha(mask)
    d = ImageDraw.Draw(base)
    c = big / 2
    ring = big * 6 / 32 * scale
    stroke = max(2, round(big * 2.2 / 32 * scale))
    d.ellipse((c - ring, c + big * 0.5 / 32 * scale - ring, c + ring, c + big * 0.5 / 32 * scale + ring),
              outline=WHITE, width=stroke)
    dot = big * 2.3 / 32 * scale
    for cx, cy in ((16, 7), (24.5, 21.5), (7.5, 21.5)):
        x, y = (cx - 16) * big / 32 * scale + c, (cy - 16) * big / 32 * scale + c
        d.ellipse((x - dot, y - dot, x + dot, y + dot), fill=WHITE)
    return base.resize((size, size), Image.LANCZOS)


def write(name: str, img: Image.Image) -> None:
    path = PUBLIC / name
    img.save(path, "PNG", optimize=True)
    print(f"wrote {path} ({path.stat().st_size} bytes)")


if __name__ == "__main__":
    for size in (192, 512):
        write(f"icon-{size}.png", mark(size, radius_ratio=9 / 32))
    write("icon-maskable-512.png", mark(512, radius_ratio=0, scale=0.62))  # the safe zone inside the mask
    write("icon-180.png", mark(180, radius_ratio=9 / 32))  # iOS home screen (no rounding of its own)
