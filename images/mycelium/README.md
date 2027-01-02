# The Mycelium image of StackHull

The app `mycelium` uses `ghcr.io/automationnexus/stackhull-mycelium`. It is the image of
[Mycelium](https://github.com/corveck79/mycelium) 0.6.3 (MIT, by corveck79) with seventeen files replaced: `spore-smb`, the
server of its network share, and `app.py`, `catbox.py`, `cleanup.py`, `config.py`, `db.py`, `language_rule.py` (new), `mediafusion.py`,
`monitor.py`, `mp4_faststart.py`, `processor.py`, `prowlarr.py`, `settings.py`, `strm_generator.py`, `torrentio.py`, `upgrader.py`
and `zilean.py` of Mycelium itself.

**Why.** Nine faults are corrected.

1. The share gives every file the time 0, the year 1601. Plex then answers 404 when a player asks for the file
   itself (direct play). It is reported as [corveck79/mycelium#52](https://github.com/corveck79/mycelium/issues/52). Here every
   file is dated 2024-01-01, always the same, so Plex never takes a file for a changed one.
2. The share keeps up to 48 MB for every file it ever read, so about 30 files fill 1.5 GB and it ends while others may be watching.
   Here it keeps that for at most 16 files, and lets go of files nobody has read for a minute when a new one is opened.
   More than 16 files read at the same time still work, but parts of them are fetched more than once.
3. When TorBox refuses the question for a size, Mycelium took the length of the error page, 2,250 bytes, for the size of the
   film. The share kept that for 30 minutes, and Mycelium itself could keep it for good, in `.fsh` files. The film could not be read
   for as long. Here a refusal is an error, nothing is kept, the next try asks again (with a new link, unless TorBox was only busy), and a wrong size that was
   kept earlier is ignored. Mycelium's WebDAV server (`webdav.py`) has the same fault and is not corrected: StackHull doesn't use it.
4. The share answered a read with less than was asked for when its kept part of the file ended there. Linux takes that for the end
   of the file and keeps zeros in memory in place of the missing data, so a film could look damaged or without sound until that memory
   was needed for something else. The file at TorBox was fine. It also kept a short and a long part of the same place side by side,
   found only the short one, and fetched the same 16 MB again for every read behind it. Here an answer is always complete or an
   error, and the longer part replaces the shorter one.
5. Every time the share opens or looks at a file, Mycelium asked TorBox's file server for its size, again after 30 minutes and after
   every restart. A scan of a large library made thousands of these questions, and the file servers then refused all connections for
   hours. Here Mycelium keeps a size it was given in a `.size` file next to its `.fsh` files, and answers with it for 7 days, as long as
   the title has the same release. Reading a film, and a `HEAD` with a `Range`, still get a link and ask TorBox as before. When
   Mycelium takes another release for a title, the share asks for the size again within 30 minutes, but a file that is open keeps the
   old size until it is closed.
6. Mycelium looked for an episode in a season pack only by names such as `S03E01.`. It did not know `S03E01_Title` or `3x01`, and
   then took the largest file of the pack, so all episodes of such a season played the same wrong one. Here it knows these names,
   `Episode 1`, and plain numbers such as `Title - 01` (the first number of the name counts, so `01.5` is not 1), and an episode it
   can't find in the release is an error instead of another episode. Names that begin with another number, such as
   `Season 3/01 - Title`, and a separate OVA or specials folder beside the series are not used. After its start it asks TorBox once
   for the names of all files and lets go of wrong picks, except a file whose own name says another episode than the one it is
   picked for; the next playback picks again. It waits while the same episode is being opened. For a release that TorBox no longer
   has, it can only see a wrong pick when several episodes share one file. RealDebrid, which StackHull doesn't offer, still works as in Mycelium 0.6.3.
7. Mycelium put a requested series it found no release for on its list of wanted films. The next search took it for a film, so
   the series could end up in the film folder, often with its IMDb number as the name, and Plex showed it as a film called
   `tt1234567`. Here such a series is handed to Mycelium's series monitor, which looks for the episodes of the requested seasons
   and no others. A series that is monitored already keeps its mode and its seasons, also when Mycelium cleans its title
   or adds another season, and the requested seasons are added to its own. While TMDB does not answer or does not know the series,
   the request stays on the list and is handed over before a later search; it is not searched for as a film. A title
   that is known only by its IMDb number gets its name from TMDB first. If it has a folder with the number as its name already, the
   request keeps the number, because Mycelium's own "fix titles" finds the folder by it; episodes the monitor finds before you run
   that get a second folder with the real name. Films that were made of a series before stay until you remove them.
   The monitor also looked for episodes of the seasons 1 to 9 in `Season 1`, while Mycelium writes them to `Season 01`. It never
   found them there and searched for them again at every check. Here an episode that Mycelium has registered with the series'
   IMDb number counts as found; one taken over from the files at TorBox has no number and is still searched for.
8. Mycelium read two digits of an episode number at most, so it took the episodes 110 to 119 for episode 11. Its daily clean-up
   then removed all but one of them as duplicates, and Plex showed the others as unavailable. Here it reads up to four digits.
   Episodes that were removed before don't come back by themselves: request the season again.
9. Mycelium could only prefer a language, so a title could come in a language nobody chose: a German film in Spanish only. Here
   the setting `ONLY_ORIGINAL_OR_PREFERRED` ("Languages" in Mycelium's settings, off by default) makes it a rule. A release may hold
   the title's original language, which TMDB tells, a language of `AUDIO_LANGUAGE_PREFERENCE`, or both. Any other language is only
   accepted next to the original. A better quality goes first. Within the same quality the original alone is taken first, then a
   name without a language, then the original with a preferred language, then the original with others. A release without the
   original is taken only when no other can be had, in any quality: in CatBox mode when no other is cached at TorBox. It is not
   replaced by itself once one with the original turns up in the same quality. A good copy without the original still goes before
   a recording from a cinema while `EXCLUDE_CAM` is on, and before a file too small to be the film. When the cached packs of a
   season don't hold the original, its episodes are looked up one by one first, at most 50; one whose search fails is left for
   later. An upgrade is only taken when its name tells that the original language stays. What an earlier version blocked for its
   language stays blocked until it is taken off the blacklist page. The names of releases are looked at in every search. The names
   often say nothing, so every 15 minutes Mycelium also looks at the audio tracks of what it added since the rule was switched on:
   a file that breaks the rule is removed, its release is blocked for every later search, and the title is searched for again.
   Files from before, files added while the rule was off, files with a track whose language isn't known, files without an IMDb
   number, files Mycelium hasn't read the tracks of, files last opened less than four hours ago, and titles whose original
   language TMDB doesn't tell stay. Three smaller faults went with it, and these corrections work with the rule off too: a
   telecine copy (`TC`) now counts as a cinema recording, the series monitor and the upgrades no longer take a release that is
   blocked, and when another release takes the place of a file, its audio tracks are read again.

| File | What it is |
|---|---|
| `Dockerfile` | fetches Mycelium's source at the commit of v0.6.3, applies the patches, tests and builds `spore-smb` and puts the seventeen files on Mycelium's own image; everything is pinned by commit, digest or `Cargo.lock` |
| `fixed-date.patch` | correction 1 |
| `read-ahead.patch` | correction 2, with unit tests |
| `size-check.patch` | correction 3 |
| `full-read.patch` | correction 4, with unit tests; it applies after `read-ahead.patch` |
| `remember-size.patch` | correction 5; it applies after `size-check.patch` |
| `episode-file.patch` | correction 6; it applies after `remember-size.patch` |
| `wanted-series.patch` | correction 7; it applies after `episode-file.patch` |
| `long-series.patch` | correction 8; it applies after `wanted-series.patch` |
| `language.patch` | correction 9; it applies after `long-series.patch` |
| `cargo-lock.patch` | the seven crates that are missing in the `Cargo.lock` of v0.6.3, in the versions its published program was built with, so that `--locked` works |
| `fake_mycelium.py` | stands in for Mycelium when the share is tested |
| `check_size.py` | tests correction 3 in the image, with a file server that refuses |
| `check_remember.py` | tests correction 5 in the image, with a file server that refuses the second question |
| `check_episode.py` | tests correction 6 in the image, with names of real season packs |
| `check_wanted.py` | tests correction 7 in the image, with a search that finds nothing |
| `check_long_series.py` | tests correction 8 in the image, with a season of more than 1,000 episodes |
| `check_language.py` | tests correction 9 in the image, with names of real releases and made-up audio tracks |
| `check_read.py` | tests correction 4 on the share as Linux mounts it |

## Numbers

The tag is Mycelium's version plus a fourth number for the build of this directory: `0.6.3.9`. `IMAGE_VERSION` in the
`Dockerfile` and `tag` in `src/stackhull/apps/mycelium/app.yml` are the same, and a unit test compares them.

- A published number is never used again. Raise the fourth one for every change here, also in `docs/settings-catalog.yml` and in
  `ALLOW_V4` of `tests/unit/test_repo_hygiene.py`, which takes four numbers for an address.
- Never publish a plain `0.6.3`, and no suffix such as `0.6.3-1`. A redeploy looks for the running tag in the new repository
  first, so a plain `0.6.3` there would be taken instead of the corrected build. `series` in `app.yml` accepts no suffix, so
  StackHull would not know such a tag as a version.

## Publish

Do this before the release of StackHull that names the number, or Mycelium can't be installed or redeployed with it.

1. Merge the change into `dev`. The pull request has built both architectures and checked the corrections.
2. Run the workflow **Mycelium image** on `dev`. It builds and checks again, publishes the number and attests it.
3. The first time only: make the package public (its page, Package settings, Change visibility).
4. Check it without being signed in to ghcr.io, with the number in place of `NUMBER`:
   `docker buildx imagetools inspect ghcr.io/automationnexus/stackhull-mycelium:NUMBER` must list `linux/amd64` and `linux/arm64`,
   and `gh attestation verify oci://ghcr.io/automationnexus/stackhull-mycelium:NUMBER --repo AutomationNexus/StackHull
   --signer-workflow AutomationNexus/StackHull/.github/workflows/mycelium-image.yml --source-ref refs/heads/dev` must pass.

The tags that end in `-amd64`, `-arm64` and `-candidate` are steps of the workflow; StackHull ignores them.

## Back to Mycelium's own image

When a Mycelium release has all nine corrections, point `app.yml` at `ghcr.io/corveck79/mycelium` with that release (it must be
above 0.6.3) and delete this directory, its workflow and the entry in `.claude/hooks/upstream-waits.json`. Leave the published
packages: installs use them until they are redeployed.
