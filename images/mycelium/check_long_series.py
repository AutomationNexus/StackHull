"""Run in the image: the daily clean-up keeps every episode of a season with more than 99, and still removes real duplicates."""

import os
import tempfile
from pathlib import Path

data = tempfile.mkdtemp()
os.environ["DB_PATH"] = f"{data}/requests.db"
os.environ["MEDIA_PATH"] = f"{data}/media"
import cleanup  # noqa: E402
import db  # noqa: E402
import strm_generator  # noqa: E402


def must(got: object, wanted: object, what: str) -> None:
    """End with an error unless both are the same."""
    if got != wanted:
        raise SystemExit(f"{what}: {got}, not {wanted}")


def add(folder: str, name: str) -> Path:
    """Write one entry of the series library."""
    path = Path(cleanup.MEDIA_PATH) / "series" / folder / "Season 01" / f"{name}.strm"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("http://127.0.0.1/stream/example", encoding="utf-8")
    return path


db.init()
must(str(cleanup.MEDIA_PATH), f"{data}/media", "the media folder")
episodes = [1, 10, 11, 12, 99, 100, 101, 110, 119, 120, 1000, 1001]
kept = {add("Long Show", f"Long Show S01E{n:02d}") for n in episodes}
twice = {add("Short Show", f"Short Show S01E05 {q}") for q in ("720p", "1080p")}

removed, _ = cleanup._remove_duplicates(
    cleanup._collect_strm_files(), db.insert_cleanup_run()
)
must(removed, 1, "removed entries")
must(
    {p for p in kept if not p.exists()},
    set(),
    "episodes of a long season that are gone",
)
must(
    {p.name for p in twice if p.exists()},
    {"Short Show S01E05 1080p.strm"},
    "what is left of an episode that was there twice",
)

for n in (5, 99, 100, 1001):
    info = strm_generator._parse_info(
        "Long Show S01 1080p", f"Long.Show.S01E{n:02d}.mkv"
    )
    must((info["season"], info["episode"]), (1, n), f"the number read from episode {n}")
print("ok")
