"""Render the icon files from the StackHull mark: the PWA / home-screen PNGs and ``favicon.ico``.

Run from ``frontend/``: ``python scripts/make-icons.py`` (Pillow only; no SVG rasteriser is needed, the mark is
plain path data that is flattened and drawn here). Everything is drawn at 4x or 8x and downsampled so the edges
stay smooth.

The drawing is the three shapes below (a slab over two chevrons on a 32-unit grid, glyph x 4-28, y 2-30). The
same path data is in ``src/components/Brand.tsx``, ``public/favicon.svg`` (small form, no slot),
``docs/assets/favicon.svg`` (equal copy) and ``docs/assets/logo.svg``; ``src/brandAssets.test.ts`` fails when
any of them drifts from these constants.

Outputs (all in ``public/``):

* ``icon-192.png``, ``icon-512.png``, ``icon-maskable-512.png``, ``icon-180.png``: an opaque ``#157a8e`` square
  with the white glyph at 62 % of the square. The same drawing serves ``purpose: any`` and ``maskable`` (the
  glyph's farthest point is 27 % from the centre, inside the 40 % maskable safe zone), and the corners are
  opaque, as an apple-touch-icon needs.
* ``favicon.ico``: the glyph in ``#157a8e`` on a transparent ground, 16 px in the small form (no slot), 32 px
  and 48 px in the full mark. ``#157a8e`` holds 3:1 on light and dark tab strips.
"""

from __future__ import annotations

import math
import re
import struct
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw

PUBLIC = Path(__file__).resolve().parent.parent / "public"

TEAL = (0x15, 0x7A, 0x8E)
WHITE = (255, 255, 255)
GLYPH_SCALE = 0.62  # glyph size inside the opaque square

SLAB = (
    "M16.714 2.387L27.476 8.216A1 1 0 0 1 28 9.096L28 9.904A1 1 0 0 1 27.476 10.784L16.595 16.678"
    "A1.25 1.25 0 0 1 15.405 16.678L4.524 10.784A1 1 0 0 1 4 9.904L4 9.096A1 1 0 0 1 4.524 8.216"
    "L15.286 2.387A1.5 1.5 0 0 1 16.714 2.387Z"
)
SLOT = "M12.75 7.75A1.75 1.75 0 0 0 12.75 11.25H19.25A1.75 1.75 0 0 0 19.25 7.75Z"
CHEVRONS = (
    "M6.214 13.699L14.567 18.224A3.009 3.009 0 0 0 17.433 18.224L25.786 13.699A1.5 1.5 0 0 1 28 15.018"
    "L28 16.404A1 1 0 0 1 27.476 17.284L16.595 23.178A1.25 1.25 0 0 1 15.405 23.178L4.524 17.284"
    "A1 1 0 0 1 4 16.404L4 15.018A1.5 1.5 0 0 1 6.214 13.699Z",
    "M6.214 20.199L14.567 24.724A3.009 3.009 0 0 0 17.433 24.724L25.786 20.199A1.5 1.5 0 0 1 28 21.518"
    "L28 22.904A1 1 0 0 1 27.476 23.784L16.595 29.678A1.25 1.25 0 0 1 15.405 29.678L4.524 23.784"
    "A1 1 0 0 1 4 22.904L4 21.518A1.5 1.5 0 0 1 6.214 20.199Z",
)

Point = tuple[float, float]
_TOKEN = re.compile(r"([MLHAZ])|(-?\d*\.?\d+)")


def _arc(p1: Point, r: float, large: int, sweep: int, p2: Point, steps: int = 24) -> list[Point]:
    """Points along a circular SVG arc from ``p1`` to ``p2`` (endpoint form, SVG 1.1 appendix F.6.5)."""
    (x1, y1), (x2, y2) = p1, p2
    hx, hy = (x1 - x2) / 2, (y1 - y2) / 2
    half = math.hypot(hx, hy)
    if half == 0:
        return []
    r = max(r, half)  # a radius that is too small is scaled up until the arc fits
    k = math.sqrt(max(r * r - half * half, 0.0)) / half
    sign = 1 if large != sweep else -1
    cxp, cyp = sign * k * hy, sign * k * -hx
    cx, cy = cxp + (x1 + x2) / 2, cyp + (y1 + y2) / 2
    start = math.atan2(y1 - cy, x1 - cx)
    delta = math.atan2(y2 - cy, x2 - cx) - start
    if sweep and delta < 0:
        delta += 2 * math.pi
    elif not sweep and delta > 0:
        delta -= 2 * math.pi
    return [(cx + r * math.cos(start + delta * i / steps), cy + r * math.sin(start + delta * i / steps))
            for i in range(1, steps + 1)]


