"""Run in the image: a title is only taken in its original language or the preferred one."""

import os
import pathlib
import subprocess
import tempfile
import types

os.environ["DB_PATH"] = f"{tempfile.mkdtemp()}/requests.db"
os.environ["AUDIO_LANGUAGE_PREFERENCE"] = "en"
import blacklist  # noqa: E402
import catbox  # noqa: E402
import db  # noqa: E402
import language_rule  # noqa: E402
import settings  # noqa: E402
import strm_generator  # noqa: E402
import tmdb  # noqa: E402
import torbox  # noqa: E402
import torrentio  # noqa: E402
import upgrader  # noqa: E402
from torrentio import TorrentioStream  # noqa: E402

ON = "ONLY_ORIGINAL_OR_PREFERRED"
# id -> original language and name, as TMDB tells them
FILMS = {
    "tt01": ("de", "Fatherland"),
    "tt02": ("hi", "King"),
    "tt03": ("en", "The Italian Job"),
    "tt04": ("ru", "Brat"),
    "tt05": ("ja", "Tokyo Story"),
    "tt06": ("en", "The French Connection"),
    "tt07": ("mn", "The Weeping Camel"),
    "tt08": ("xx", "Samsara"),
}
SERIES = {"tt11": ("en", "Ghosts"), "tt12": ("ko", "Sweet Home")}


def must(got: object, wanted: object, what: str) -> None:
    """End with an error unless both are the same."""
    if got != wanted:
        raise SystemExit(f"{what}: {got}, not {wanted}")


def tmdb_answers(path: str, *args: object, **more: object) -> dict | None:
    """Stand in for TMDB."""
    last = path.rsplit("/", 1)[1]
    if last in FILMS:
        original, name = FILMS[last]
        film = {"id": 1, "original_language": original, "title": name}
        return {"movie_results": [film], "tv_results": []}
    if last in SERIES:
        original, name = SERIES[last]
        series = {"id": 2, "original_language": original, "name": name}
        return {"movie_results": [], "tv_results": [series]}
    if "/season/" in path:
        return {"episodes": [{"episode_number": 3, "name": "The Spanish Guest"}]}
    return None


def taken(imdb_id: str, title: str, season: int | None = None) -> bool:
    """Say whether a release with this name is kept."""
    stream = TorrentioStream(
        name="Torrentio",
        title=title,
        info_hash="a" * 40,
        quality="1080p",
        seeders=1,
        size_gb=1.0,
        is_season_pack=False,
    )
    episode = 3 if season else None
    return bool(language_rule.filter_streams([stream], imdb_id, season, episode))


def register(token: str, imdb_id: str, languages: list[str | None], **more: object) -> None:
    """Put a file in the catalogue, with the audio its probe found."""
    values = {
        "token": token,
        "info_hash": token * 40,
        "magnet": "magnet:",
        "title": imdb_id,
        "media_type": "series" if imdb_id in SERIES else "movie",
        "strm_path": f"{tempfile.mkdtemp()}/{token}.strm",
        "imdb_id": imdb_id,
        "created_at": "2099-01-01 00:00:00",
        **more,
    }
    with db._connect() as conn:
        conn.execute(
            f"INSERT INTO virtual_items ({', '.join(values)}) "  # noqa: S608
            f"VALUES ({', '.join('?' * len(values))})",
            tuple(values.values()),
        )
        conn.commit()
    audio = [{"tags": {"language": lang} if lang else {}} for lang in languages]
    db.save_spore_tracks(token, {"audio": audio, "subs": []})


def registered() -> str:
    """Return the tokens in the catalogue."""
    return "".join(sorted(i["token"] for i in db.get_all_virtual_items()))


db.init()
tmdb._get = tmdb_answers
released: list = []
torbox.delete_torrent = released.append

must(taken("tt01", "Fatherland.2026.[Esp].1080p"), True, "a Spanish release while it is off")
register("z", "tt01", ["spa"])
must((language_rule.sweep(), registered()), (0, "z"), "the check while it is off")
db.delete_virtual_item("z")
settings.set(ON, True)
must(language_rule.enabled(), True, "the setting")

