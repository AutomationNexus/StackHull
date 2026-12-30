"""Run in the image: every episode gets its own file of a release or none, and wrong picks of earlier versions are undone."""

import os
import tempfile
import threading
from pathlib import Path

data = tempfile.mkdtemp()
os.environ["DB_PATH"] = f"{data}/requests.db"
import catbox  # noqa: E402
import db  # noqa: E402
import mp4_faststart  # noqa: E402
import strm_generator  # noqa: E402


def must(got: object, wanted: object, what: str) -> None:
    """End with an error unless both are the same."""
    if got != wanted:
        raise SystemExit(f"{what}: {got}, not {wanted}")


def pick(names: list[str], season: int, episode: int) -> str | None:
    """Pick an episode from a release whose last file is the largest."""
    files = [{"id": n, "name": name, "size": n + 1} for n, name in enumerate(names)]
    found = strm_generator._pick_episode_file(files, season, episode)
    return found and found["name"]


LAST = "Pack/Show_S06E09_The_Largest.mkv"  # what every episode without a match used to get
for names, season, episode, wanted in (
    (["Pack/Show_S03E01_Red.mkv", "Pack/Show_S03E02_Blue.mkv", LAST], 3, 1, 0),
    (["Pack/Show_S03E01_Red.mkv", "Pack/Show_S03E10_Blue.mkv", LAST], 3, 10, 1),
    (["Show.S03E10.mkv", "Show.S03E100.mkv", "Show.S13E01.mkv"], 3, 1, None),
    (["Show 22x04.mkv", "Show 22x05.mkv"], 22, 4, 0),
    (["Show.S01E01E02.mkv", "Show.S01E03.mkv"], 1, 2, 0),
    (["Show.S01E01-E02.mkv", "Show.S01E03.mkv"], 1, 2, 0),
    (["Show [Cap.102].mkv", "Show [Cap.103].mkv"], 1, 3, 1),
    (["Show.S03E05.mkv", "Show.S03E05.Sample.mkv"], 3, 5, 0),
    (["Show.S01E01-02.mkv", "Show.S01E03.mkv"], 1, 2, 0),
    (["Show.S01E01-E03.mkv", "Show.S01E04.mkv"], 1, 2, 0),
    (["Show.S01E01-S01E03.mkv", "Show.S01E04.mkv"], 1, 2, 0),
    (["Show 1x01-02.mkv", "Show 1x03.mkv"], 1, 2, 0),
    (["Show.S01E05-24.Hours.mkv", "Show.S01E07.mkv"], 1, 6, None),
    (["Show.S01E02.mkv", "Show.S01E01E02.mkv"], 1, 2, 0),
    (["Show.S03EP01.mkv", "Show.S03EP02.mkv"], 3, 1, 0),
    (["Show.S00E01.mkv", "Show.S01E01.mkv"], 0, 1, 0),
    (["Show.S01E05.The.Promo.mkv", LAST], 1, 5, 0),
    (["Show S01 + Extras/Show.S01E01.mkv", "Show S01 + Extras/Show.S01E02.mkv"], 1, 1, 0),
    (["Show.S03E05/abc.mkv", "Show.S03E06/def.mkv"], 3, 5, 0),
    (["Show.S01E04/abc.mkv"], 1, 5, None),
    (["Show S03E01-E24/Show.S03E05.mkv"], 3, 7, None),
    (["Show S03E01-E24/first.mkv", "Show S03E01-E24/second.mkv"], 3, 24, None),
    (["Show - 01 [1080p].mkv", "Show - 02 [1080p].mkv"], 1, 1, 0),
    (["Show 001 (x265 1080p).mkv", "Show 002 (x265 1080p).mkv"], 1, 2, 1),
    (["Show - Ep124.mkv", "Show - Ep125.mkv"], 1, 125, 1),
    (["Show 3 - 01.mkv", "Show 3 - 02.mkv"], 3, 2, 1),
    (["Show - 01.mkv", "Show - 02.mkv"], 2, 1, None),
    (["Show - 01.mkv", "Show - 02.mkv"], 0, 1, None),  # plain numbers are no specials
    (["Show/Specials/Show.S00E01.mkv", "Show/Show.S01E01.mkv"], 0, 1, 0),  # but a specials folder is
    (["Show/OVA/Show - 02.mkv", "Show/Show - 05.mkv"], 1, 2, None),
    (["Show/Specials/Show - 02.mkv", "Show/Show - 05.mkv"], 1, 2, None),
    (["Show/OVA/Show.S01E02.mkv", "Show/Show.S01E05.mkv"], 1, 2, None),
    (["Show/OVA/Show - 02.mkv", "Show/Show - 05.mkv"], 1, 5, 1),
    (["Show US S06E03 A Christmas Special/Show US S06E03.mkv"], 6, 3, 0),  # the title says Special, not the folder
    (["Show S2 - 05.mkv", "Show S2 - 06.mkv"], 1, 5, None),
    (["Show 2 - 05.mkv", "Show 2 - 06.mkv"], 1, 5, None),
    (["Show S2 - 05.mkv", "Show S2 - 06.mkv"], 2, 5, 0),
    (["Season 2/Show - 05.mkv", "Season 2/Show - 06.mkv"], 2, 6, 1),
    (["Show S1+S2/Show S1/Show - 01.mkv", "Show S1+S2/Show S2/Show - 01.mkv"], 2, 1, 1),
    (["Show - 2 - Two.mkv", "Show - 3 - Three.mkv"], 1, 2, 0),
    (["Show - x265.mkv", "Show 2 - x265.mkv"], 1, 265, None),
    (["Season 3/01 - Pilot.mkv", "Season 3/02 - 5 Ways.mkv", "Season 3/05 - Finale.mkv"], 3, 5, None),
    (["Show - 02 - 5 Ways.mkv", "Show - 06 - Finale.mkv"], 1, 5, None),
    (["Show.S03E05.1080p/abc.mkv", "Show.S03E05.1080p/site.mkv"], 3, 5, 1),
    (["Show.S01E01+E02.mkv", "Show.S01E03.mkv"], 1, 2, 0),
    (["Show.S01E01 & E02.mkv", "Show.S01E03.mkv"], 1, 2, 0),
    (["Show.S01E01~E03.mkv", "Show.S01E04.mkv"], 1, 2, 0),
    (["Show.S01E01_02.mkv", "Show.S01E03.mkv"], 1, 2, 0),
    (["Show.S01E01-02v2.mkv", "Show.S01E03.mkv"], 1, 2, 0),
    (["Show.S01E04.E3.Conference.mkv", "Show.S01E05.mkv"], 1, 3, None),
    (["Show/OVA/Show OVA - 01.mkv", "Show/Show - 02.mkv"], 1, 1, None),
    (["Show - 01 DDP5.1x264.mkv", "Show - 02 DDP5.1x264.mkv"], 1, 1, 0),
    (["Show - 01.mkv", "Show - 01.5.mkv"], 1, 1, 0),
    (["Episode 1.mkv", "Episode 2.mkv"], 1, 1, 0),
    (["Some Film.mkv"], 1, 5, 0),
    (["Show.S01E04.mkv"], 1, 5, None),
    (["Show/readme.txt"], 1, 5, None),
):
    must(pick(names, season, episode), None if wanted is None else names[wanted], f"S{season:02d}E{episode:02d} of {names}")