def subpaths(d: str) -> list[list[Point]]:
    """Flatten absolute ``M L H A Z`` path data into one polygon per subpath."""
    tokens = [m.group(1) or float(m.group(2)) for m in _TOKEN.finditer(d)]
    out: list[list[Point]] = []
    pts: list[Point] = []
    i = 0
    cmd = ""
    while i < len(tokens):
        if isinstance(tokens[i], str):
            cmd = tokens[i]  # type: ignore[assignment]
            i += 1
            if cmd == "Z":
                if pts:
                    out.append(pts)
                pts = []
                continue
        if cmd == "M":
            pts = [(tokens[i], tokens[i + 1])]  # type: ignore[list-item]
            i += 2
            cmd = "L"  # further pairs after a move are implicit lines
        elif cmd == "L":
            pts.append((tokens[i], tokens[i + 1]))  # type: ignore[arg-type]
            i += 2
        elif cmd == "H":
            pts.append((tokens[i], pts[-1][1]))  # type: ignore[arg-type]
            i += 1
        elif cmd == "A":
            rx, ry, _rot, large, sweep, x, y = tokens[i : i + 7]
            if rx != ry:
                raise ValueError("only circular arcs are drawn")
            pts += _arc(pts[-1], rx, int(large), int(sweep), (x, y))  # type: ignore[arg-type]
            i += 7
        else:
            raise ValueError(f"unsupported path command {cmd!r}")
    return out


def _area(poly: list[Point]) -> float:
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1], strict=True)) / 2


def glyph_mask(size: int, *, slot: bool, scale: float = 1.0) -> Image.Image:
    """Return the glyph as an ``L`` mask (255 inside) at ``size`` px; ``scale`` shrinks it around the centre."""
    ss = 8 if size <= 256 else 4
    big = size * ss
    unit = big / 32 * scale
    offset = big / 2 - 16 * unit
    mask = Image.new("L", (big, big), 0)
    draw = ImageDraw.Draw(mask)
    for d in (SLAB + (SLOT if slot else ""), *CHEVRONS):
        polys = subpaths(d)
        outer = _area(polys[0]) > 0
        # A subpath wound against the first one is a hole (the slot); draw outers first, then cut the holes.
        for poly in polys:
            if (_area(poly) > 0) == outer:
                draw.polygon([(x * unit + offset, y * unit + offset) for x, y in poly], fill=255)
        for poly in polys:
            if (_area(poly) > 0) != outer:
                draw.polygon([(x * unit + offset, y * unit + offset) for x, y in poly], fill=0)
    return mask.resize((size, size), Image.LANCZOS)


def tile(size: int) -> Image.Image:
    """Return the app-icon form: an opaque teal square with the white glyph at 62 %."""
    img = Image.new("RGB", (size, size), TEAL)
    img.paste(Image.new("RGB", (size, size), WHITE), mask=glyph_mask(size, slot=True, scale=GLYPH_SCALE))
    return img


def glyph(size: int, *, slot: bool) -> Image.Image:
    """Return the glyph alone in teal on a transparent ground (an ICO frame)."""
    img = Image.new("RGBA", (size, size), (*TEAL, 0))
    img.putalpha(glyph_mask(size, slot=slot))
    return img


def ico(frames: list[Image.Image]) -> bytes:
    """Return an ICO holding each frame as an embedded PNG (every frame is below 256 px)."""
    blobs = []
    for frame in frames:
        buf = BytesIO()
        frame.save(buf, "PNG", optimize=True)
        blobs.append(buf.getvalue())
    head = struct.pack("<HHH", 0, 1, len(frames))
    offset = len(head) + 16 * len(frames)
    entries = b""
    for frame, blob in zip(frames, blobs, strict=True):
        w, h = frame.size
        entries += struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    return head + entries + b"".join(blobs)


def write(name: str, data: bytes) -> None:
    """Write ``data`` to ``name`` in the public folder and print its size."""
    path = PUBLIC / name
    path.write_bytes(data)
    print(f"wrote {path} ({len(data)} bytes)")


def png(img: Image.Image) -> bytes:
    """Return ``img`` as optimised PNG bytes."""
    buf = BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


if __name__ == "__main__":
    for size in (192, 512):
        write(f"icon-{size}.png", png(tile(size)))
    write("icon-maskable-512.png", png(tile(512)))
    write("icon-180.png", png(tile(180)))
    write("favicon.ico", ico([glyph(16, slot=False), glyph(32, slot=True), glyph(48, slot=True)]))
