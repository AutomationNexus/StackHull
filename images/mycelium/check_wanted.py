"""Run in the image: a series without a release waits as a series, and an IMDb number never becomes a name."""

import os
import tempfile

os.environ["DB_PATH"] = f"{tempfile.mkdtemp()}/requests.db"
import db  # noqa: E402
import monitor  # noqa: E402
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


def status(imdb_id: str, season: int) -> list[str]:
    """Return the states of a season's episodes in the series monitor."""
    return [
        e["status"]
        for e in db.get_all_wanted_episodes()
        if (e["imdb_id"], e["season"]) == (imdb_id, season)
    ]


def tmdb_answers(path: str, *args: object, **more: object) -> dict | None:
    """Stand in for TMDB: series 7 has five seasons, the fifth has not aired; tt0000009 is a film."""
    if tmdb_is_away:
        return None  # what Mycelium makes of an error
    path = path.strip("/")
    if path.startswith("find/"):
        film = path.endswith("tt0000009")
        return {
            "movie_results": [{"id": 9}] if film else [],
            "tv_results": [] if film else [{"id": 7}],
        }
    if "/season/" in path:
        if path.endswith("/6"):
            return {"episodes": []}
        date = "2090-01-01" if path.endswith("/5") else "2020-01-01"
        return {"episodes": [{"episode_number": 1, "air_date": date}]}
    return {"name": "A series", "number_of_seasons": 5}


def film_search(req: MediaRequest) -> tuple[bool, None]:
    """Stand in for the search for a film: nothing is found, so it has to wait."""
    film_searches.append(req.imdb_id)
    processor._WANTED[req.imdb_id] = "no release"
    return False, None


film_searches: list[str] = []
tmdb_is_away = False
db.init()
get_setting = processor._settings.get
processor._settings.get = lambda key, *rest: (
    True if key.startswith("CATBOX_") else get_setting(key, *rest)
)
processor._process_movie = film_search
processor._fetch_season_candidates = (
    lambda *args, **more: []
)  # the search for a series finds nothing at all
tmdb._get = tmdb_answers
tmdb.release_date = lambda *args: None
tmdb.display_title = lambda imdb_id, media_type="movie": (
    None if tmdb_is_away else f"A {media_type} (2020)"
)
searches: list[tuple[str, int]] = []
monitor._retry_episode = lambda ep: searches.append((ep["imdb_id"], ep["season"]))

# folders of series have no year in their name, those of films do
must(
    wait_for("tt0000001", "series", "tt0000001", [2]),
    "A series",
    "the name of a series known by its number",
)
must(
    monitored("tt0000001"), ("A series", "2", "selected"), "a new series in the monitor"
)
must(searched_for("tt0000001"), {2}, "the seasons of a new series")
must(films(), set(), "wanted films after a series")
monitor.run_series_check()
must(monitored("tt0000001"), ("A series", "2", "selected"), "a series after a check")
must(searches, [("tt0000001", 2)], "the searches of a check")

# an episode that is registered is not searched for again
db.insert_virtual_item(
    "t2", "h2", "magnet", "A series", "series", imdb_id="tt0000001", season=2, episode=1
)
searches.clear()
monitor.run_series_check()
must((searches, status("tt0000001", 2)), ([], ["found"]), "an episode it has")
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
    must(monitored(imdb_id), ("Known", "1,3", mode), "a series monitored before")
    must(searched_for(imdb_id), {3}, "the requested season of a monitored series")

# an episode that has not aired is searched for once it has
wait_for("tt0000003", "series", "Known", [5])
must(status("tt0000003", 5), ["not_aired"], "an episode before it airs")
today = monitor._TODAY
monitor._TODAY = lambda: "2090-01-02"
searches.clear()
monitor.run_series_check()
monitor._TODAY = today
must(("tt0000003", 5) in searches, True, "a search for an episode that has aired")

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

# without an answer from TMDB the number stays and the request waits; nothing takes it for a film
tmdb_is_away = True
must(
    wait_for("tt0000007", "series", "tt0000007", [4]),
    "tt0000007",
    "a name TMDB does not give",
)
must(monitored("tt0000007"), None, "a new series in the monitor while TMDB is away")
wait_for("tt0000004", "series", "Known", [2])  # aired, and its mode is "future"
wait_for("tt0000009", "series", "Really a film", [1])
retries = {r["imdb_id"] for r in db.get_pending_retries()}
must("tt0000007" in retries, True, "another search for a series TMDB does not give")
waiting = {"tt0000002", "tt0000004", "tt0000007", "tt0000009"}
film_searches.clear()
upgrader.recheck_wanted()
must(film_searches, ["tt0000002"], "searches for films while TMDB is away")
must(films(), waiting, "the list of films while TMDB is away")

# later the series go to the monitor, and the film that was requested as a series is searched for
tmdb_is_away = False
film_searches.clear()
upgrader.recheck_wanted()
must(sorted(film_searches), ["tt0000002", "tt0000009"], "searches for films")
must(films(), {"tt0000002", "tt0000009"}, "the list of films")
must(monitored("tt0000009"), None, "a film in the monitor")
must(
    monitored("tt0000007"),
    ("A series", "4", "selected"),
    "a series from the list of films in the monitor",
)
must(searched_for("tt0000007"), {4}, "the seasons of a series from the list of films")
must(2 in searched_for("tt0000004"), True, "a season requested while TMDB was away")

# Mycelium cleans titles after each start and adds seasons it found; both name no mode
db.upsert_monitored_series(
    "tt0000018", 7, "A series (US)", [2], monitor_mode="selected"
)
db.upsert_monitored_series("tt0000018", 7, "A series", [2])
monitor.add_series("tt0000018", "A series", [1])
must(monitored("tt0000018"), ("A series", "1,2", "selected"), "a series added again")

print("a series waits as a series, under its name")