# Playing an episode picks its file; one that isn't in the release is refused, not replaced
db.init()
fsh = Path(data, "fsh")
mp4_faststart.init(fsh)
release = {
    "id": 7,
    "download_finished": True,
    "hash": "a" * 40,
    "files": [
        {"id": 0, "name": "S06E10E11_C.mkv", "size": 5},
        {"id": 1, "name": "S03E01_A.mkv", "size": 1},
        {"id": 2, "name": "S06E09_B.mkv", "size": 9},
    ],
}
catbox.torbox.list_torrents = lambda: [release]
catbox.torbox.find_by_id = lambda torbox_id: release
catbox.torbox.find_by_hash = lambda info_hash: release
strm_generator._get_stream_url = lambda torbox_id, file_id: f"http://example.com/{file_id}"
def insert(token: str, info_hash: str, season: int, episode: int, file_id: int) -> None:
    """Add an episode with the file an earlier version chose, and what was kept about it."""
    db.insert_virtual_item(token, info_hash, "magnet:?xt=x", token, "series", season=season, episode=episode)
    db.update_virtual_torbox_id(token, 7)
    db.update_virtual_file_id(token, file_id)
    db.save_spore_tracks(token, {"preferred_audio_idx": 0})
    for suffix in (".fsh", ".size"):
        fsh.joinpath(token + suffix).write_bytes(b"x")