for imdb_id, season, title, wanted in (
    ("tt01", None, "Fatherland.2026.P.WEB-DL.1080p", True),
    ("tt01", None, "Fatherland (2026) 1080p German x265", True),
    ("tt01", None, "Fatherland.2026.[Esp].1080p\n🇪🇸", False),
    ("tt01", None, "Ojczyzna 2026 MULTi 1080p\n🇩🇪 / 🇵🇱", False),
    ("tt01", None, "Отечество / Fatherland 1080p\n🇬🇧 / 🇷🇺 / 🇩🇪", True),
    ("tt01", None, "Fatherland 2026 1080p German Sub Ita Spa", True),
    ("tt02", None, "King.2026.Hindi.1080p.ESub", True),
    ("tt02", None, "King 2026 1080p\n🇮🇳", True),
    ("tt02", None, "Король / King 2026 1080p", False),
    ("tt02", None, "King.2026.RUS.1080p", False),
    ("tt02", None, "King 2026 1080p Hindi Tamil Telugu", False),
    ("tt02", None, "King 2026 1080p Hindi English Tamil", True),
    ("tt03", None, "The.Italian.Job.2003.1080p", True),
    ("tt03", None, "The.Italian.Job.2003.iTALiAN.1080p", False),
    ("tt03", None, "The.Italian.Job.2003.iTA.ENG.1080p", True),
    ("tt03", None, "The.Italian.Job.2003.VOSTFR.1080p", True),
    ("tt03", None, "The Italian Job 2003 Dual Audio", True),
    ("tt04", None, "Брат 1997 1080p", True),
    ("tt05", None, "Tokyo Story 1953 1080p FRENCH", False),
    ("tt11", 1, "Ghosts.S01E03.The.Spanish.Guest.1080p", True),
    ("tt11", 1, "Ghosts.S01E03.The.Spanish.Guest\nGhosts.S01E03.The.Spanish.Guest.mkv", True),
    ("tt11", 1, "Ghosts.S01E03.FRENCH.1080p", False),
    ("tt06", None, "French.Connection.1971.1080p", True),
    ("tt06", None, "The.French.Connection.1971.FRENCH.1080p", False),
    ("tt03", None, "The Italian Job 2003 1080p Napisy PL", True),
    ("tt11", 1, "Ghosts S01 1080p DL PL", False),
    ("tt99", None, "Unknown 1080p", True),
    ("tt99", None, "Unknown 1080p German", False),
):
    must(taken(imdb_id, title, season), wanted, f"{imdb_id} '{title}'")

register("o", "tt01", ["spa"], created_at="2000-01-01 00:00:00")
must(language_rule.sweep(), 0, "the first check")
register("a", "tt01", ["ger"])
register("b", "tt01", [None, "und"])
register("c", "tt02", ["rus"], torbox_id=5)
register("d", "tt02", ["hin", "rus"])
register("e", "tt02", ["hin", "eng", "rus"])
register("f", "tt02", ["rus"], last_played="2099-01-01 00:00:00")
register("g", "tt11", ["fre"], season=1, episode=3, torbox_id=6)
register("h", "tt11", ["eng"], season=1, episode=4, torbox_id=6, info_hash="g" * 40)
register("i", "tt99", ["ger"])
must(language_rule.sweep(), 3, "the files removed")
must(registered(), "abefhio", "the files kept")
must(released, [5], "the torrents released at TorBox")
must([blacklist.is_blacklisted(t * 40) for t in "acdg"], [False, True, True, True], "blocked releases")
must([m["imdb_id"] for m in db.get_wanted_movies()], ["tt02"], "the films searched again")
must(
    [(e["season"], e["episode"]) for e in db.get_wanted_episodes()],
    [(1, 3)],
    "the episodes searched again",
)
must(language_rule.sweep(), 0, "the next check")

# a film is only forgotten once its file is really gone, and an episode needs its number
remove = os.remove


def refuse(path: str) -> None:
    """Stand in for a disk that refuses."""
    raise PermissionError(path)


register("s", "tt02", ["rus"])
path = pathlib.Path(db.get_virtual_item("s")["strm_path"])
path.write_text("x")
os.remove = refuse
must((language_rule.sweep(), "s" in registered()), (0, True), "the check while the disk refuses")
os.remove = remove
must((language_rule.sweep(), path.exists()), (1, False), "the check after that")
register("t", "tt11", ["fre"])
register("u", "tt12", ["fre"], title="Sweet Home S02E05", season=2, episode=5)
must((language_rule.sweep(), "t" in registered()), (1, True), "the check of episodes")
must([w["title"] for w in db.get_wanted_episodes() if w["imdb_id"] == "tt12"], ["Sweet Home"], "the series searched again")

