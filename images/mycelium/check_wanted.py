"""Run in the image: a series without a release waits as a series, and an IMDb number never becomes a name."""

import os
import tempfile

os.environ["DB_PATH"] = f"{tempfile.mkdtemp()}/requests.db"
import db  # noqa: E402
import processor  # noqa: E402
import tmdb  # noqa: E402
import upgrader  # noqa: E402
from webhook_parser import MediaRequest  # noqa: E402


def must(got: object, wanted: object, what: str) -> None:
    """End with an error unless both are the same."""
    if got != wanted:
        raise SystemExit(f"{what}: {got}, not {wanted}")


def wait_for(imdb_id: str, media_type: str, title: str, seasons: list[int]) -> str:
    """Request a title that has no release and return the name it is kept under."""
    processor.process(
        MediaRequest(
            title=title, media_type=media_type, imdb_id=imdb_id, seasons=seasons
        )
    )
    with db._connect() as conn:
        row = conn.execute(
            "SELECT * FROM requests WHERE imdb_id=?", (imdb_id,)
        ).fetchone()
    must(
        (row["status"], row["media_type"]),
        ("wanted", media_type),
        f"the state of {imdb_id}",
    )
    return row["title"]


def films() -> set[str]:
    """Return what is on the list of wanted films."""
    return {row["imdb_id"] for row in db.get_wanted_movies()}


def monitored(imdb_id: str) -> tuple[str, str, str] | None:
    """Return the name, the seasons and the mode a series is monitored with."""
    rows = [s for s in db.get_all_monitored_series() if s["imdb_id"] == imdb_id]
    return (
        (rows[0]["title"], rows[0]["seasons"], rows[0]["monitor_mode"])
        if rows
        else None
    )


def searched_for(imdb_id: str) -> set[int]:
    """Return the seasons whose episodes the series monitor looks for."""
    return {e["season"] for e in db.get_wanted_episodes() if e["imdb_id"] == imdb_id}


def film_search(req: MediaRequest) -> tuple[bool, None]:
    """Stand in for the search for a film: nothing is found, so it has to wait."""
    film_searches.append(req.imdb_id)
    processor._WANTED[req.imdb_id] = "no release"
    return False, None


film_searches: list[str] = []
db.init()
get_setting = processor._settings.get
processor._settings.get = lambda key, *rest: (
    True if key.startswith("CATBOX_") else get_setting(key, *rest)
)
processor._process_movie = film_search
processor._fetch_season_candidates = (
    lambda *args, **more: []
)  # the search for a series finds nothing at all
tmdb.find_by_imdb = lambda imdb_id, kind="movie": 7
tmdb.release_date = lambda *args: None
tmdb.get_season_episodes = lambda tmdb_id, season: [
    {"episode_number": 1, "air_date": "2020-01-01"}
]
tmdb.get_show_info = lambda tmdb_id: {"name": "A series"}
tmdb.display_title = lambda imdb_id, media_type="movie": f"A {media_type} (2020)"

# folders of series have no year in their name, those of films do
must(
    wait_for("tt0000001", "series", "tt0000001", [2]),
    "A series",
    "the name of a series known by its number",
)
must(monitored("tt0000001"), ("A series", "2", "all"), "a new series in the monitor")
must(searched_for("tt0000001"), {2}, "the seasons of a new series")
must(films(), set(), "wanted films after a series")
must(
    wait_for("tt0000002", "movie", "tt0000002", []),
    "A movie (2020)",
    "the name of a film known by its number",
)
must(films(), {"tt0000002"}, "wanted films after a film")

# a series that is monitored already keeps its settings, and the requested season is searched for
for imdb_id, mode in (("tt0000003", "selected"), ("tt0000004", "future")):
    db.upsert_monitored_series(imdb_id, 7, "Known", [1], monitor_mode=mode)
    must(
        wait_for(imdb_id, "series", imdb_id, [3]),
        "Known",
        "the name of a monitored series",
    )
    must(monitored(imdb_id), ("Known", "1", mode), "a series monitored before")
    must(searched_for(imdb_id), {3}, "the requested season of a monitored series")

# a title requested as a film first and as a series later is a series
wait_for("tt0000005", "movie", "Both", [])
wait_for("tt0000005", "series", "Both", [1])
must(
    "tt0000005" in films(),
    False,
    "a series that was a film before, on the list of films",
)

# a title whose folder is named by the number keeps it, because Mycelium's "fix titles" looks for it
db.insert_virtual_item(
    "token",
    "hash",
    "magnet",
    "x",
    "series",
    strm_path="/m/series/tt0000006/x.strm",
    imdb_id="tt0000006",
)
must(
    wait_for("tt0000006", "series", "tt0000006", [1]),
    "tt0000006",
    "the name of a title with an old folder",
)

# without an answer from TMDB the number stays and the request works; the series is handed over later
tmdb.display_title = lambda imdb_id, media_type="movie": None
tmdb.find_by_imdb = lambda imdb_id, kind="movie": 1 / 0
must(
    wait_for("tt0000007", "series", "tt0000007", [4]),
    "tt0000007",
    "a name TMDB does not know",
)
film_searches.clear()
upgrader.recheck_wanted()
must(film_searches, ["tt0000002"], "searches for films while TMDB is away")
must(films(), {"tt0000002", "tt0000007"}, "the list of films while TMDB is away")

# that is also how a series leaves the list that an earlier version put it on
tmdb.find_by_imdb = lambda imdb_id, kind="movie": 7
film_searches.clear()
upgrader.recheck_wanted()
must(film_searches, ["tt0000002"], "searches for films")
must(films(), {"tt0000002"}, "the list of films")
must(
    monitored("tt0000007"),
    ("A series", "4", "all"),
    "a series from the list of films in the monitor",
)
must(searched_for("tt0000007"), {4}, "the seasons of a series from the list of films")
print("a series waits as a series, under its name")
