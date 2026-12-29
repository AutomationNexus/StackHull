"""Read files of the mounted share as a player does: a little of the start first, then on from there."""

import sys
from pathlib import Path

for number in range(8):
    film = Path(sys.argv[1], "movies", "Many", f"{number}.mkv")
    with film.open("rb", buffering=0) as handle:
        handle.read(65536)
    data = film.read_bytes()
    # fake_mycelium.py sends ones only
    wrong = len(data) - data.count(1)
    print(film.name, len(data), "bytes,", wrong, "wrong, the first at", len(data) - len(data.lstrip(b"\1")) and data.find(0))
    if wrong or len(data) != 48 * 2**20:
        sys.exit(1)