# one track that doesn't tell its language may be the right one
register("v", "tt03", [None, "rus"])
register("w", "tt03", ["rus", "und"])
must(language_rule.sweep(), 0, "the check of files with one unknown track")

# labels that name no known language, and films without one, are left alone
for token, imdb_id, label in (
    ("j", "tt07", "mon"),
    ("k", "tt01", "German"),
    ("l", "tt01", "gsw"),
    ("m", "tt01", "unk"),
    ("n", "tt08", "fre"),
):
    register(token, imdb_id, [label])
must(language_rule.sweep(), 0, "the check of unusual labels")

# another release is judged by its own file
register("p", "tt01", ["spa"])
db.update_virtual_item_upgrade("p", "1" * 40, "magnet:", "1080p", "x")
must((language_rule.sweep(), db.load_spore_tracks("p")), (0, None), "the check after a swap")
db.save_spore_tracks("p", {"audio": [{"tags": {"language": "ger"}}], "subs": []})
db.update_virtual_item_upgrade("p", "1" * 40, "magnet:", "1080p", "x")
db.save_spore_tracks("p", {"audio": [], "subs": []}, "2" * 40)
must(len(db.load_spore_tracks("p")["audio"]), 1, "the tracks of the release it has")

# two files wait to be read, and both get another release while the first is being read
settings.set("SPORE_ENABLED", True)
for token in "xy":
    register(token, "tt01", ["spa"], info_hash="4" * 40)
    db.update_virtual_item_upgrade(token, token * 40, "magnet:", "1080p", "x")
links: list[str] = []
read: list[str] = []


def swap_and_answer(command: list[str], **more: object) -> types.SimpleNamespace:
    """Stand in for ffprobe, while the upgrades run."""
    read.append(command[-1])
    for other in "xy":
        db.update_virtual_item_upgrade(other, "3" * 40, "magnet:", "1080p", "x")
    return types.SimpleNamespace(returncode=0, stdout='{"streams": [{"codec_type": "audio"}]}')


torbox.find_by_hash = lambda info_hash, **more: {"id": info_hash, "files": [{"id": 1, "name": "x.mkv", "size": 1}]}
torbox._is_ready = lambda item: True
strm_generator._get_stream_url = lambda torrent, file: torrent
catbox.cache_url = lambda token, link: links.append(link)
strm_generator.time = types.SimpleNamespace(sleep=lambda seconds: None)
run, subprocess.run = subprocess.run, swap_and_answer
strm_generator.probe_pending_stubs()
subprocess.run = run
must((len(read), len(links)), (1, 1), "the files read after a swap")
must([db.load_spore_tracks(token) for token in "xy"], [None, None], "the tracks of a release nobody read")

# what was added while it was off is left alone
settings.set(ON, False)
register("q", "tt01", ["spa"], created_at="2001-01-01 00:00:00")
must(db.get_setting("LANGUAGE_RULE_SINCE"), None, "the start time while it is off")
settings.set(ON, True)
must((language_rule.sweep(), "q" in registered()), (0, True), "the check after off and on")

# TMDB without an answer removes nothing
tmdb._get = lambda *args, **more: None
language_rule._titles.clear()
register("r", "tt01", ["spa"])
must(language_rule.sweep(), 0, "the check without TMDB")
tmdb._get = tmdb_answers

# a blocked release is not taken as an upgrade
blocked, good = (
    TorrentioStream("Torrentio", "Fatherland 1080p", letter * 40, "1080p", 1, 1.0, False)
    for letter in "ce"
)
torrentio.rank_streams = lambda streams, **more: [blocked, good]
torrentio.fetch_streams = lambda *args, **more: [blocked, good]
must(upgrader._fetch_movie_candidates("tt01"), [good], "the upgrades offered")

cam = [
    bool(torrentio._CAM_RE.search(name))
    for name in ("TC.2000.1993.1080p", "Film.2026.TC.1080p", "Film.2026.HDTC", "Film.2026.1080p")
]
must(cam, [False, True, True, False], "the recordings from a cinema")
print("ok")