insert("one", "a" * 40, 3, 1, 2)  # a wrong file that no other episode has
insert("gone", "a" * 40, 3, 2, 0)
insert("ten", "a" * 40, 6, 10, 0)  # two episodes in one file
insert("eleven", "a" * 40, 6, 11, 0)
insert("alone", "b" * 40, 1, 1, 2)  # TorBox no longer has these releases
insert("same1", "c" * 40, 1, 1, 2)
insert("same2", "c" * 40, 1, 2, 2)

for lock in (catbox._token_lock("one"), mp4_faststart._token_lock("one")):
    with lock:
        healing = threading.Thread(target=strm_generator.forget_wrong_episode_files)
        healing.start()
        healing.join(0.5)
        must(db.get_virtual_item("one")["file_id"], 2, "a file while its episode is being opened")
        lock_held = healing.is_alive()
    healing.join()
    must(lock_held, True, "waiting for the playback")
    db.update_virtual_file_id("one", 2)
    db.save_spore_tracks("one", {"preferred_audio_idx": 0})
    for token in ("one", "gone", "same1", "same2"):
        db.update_virtual_file_id(token, 0 if token == "gone" else 2)

must(strm_generator.forget_wrong_episode_files(), 4, "episodes with a wrong file")
right = ["alone", "eleven", "ten"]
must(sorted(f.name for f in fsh.iterdir()), [t + s for t in right for s in (".fsh", ".size")], "what is kept")
for token in ("one", "gone", "same1", "same2"):
    must(db.get_virtual_item(token)["file_id"], None, f"the file of {token}")
    must(db.load_spore_tracks(token), None, f"the tracks of {token}")
must(db.get_virtual_item("alone")["file_id"], 2, "an episode with a file of its own")
must(catbox.materialize("one"), "http://example.com/1", "playing S03E01")
must(catbox.materialize("eleven"), "http://example.com/0", "playing S06E11")
db.update_virtual_file_id("gone", 0)
must(catbox.materialize("gone"), None, "playing an episode that is not in the release")
db.update_virtual_file_id("gone", 1)
catbox.torbox.list_torrents = lambda: 1 / 0
must(strm_generator.forget_wrong_episode_files(), 4, "episodes that share a file while TorBox doesn't answer")

# a file from an OVA or specials folder is let go, one beside it stays
ova = {"id": 8, "download_finished": True, "hash": "d" * 40, "files": [
    {"id": 0, "name": "Show/OVA/Show - 02.mkv", "size": 2},
    {"id": 1, "name": "Show/Specials/Show - 03.mkv", "size": 3},
    {"id": 2, "name": "Show/Show - 05.mkv", "size": 5},
]}
catbox.torbox.list_torrents = lambda: [ova]
for token, episode, file_id in (("ovawrong", 2, 0), ("specwrong", 3, 1), ("ovagood", 5, 2)):
    insert(token, "d" * 40, 1, episode, file_id)
must(strm_generator.forget_wrong_episode_files(), 2, "picks from an OVA or specials folder")
must([db.get_virtual_item(t)["file_id"] for t in ("ovawrong", "specwrong", "ovagood")], [None, None, 2], "files beside OVA")

# The program itself starts the correction
started = threading.Event()
strm_generator.forget_wrong_episode_files = started.set
import app  # noqa: E402, F401

must(started.wait(10), True, "the correction after the start")
print("every episode has its own file")
