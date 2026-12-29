# Storage

## The two roots

| Setting | Default | Holds |
|---|---|---|
| `paths.config_root` | `/srv/stackhull/config` | One directory per app with its config (backed up) |
| `paths.data_root` | `/srv/stackhull/data` | Downloads and media (not backed up) |
| `paths.backup_target` | `backups/` in the state directory | Backup sets ([updates-and-backups.md](updates-and-backups.md)) |
| `paths.virtual_root` | not set | The parent folder of streaming mounts. See [Virtual media](#virtual-media) |
| `paths.virtual_library` | `false` | Plex sees a streamed title only while there is no local file of it. See [Local files first](#local-files-first) |
| `paths.virtual_ready_tag` | `false` | A tag in Radarr and Sonarr on titles that Mycelium has a good copy of. See [A tag for titles that can be streamed](#a-tag-for-titles-that-can-be-streamed) |
| `paths.virtual_ready_collection` | empty | The name of one Maintainerr collection whose titles StackHull prepares for that tag, or of one with films and one with series, separated by a line break. See [Prepare titles for the tag](#prepare-titles-for-the-tag) |
| `paths.virtual_ready_daily` | `5` | How many titles it prepares a day, 1 to 20, films and series together |

Choose them in the setup wizard (or `hull setup --config-root DIR --data-root DIR`), and see them in
Settings, Storage. StackHull's own state is separate, in `/var/lib/stackhull`.

An app's Settings tab lists the host folders it uses under **Folders**, and the install dialog lists
them before you install it.

## What can be changed, and when

| Folder | Can it be changed? |
|---|---|
| The folder inside a container (`/config`, `/homeserver/data`) | No. The app's setup and its links to other apps depend on it |
| `config_root` and `data_root` | Only while no app is installed. See [Move a root](#move-a-root) |
| One app's data folder | Only while that app is not installed. See [An app's own data source](#an-apps-own-data-source) and [Move one app's data](#move-one-apps-data) |
| One app's config folder | No. It is always under `<config_root>/<Name>`; only a v1 migration can keep an older path |
| `virtual_root` | At any time (with a recent login once an app is installed), unless the app that mounts into it is installed. An installed app follows with its next redeploy |
| `virtual_library` and `virtual_ready_tag` | At any time (with a recent login), while `virtual_root` is set |
| `virtual_ready_collection` and `virtual_ready_daily` | At any time (with a recent login) |
| A custom app's mounts | Yes, in the app's own definition ([apps.md](apps.md#custom-apps)) |

## The data layout and hardlinks

`data_root` is mounted as **one** bind mount, at `/homeserver/data`, in every app that handles media
(qbittorrent, sabnzbd, crossseed, sonarr, radarr, whisparr, lidarr, bazarr, jackett, plex, jellyfin,
audiobookshelf, immich, stash read-only, and sftpgo). "Create layout" (Settings, Storage) creates:

- `torrents/<category>/`, from `media.categories`;
- `media/<library>/`, from `media.libraries`;
- `usenet/complete/` and `usenet/incomplete/`, SABnzbd's finished and in-progress downloads;
- `cross-seeds/`.

Because downloads and the library are on one mount, the Arr apps can **hardlink** a finished download
into the library instead of copying it. That only works when `data_root` is on **one filesystem,
mounted once**: separate mounts for `torrents/` and `media/` break hardlinks even on the same disk.
The doctor checks this with a real hardlink test (`storage.same_device`, `storage.hardlink`).

## Ownership: the media user

Apps run as the media user, **`911:911`** by default (`media.puid`, `media.pgid`, with
`media.umask` `002`). LinuxServer images get it as `PUID`/`PGID`/`UMASK`; others run as
`<puid>:<pgid>`; a few keep their image's own user.

The **ownership fix** (Settings, Storage) makes the installed apps' config directories and
`data_root` owned by the media user. It shows a dry run first (counts and sample paths), never
follows a symlink, never leaves the roots and skips other mounts. `hull doctor` reports wrong
ownership (`storage.ownership`). A config subpath that a sidecar runs with its own image user (Immich's Postgres `postgres/`, owned by the image's `postgres` user) is left alone by the scan and the fix.

## NFS and other network mounts

A root may be on NFS or another network filesystem.

- **Root squash:** StackHull needs root to set ownership. The doctor tests it (`storage.root_squash`).
  Allow root for this host on the export (`no_root_squash`), or pre-own the directories as
  `911:911` on the server.
- **Declare the mount** (Settings, Storage) for a network-backed `config_root`, `data_root`,
  `backup_target` or an app's extra bind (for example the Plex transcode scratch). A declared
  root that is not mounted fails `storage.mountpoint`; the apps on it are not started, and StackHull never
  creates paths under an absent mount, so nothing is written to the local disk underneath. A
  sentinel directory inside the mount makes "mounted" provable. StackHull mounts nothing itself, except the
  [share of Mycelium](#the-share-of-mycelium).
- **Boot ordering:** if you bind a network path somewhere else, or guard it, do it with a oneshot
  systemd unit that has `After=` and `Requires=` on the network mount unit. **Never put a bind over
  an NFS path in `/etc/fstab`**: if the network mount fails at boot, the bind fails too and the host
  can come up with the root filesystem read-only.
- The empty directory under a mountpoint may be made immutable (`chattr +i <dir>` while the mount is
  absent), so nothing can write to the local disk there.
- Keep a console you can reach without the network (for a VM, a serial console such as
  `console=ttyS0,115200` next to `console=tty0`), so a host that fails to mount at boot can still be
  repaired.

## Virtual media

A streaming app can show remote files as a normal folder through a FUSE mount or a network share. Such mounts live below
`paths.virtual_root` (Settings, Storage, **Virtual media folder**), for example `/mnt/virtual`. It is not
set by default, and then no app gets anything from it.

- **Provider and consumers.** The app that streams mounts its filesystem in a subfolder and has
  the folder read-write. An app that only plays the files has the folder read-only. Only built-in apps can
  be either, never a pack or a custom app. The provider is
  [Clyde](apps.md#virtual-media-clyde), in the subfolder `clyde`. Plex reads the folder at `/mnt/virtual`.
  [Mycelium](apps.md#virtual-media-mycelium) does not get the folder: StackHull mounts its share in the subfolder `mycelium`.
- **The parent folder is shared, never the mount itself.** A mount that goes away and comes back then
  shows up again in the running player. No restart is needed, and a dead mount never stops an app from
  starting. For the same reason `virtual_root` cannot be declared as a mount.
- **It is a folder of its own**, below `/mnt`, `/media` or `/srv`, and neither inside nor around
  `config_root`, `data_root`, `backup_target`, an app's own data source or StackHull's own directories.
  When you set it, it must be absent or empty; StackHull creates it when it is missing. It and every
  folder above it must be a real folder (no link) that belongs to root and that only root may write to.
- **The host must share mounts.** The filesystem that holds `virtual_root` must be a shared mount, which is
  the default with systemd (`findmnt -no PROPAGATION -T /mnt` prints `shared`). Without it Docker refuses
  to start the provider and the players.
- **Read-only covers the folder.** A filesystem that is mounted below it later keeps its own rights, so
  the streaming app must refuse writes itself.
- **The doctor watches the mount.** While an app that streams is installed, `storage.virtual_mount` warns when its mount,
  in the subfolder named after the app, is missing or does not answer within 5 seconds. It lists the folder and
  opens no file, so it never counts as streaming. It is a warning only and holds no other app.
- **Plex protects its library.** While Plex has the folder, StackHull keeps its automatic trash emptying and its
  media deletion off. See [Plex and virtual media](apps.md#plex-and-virtual-media).
- Virtual files are not in `data_root`: the download apps and cross-seed never see them, and they are
  not backed up.

### The share of Mycelium

Mycelium offers its files as an SMB share, at its container's own address and on no port of the host. StackHull mounts it at
`<virtual_root>/mycelium` and keeps it right by itself: when StackHull starts, after each job of the app, and every minute.

- **It follows the app.** A new container has a new address, so after a redeploy the share is mounted again from there. A
  restart with the same address needs nothing. A mount that no longer answers is taken off and made again, at most
  every two minutes.
- **It is taken off** when you stop or remove Mycelium, and when you change or unset the virtual media folder.
- **It touches nothing else.** StackHull never mounts over a folder that holds something, and never takes off a mount it did
  not make. It then says so and waits.
- **It holds nothing up.** Every step has a time limit. A share that is away never stops Plex or another app.
- **It starts afresh now and then.** Mycelium's share server keeps the last parts of up to 16 titles in memory. Above 600 MB the
  container starts that server again once almost no data has moved for 90 seconds. The log then says
  `spore-smb ended (143), starting it again`. Any other number there means it ended by itself; a film that was
  playing can then stop for some minutes.
- **It needs** the `cifs` kernel module, which some small cloud kernels leave out, and systemd. It does not need `cifs-utils`.
- systemd makes the mount, so it stays when StackHull itself restarts or updates. It is read-only.

`hull doctor` says why it is away (`storage.virtual_mount`). Uninstalling only StackHull, while the apps stay, leaves the
mount until the next restart of the host.

#### Before you redeploy for the new file date

Since 2.12.0 every file on the share is dated 2024-01-01. Before that it had no valid date, and Plex answered 404 when a player
asked for the file itself (direct play). A Mycelium that was installed earlier shows as pending. `hull redeploy mycelium`,
or any other redeploy of it, applies this; its data and settings stay.

After that, Plex sees a new date on every file of the share, once, and may analyse them all again. That opens many files in a
short time, and TorBox then refuses connections for a while, also for what you want to watch. So with more than some tens of
titles:

1. In Plex, before the redeploy, turn off the automatic library scans and, for these libraries, intro and credits detection
   (also video preview thumbnails and loudness analysis, if they are on).
2. Redeploy Mycelium, then scan folder by folder: a few titles at a time, and wait until Plex is done with them.
3. When titles become unavailable in Plex, stop scanning and wait until they play again before you go on.
4. Turn the scans on again at the end. Leave the detection off for streamed titles: it reads whole files.

If you go back to StackHull 2.11.0, redeploy Mycelium there too. The files then lose their valid date again, so Plex sees a
change once more: follow the same steps.

### Local files first

Plex has no rule that a file on your disk comes before a streamed one: with both in a library it shows two versions.
The setting **Local files first** (Settings, Storage, under the virtual media folder; `paths.virtual_library`) adds that
rule. It is off by default, and it needs Plex and Clyde (linked) or Mycelium, running.

The view follows one streaming app. With Clyde and Mycelium both installed that is the one it followed first, and it stays
there until that app is removed. After that it moves to the other one; the old links go like any link whose file is
away, so a large view waits for `hull storage library --accept`. Below, "the app" is the one it follows.

StackHull then keeps the folder `<virtual_root>/library` with `Movies` and `TV Shows` in it. It holds one link per title
that the app has and Plex lists no existing local file of. When Plex has found a local file, the next run takes the
link away; when that file is gone later, a run brings the link back. Use the same Plex library for both, so that Plex can
join them by their id and keep your watch history.

**Set it up**

1. See what it would do: `hull storage library --preview`. This works before you turn it on, and changes nothing.
2. Turn on **Local files first**. With Clyde installed, Clyde restarts once, because it must stop looking for its titles in Plex: otherwise it
   would fetch each hidden title again.
3. In Plex, add `/mnt/virtual/library/Movies` to your film library and `/mnt/virtual/library/TV Shows` to your show
   library. Take folders below `/mnt/virtual/clyde` or `/mnt/virtual/mycelium` out of them, or Plex shows every title twice.

**How a run decides.** It runs every ten minutes, or at once with `hull storage library`.

- **What streams** comes from the app's own list: titles Clyde has collected, with a TMDB or IMDb id, or titles in Mycelium
  with an IMDb id, whose file is on the mount. StackHull reads only the folders of Mycelium's share, so a run adds nothing to
  TorBox.
- **What is local** comes from Plex: a film or episode with a file in the media folder whose first bytes can be
  read. Plex keeps listing a file after it is gone, so StackHull looks.
- They are compared by id, and by season and episode, never by title. A file counts for each episode its name gives:
  `S01E01-E03` and `S01E01-S01E03` are the episodes 1 to 3, `S01E01E02`, `S01E01-E02-E03` and `S01E01 - S01E02` the ones they
  list. A file without such a name counts for the episode Plex shows it as.
- Some names can be read in two ways. `S01E01-03` is a range, or the episodes 1 and 3; `S01E01-02-03` has numbers without an
  "E", which can belong to a title; `S01E01E03` may leave episode 2 out. Then Plex decides: the file counts for those of
  these episodes under which Plex lists it, and for no other. All six multi-episode styles of Sonarr work this way.
- A new title without a usable id, or with ids that contradict each other, gets no link. It is counted and listed in the
  job's log, for review. So is a local show that Plex knows only by a TVDB id: Clyde has none of those, so its episodes can't
  hide a stream. Mycelium has only IMDb ids, so there it is every local title without one.
- A title that somebody is watching stays as it is until a later run.
- Plex is asked to scan the changed folders, and the folder above one that was removed.

**When a link goes.** For two reasons only: a local file of exactly that film or episode is there, or the link's own file is
gone from the mount: a run misses it, and a run at least five minutes later still does, with none in between that found it or
held still. While its file is on the mount, a link stays, also when the app drops the title, looks for a better version or lists
contradicting ids. A title can also get another link in place of the old one: for a better version, a corrected name or id, or
when the app gives the same file another episode number.

**When something is unknown, nothing changes.** A run holds still, and says why:

- The app or Plex is stopped or does not answer completely, or Clyde still looks for its titles in Plex.
- The streaming mount is away, empty or silent, or the media folder is away or empty.
- The app's list is empty while there are links. Look in the app whether its collection is still there; the runs go on by
  themselves once it is back. `--accept` does not help for long here: the next run holds still again.
- Plex lists no local title and had more than 10 at the last run, or it lists fewer by more than 25 titles and more than a
  quarter.

**Large changes wait for your word**, while the rest of the run goes on:

- More than 25 titles, and more than a quarter of the view, would leave it at once.
- The files of more than two links, and of more than half of them, are not on the mount.
- More than 25 local titles, and more than a quarter of them, are gone at once. Their streams wait.

If such a change is right, let it pass once with `hull storage library --accept`. It also removes links whose file is away
without waiting for a later run. New links have no limit: a first fill or a long list in the app looks just like that, and
the next run takes a link away again when there is a local file.

**Titles that stay as they are.** StackHull can't always tell whether a local file is still there. Such a title keeps the link
it has and gets no new one:

- Its library folder is missing, or is empty and on another disk than the media folder: that disk may not be mounted. An empty
  folder on the disk of the media folder counts as emptied, and its streams come back. So a disk whose mount point lies
  on the media folder's own disk looks emptied while it is not mounted; its streams show up until it is back.
- Its file is in Plex's trash but still on the disk, can't be read, or its name gives another episode than Plex shows.
- Its file lies outside the media folder (`/homeserver/data` in Plex). StackHull does not look there, also when Plex can. The
  doctor counts these apart.

`hull doctor` shows the state as `storage.virtual_library`: the numbers, the last run, why it holds still or what it holds
back, and what to do about titles it can't tell.

**What it touches.** Only the links it made itself, and the folders for them, in `<virtual_root>/library`. It never deletes a
media file, and never changes a file, folder or link of somebody else there.

**Turn it off.** The switch in the panel asks for your password again when your login is not recent. The
links stay as they are, and Clyde, when installed, gets back the setting it had. Clyde then looks for its titles in Plex again, and may fetch
those again that Plex shows only as a local file or not at all. So first take the two folders out of your Plex libraries and
add the app's own ones, then turn it off. After that you can delete `<virtual_root>/library` when nothing of yours is in
it: `hull doctor` counts the links that are left, and the entries StackHull did not make. Do the same before you uninstall the app: the links stay then too, and point at nothing.

**Know this**

- **Open: what Plex shows after a link went.** StackHull keeps Plex's automatic trash emptying off while Plex has the virtual
  folder. Plex may then keep the streamed version of a title as "unavailable" beside your local file until you empty that
  library's trash. This has not been checked on a live server. Do not empty the trash while a disk or the streaming mount is
  away.
- TMDB and TVDB sometimes number the episodes of a show differently. If your show library uses another order than TMDB's, the
  wrong episode can be hidden. Keep the order "TMDB" for shows you stream.
- Clyde still needs Plex to answer. If Plex is away for the whole time Clyde checks a new title, Clyde may give that title up.

### A tag for titles that can be streamed

Maintainerr can delete local files by rules you write. The setting **Tag titles that can be streamed** (Settings, Storage;
`paths.virtual_ready_tag`) gives those rules something to ask for: the tag `virtual-ready`, on a film in Radarr and on a series in
Sonarr, while Mycelium has a good copy of it. It is off by default, needs `virtual_root` and works with Mycelium only, not with
Clyde. **StackHull deletes nothing.** What is deleted, and when, is up to your own rules.

It runs every hour, or at once with `hull schedule run storage.copy_tag`. A title gets the tag when all of this was true in two runs
in a row, at least half an hour apart, and loses it in the first run in which something is not true or not known:

- **The same title.** Mycelium lists it with the same IMDb id, for an episode with the same season and number too, and its folder
  is on the share. StackHull reads only names of folders there, so a run adds nothing to TorBox.
- **The same length.** Radarr or Sonarr knows the length of the local file, and Mycelium has measured that of the stream. A film may
  differ by 2 %, at most 3 minutes; an episode by 3 % or 60 seconds, whichever is more.
- **The same release.** Mycelium measures a title once and keeps that length when it swaps the release later. After a swap the length
  proves nothing, so the title has no tag until Mycelium measures it again. Mycelium normally does not do that for a title that
  already has a length, so a film it upgraded usually stays without the tag, and its local file stays.
- **A picture of at least 1080p.** Mycelium takes the quality from the name of the release. Below 1080p, or when it is not known, there
  is no tag. StackHull does not compare it with your local file, so a 4K file can get the tag for a 1080p copy.
  The name can mislead: `4K.Remastered.720p` counts as 2160p for Mycelium.
- **The right language.** One soundtrack must be marked with the language of Mycelium's setting **Audio language**; with `Dutch, then
  English` either will do, and with `No preference` any soundtrack. The title's original language will do as well, but only when
  every soundtrack of your local file is in the original language. So with `English`, a Bengali film that you have in Bengali only can
  get the tag for a Bengali copy, while a Japanese film that you have with an English or a French dub needs a copy with English. For a series that is
  decided for each episode by its own file. Radarr and Sonarr tell the original language and the soundtracks of the local file; when
  one of these is missing, or one local soundtrack has no language, only the chosen language will do. In the copy, a soundtrack without a
  mark does not count, nor does one marked or named as a commentary. The mark comes from whoever made the release, so it can be wrong.
  A copy in the chosen language is enough, so a dub or the original soundtrack in another language that only your local file has can be
  lost when that file is cleaned up.
- **Mycelium noted that it found a stream.** When somebody opens a title, Mycelium looks for a stream and notes `playable` or that it
  found none. StackHull asks for the note `playable`, for this release and not older than 45 days; with any other the title has no
  tag. After a failure only a later success counts. Mycelium deletes a note 14 days after its last change, so StackHull remembers
  it for the rest of the 45 days, as long as it could read Mycelium's list at least once every 7 days. A title that Mycelium lists
  twice has no tag, because the note does not say which of the two played. When it was opened while it was there twice, or while
  it was missing from the list, it gets the tag only after somebody opens it once more.
- **For a series, every local episode file in every season.** One episode without a good copy, a local special (season 0) or
  a file with several episodes, and the series has no tag. The same goes when two episodes have the same release and exactly the
  same length, because Mycelium plays the largest file of a pack when it does not find the episode in it. Some shows really have
  episodes of exactly the same length; those get no tag.

So all tags go when Mycelium is stopped, its share is away or its list can't be read. They come back after two good runs. When
Radarr or Sonarr is stopped or does not give its complete list of titles, StackHull changes nothing there, tries again an hour later,
and `hull doctor` warns: until then the tags in that app may be wrong. When Sonarr gives the list but no answer about a single series,
or the time for a run is over before its turn, only that series loses the tag, and `hull doctor` warns too.

**Know this before you let a rule delete by it**

- **The tag is only as fresh as the last run.** While StackHull is stopped, nobody takes a tag away. Before you stop StackHull for
  longer, or uninstall it, stop those rules in Maintainerr and then turn this setting off. The same goes before you return to a version of
  StackHull without this setting: that version never takes the tags off. First stop the rules, then turn the setting off and run
  `hull schedule run storage.copy_tag`. The rollback warns while tags may be left.
- **A title must have been opened once in Mycelium,** by playing it, by Plex's scan or by StackHull when you let it
  [prepare titles](#prepare-titles-for-the-tag). Before that its length is not known, and it
  gets no tag. Mycelium sometimes prepares a title by itself. An opening within 23 hours after that leaves no note, and the tag
  comes only after a later one.
- **A copy that has gone can go unnoticed.** Mycelium can find out only when somebody opens the title, and StackHull never opens
  one again to check it. Even then it does not always write it down: it uses a link it already has for up to 23 hours without checking it, and when
  TorBox still has the title but gives no link, Mycelium notes nothing and the old `playable` stays. So the tag can be up to 45 days behind. Look at an important title yourself before you let its local file go.
- **A title that nobody opens loses the tag after 45 days,** until somebody opens it in Mycelium again. So a rule for titles that nobody
  watched for 30 days works, but one for 60 days finds a tag only on titles that were opened there in the meantime. It goes sooner
  when StackHull could not read Mycelium's list for more than 7 days, or when its record was damaged, and Mycelium's own note is
  gone already. When Mycelium could not get a stream only for a moment, for example because TorBox had too many
  requests, the tag is away until the next time it is opened too.
- **Language and quality are only as true as their labels.** A release can be named or marked wrongly. A commentary that is not marked or
  named as one can pass for the main soundtrack. The copy can also lack subtitles, or have a lower resolution than a local 4K
  file. Look at a title yourself when that matters.
- **A swap from before StackHull first saw the length of a title can't be noticed,** when Mycelium had filled in the new release
  completely, as its automatic upgrade does. The length and the languages are then those of the old release, and the note `playable` can be from it too. This also holds after the record of
  StackHull (`copy-tag.json`) was damaged or deleted, because every title is then seen for the first time again, and
  for a title that was missing from Mycelium's list for more than 60 days.
- **An episode can still play the wrong file** when Mycelium did not find it in a pack and has not measured the episode whose file it
  took. When the two are about equally long, nothing shows it.
- **A streamed copy is not a backup.** It can go at the provider at any time, also right after the local file was deleted.
- **The label belongs to StackHull.** It also takes `virtual-ready` off a title on which you set it by hand. Your other tags are not
  touched. Use a label of your own for your own purposes.

**In Maintainerr**

1. Make the tag `virtual-ready` a condition that every deleting rule must meet, for films with Radarr's tags and for shows with
   Sonarr's.
2. Let a title wait **several days** in the collection before it is deleted, so that a tag that goes in the meantime still saves it.
3. Let the rules run **more often than the deletions**. Maintainerr takes a title out of a collection only when it runs the rules
   again.
4. **A second Radarr or Sonarr** that you entered in Maintainerr yourself is not covered: StackHull sets the tag only in the
   ones it installed, and Maintainerr deletes from the other one without this check. Leave it out of these rules.
5. Look at the collection yourself for the first weeks before you turn deleting on.

**Turn it off.** First stop the Maintainerr rules that use the tag, above all a rule that deletes titles *without* it. Then turn the
setting off; the panel asks for your password again when your login is not recent. The next run, within the hour, takes the tag off every title.
If Radarr or Sonarr does not answer, it is tried every hour until it worked, and the doctor (`storage.copy_tag`) says so.
After that it is silent. The empty label stays in the list of tags. Turn it off before you uninstall Radarr or Sonarr too, if you
want to install it again later with its old config.

### Prepare titles for the tag

With [Local files first](#local-files-first) Plex plays your local file, so nobody opens the streamed copy, and an old title may have no
copy at all. Such a title never gets the tag by itself. StackHull can prepare a few titles a day: it lets Mycelium add a streamed copy
and opens that copy once, so that Mycelium measures it. The tag job then judges the copy by the rules above, and by nothing else.
**It deletes nothing** and changes nothing in Radarr, Sonarr or Maintainerr.

It is off by default. To use it:

1. Turn on **Tag titles that can be streamed** and **Local files first**. Without the second one Plex would open every new copy itself.
   For the same reason it waits while a Plex library still has a folder of the streaming mount itself.
2. Make a rule in Maintainerr that collects the titles you would like to clean up, for example films added more than 30 days ago that
   nobody watched for 30 days. Leave out what you want to keep for ever. Let the collection hold films or whole series, not seasons or
   episodes, and choose the action **Do nothing**: this collection only chooses. Do not ask for the tag `virtual-ready` in this rule.
3. Enter the name of that collection in **Prepare titles from a collection** (`paths.virtual_ready_collection`). For films and series
   enter two names, each on its own line: one collection has to hold films and the other one series. A name can contain any other
   character, such as a comma. Two collections of the same kind are refused, and so is a name that more than one collection has.
4. Your deleting rule stays a separate one, and asks for the tag.

It is a part of the hourly job `storage.copy_tag`, and slow on purpose, because TorBox can block an account that adds many titles or keeps
them ready without a viewer:

- **The largest titles first, 5 a day** (`paths.virtual_ready_daily`). With two collections, films and series take turns, the largest of
  each kind first, and the kind that did not start the last title goes first. All limits here count for both together. It starts nothing while 30 titles went into TorBox in the last hour.
  That counts all that Mycelium added and what StackHull started. A long series takes many hours, as every episode is opened, and new titles
  can wait for that. Films that were started go before it.
- **Each copy is opened once** and never again to keep it alive. A title that did not work out waits 90 days. One that did not qualify
  is looked at again after a week.
- **It stops for a day** after a rate limit, a refused sign-in or an answer it does not know, or longer when Mycelium asks for more. When
  Mycelium, Maintainerr, Radarr or Sonarr does not answer, nothing is started, and it tries again an hour later.
  With two collections this holds for both: when one can't be read, nothing is started from the other one either.
- **Opening reads nothing of the film.** StackHull asks Mycelium for the headers of that one stream and looks at no file on the share.

A title is left out when it already has the tag, has no IMDb id, the length of a local file is not known, or Mycelium knows it but has no
copy of all of it. A series is also left out when an episode that was broadcast has no local file, or when it has a local special or a file
with several episodes. `hull doctor` (`storage.copy_prepare`) shows how many are ready and why others were left out, and the activity
page has a row when something changed.

**Know this before you turn it on**

- **"Only cached" has a small gap.** Mycelium adds only releases that TorBox has ready. When a copy is opened later, it does not check that
  again, so TorBox could then download a release that has gone from its cache. StackHull asks for the size right before it opens a copy,
  and leaves it when TorBox does not have it. What goes in the moment between the two is not noticed.
- **Mycelium watches a series it gets this way** and adds new episodes of it. Remove the series there if you do not want that.
- **The tag lasts 45 days after that one opening.** The deleting rule and its delay have to fit in that time. StackHull does not
  prepare the title again after that.
- **Three of Mycelium's settings must stay as StackHull set them:** those that decide whether Mycelium adds titles to TorBox before
  somebody opens them. When one was changed inside Mycelium, nothing is prepared.
- **A title whose original language is one Mycelium avoids** may get a copy in another language, and then no tag.
- The record is `copy-prepare.json` in StackHull's own state directory. When it is deleted, titles can be opened a second time.
- **StackHull 2.11.0 and older know one name only.** Before you go back to such a version, take one of two names out, or it cannot read
  its settings and does not start.

**Turn it off** by emptying the field. When you take out one of two names, its titles that were started and not finished wait 90 days. The copies stay in Mycelium.

### Library report

**Health → Library report** shows where your local files in Radarr and Sonarr and the streamed copies in Mycelium differ. It only
looks: it adds, searches, tags and deletes nothing, sends Radarr and Sonarr reading requests only, and never opens a file on
Mycelium's share. Press **Make a new report**, or run `hull storage report`. There is no schedule. The page says how old the last
report is; what changed since is not in it. Sonarr is asked about each series one by one, so a large library takes longer.

Films are listed one by one and series per season, with how many episodes of the season are meant:

| Group | What is in it |
|---|---|
| Local file, no streamed copy | Radarr or Sonarr has a file, and Mycelium does not list the title |
| Streamed copy, not found in Radarr or Sonarr | Mycelium has it on its share, and no film or episode in Radarr or Sonarr has the same IMDb id and number. A title that is there without an IMDb id is not found either |
| In Radarr or Sonarr, no file and no streamed copy | It is out, but neither side has it. Titles you do not monitor count too |
| Streamed copy that did not play the last time | The last note Mycelium has about the title says so. It may play again by now |
| Streamed copy, never opened as far as Mycelium knows | This is no fault. Mycelium deletes its notes after 14 days, so a title that was opened long ago can be here too when its length was never measured |

**What is not known is never shown as a difference.**

- When Radarr or Sonarr is stopped, not installed or gives no complete answer, the report says so for that app, and every count that
  needs it reads *Not known*.
- Without Mycelium's list nothing can be compared. The job then fails and says why, Radarr and Sonarr are not asked, and the last
  report stays.
- When Sonarr says nothing about single series, only those are left out, and its side reads *Incomplete*.
- Titles are matched by IMDb id, and episodes by season and number too, never by name. A title without a usable id, or
  with an episode whose number is missing or whose file names another episode, counts as *could not be matched*; a series counts once.
  What could not be matched is in no group. The same title on the other side can then look like a difference, so check these first.
- Counted apart, and in no group: titles that Mycelium lists but does not have on its share, and films and episodes that are not out
  yet or have no date.
- Mycelium and Sonarr can number the episodes of a series differently, for example with anime. Such episodes show up as
  differences on both sides.

The report is the file `library-report.json` in StackHull's state folder, readable by StackHull only. It holds names, years and
numbers, but no ids, paths, hashes or keys. It keeps at most 10,000 rows for each group; the counts are always complete.

## An app's own data source

By default every app's data mount is the whole `data_root`. One app can instead keep its data on
a volume or share of its own (a dedicated disk, a second NAS share) without leaving StackHull:

- Declare an app bind under Settings, Storage: the key is
  `app:<app>:<container>:<target>` (for example `app:immich:main:/homeserver/data`), the policy
  `required_external` or `optional_external`, and `path` the directory to bind from. Name the
  mount's identity (`fstype`, `source`, `root`) or a `sentinel` directory the same way a root's
  declaration does.
- Rendering binds that path into that container instead of `data_root`; every other app keeps
  `data_root`. A declared key without a `path` is refused, and so is a key that names no data
  mount of that app, so a typo can never fall back silently.
- A `required_external` app data source is gated like a root: the doctor's
  `storage.app_mountpoint` check fails while it is absent, the app's own deploy and start refuse,
  the app's containers are held (`restart: "no"`, startup owned by the manager), and nothing is
  created beneath the absent path. The check runs in the doctor phase only: one app's absent
  volume never blocks installing another app. An `optional_external` app bind never blocks or
  holds anything — the operator declared the path may be absent.
- Use the real path, not a link to it: what StackHull checks and what Docker mounts is then the same folder.
- `path` is for data mounts only. A config mount's source is fixed to `<config_root>/<Name>`;
  a path on a config bind is refused at render time.
- An app bind may be added or edited in the API while the roots stay locked, but once that app is
  installed its bind is read-only, like every other root field, so a live container's bind cannot
  be re-pointed behind its back.

### Move one app's data

Back up first: `data_root` is not part of StackHull's backups. For the app's config, run
`hull backup run --app <app> --pin`. Note the version the app runs, and check it after the install:
StackHull installs the version that ran last when it is newer than its own default,
[with a few exceptions](#the-version-a-removed-app-comes-back-with).

1. Remove the app. Its config, data and secrets are kept. An app that another app requires cannot be
   removed before that one.
2. Copy its files to the new folder, keep their owner and mode, and check the copy.
3. Add the app's data source under Settings, Storage, with the new folder as `path`.
4. Install the app again. The install dialog shows the new folder under Storage before you confirm.
5. Delete the old files once the app works.

The app sees the new folder as its whole `/homeserver/data`, so keep the same layout inside it
(`media/movies` stays `media/movies`).

- **Hardlinks do not work across two folders.** An app with its own data source cannot hardlink to
  files in `data_root`. Do not split a download client and its Arr apps this way.
- **Keep SABnzbd and cross-seed with the apps they work with.** StackHull creates their folders
  (`usenet/complete` and `usenet/incomplete`, `cross-seeds`) in their own data source when they have
  one. But the Arr apps look for SABnzbd's finished downloads in their own folder, and cross-seed can
  only hardlink to torrents in its own, so a split stops imports and hardlinks.
- **On an NFS share that squashes root**, StackHull cannot give those folders to the media user, so the
  SABnzbd install stops. Allow root for this host on the export (`no_root_squash`), or create `usenet`,
  `usenet/complete` and `usenet/incomplete` first, owned by `911:911` on the server. For cross-seed the
  folder is `cross-seeds`. StackHull never changes a folder that is already there, so correct the owner of
  one that a stopped install left behind.
- **A SABnzbd that already has its own data source** does not get its folders from a redeploy, only from an
  install. Remove it and install it again (its config is kept), or create the three folders yourself with
  that owner.

### Move a root

The simplest way keeps the path: stop the apps, copy the files to the new disk, mount that disk at the
old path, and start the apps. No setting changes. If the root has a mount declaration, update its
identity to match the new disk; the declaration is locked while apps are installed, so in that case use
the steps below.

To use a new path, back up first: run `hull backup run --app <app> --pin` for each app, note the version
it runs, and check it after the install. StackHull installs the version that ran last when it is newer than
its own default, [with a few exceptions](#the-version-a-removed-app-comes-back-with). Then:

1. Remove every app. Config, data and secrets are kept.
2. Copy the root to its new place, with owners and modes.
3. Change the root under Settings, Storage.
4. Install the apps again. Each one finds its config under the new root.

### The version a removed app comes back with

An app that kept its config comes back with the version that ran last when that one is newer than StackHull's
own default: an older version could damage the config. The install dialog and the job log name it.

When that image cannot be downloaded, nothing is installed. Try again later, unless the message says that the
registry no longer has the image. Then you can start again on StackHull's default version with an empty config:
move the app's config folder (the message names it) to another place and install the app again. The moved folder
still holds your old config.

StackHull cannot compare every version. In these cases it installs its own default, which can be older than what
ran before:

- the app was taken over from v1 and has not been updated since;
- the app ran under a tag without a version, such as `latest`;
- the container has no update rules in its app definition, so StackHull never offers an update for it.

Before you remove such an app, look at `hull updates ls <app>`. If it offers an update, apply it first: from then
on StackHull knows the version.

## What StackHull keeps and for how long

StackHull's own state is one SQLite database (`hull.db`) plus the files under the state directory. Every table
is classified in `core/retention.py`; a unit test fails for a table nobody classified. The `activity`
table is **append-only**: the database itself refuses `UPDATE` and `DELETE` on it, and no retention
rule may name it.

The nightly `jobs.prune` (04:15, jittered) also prunes the expired rows below, sweeps orphan job files
and checkpoints the WAL.

| Table | Class | Kept |
|---|---|---|
| `sessions` | prune | until `expires_at`; a live session is never matched |
| `login_challenges` | prune | the 5-minute TTL plus a minute of slack |
| `login_limit` | prune | failures quiet for a whole window, once the lock has ended; a locked address is kept |
| `setup_tokens` | prune | a used token or an unused expired token, 30 days; an unexpired token is kept |
| `net_grants` | prune | a revoked grant, 30 days; an active or unprocessed grant is kept |
| `jobs` (and `jobs/<id>.log`/`.lock`) | owned by `core/jobs.py` | 30 days, never the newest 200; a quiet kind's succeeded scheduler run, 1 day |
| `stats_host` / `stats_container` | owned by `core/stats_history.py` | 7 days and 12 000 rows / 1 day and 200 000 rows |
| `migrate_reports` | owned by `migrate/reports.py` | the newest 20 |
| `dns_backups` | owned by `dns/store.py` | the newest 20 |
| `external_route_takeovers` | owned by `lifecycle/route_takeover.py` | 7 days, once closed or its app is installed |
| `backups` | owned by `backups/run.py` | GFS from settings; failed sets after 24 h |
| `forward_cells` | bounded | replaced per target on every forward check |
| `activity` | permanent | append-only history |
| `apps`, `deployments`, `custom_apps`, `app_generations` | permanent | one (or one history) per installed app |
| `updates` | permanent | one row per (app, container) |
| `ports`, `addresses`, `links`, `external_routes`, `cert_assignments`, `certs` | permanent | installed state, bounded by the object count |
| `settings`, `secrets_index`, `schema_version`, `notify_channels` | permanent | configuration and names; one row per key/object |
| `admin`, `admin_totp`, `admin_recovery_codes`, `login_policy` | permanent | credential and policy state |
| `switches`, `switch_aliases`, `app_generation_upgrades`, `stalwart_upgrades` | permanent | rollback/restore windows; never deleted |
| `net_segment_state`, `net_segmentation`, `stack_networks` | permanent | rollback state and one row per stack/network |
| `dns_manual`, `dns_state`, `dns_pending` | permanent | zone state, bounded by the record count |
| `setup_install_plan` | permanent | one plan; a new plan replaces its rows |
| `runtime_state` | permanent | small facts that survive a restart; each row is deleted by the module that owns its key |

A job file with **no** `jobs` row (a regular `^\d+\.(log|lock)$` file older than 7 days) is an orphan
and is removed, at most 5000 per run. `runner.lock`, a symlink and any other name are never touched.

## The database and its WAL

- **The WAL is bounded.** Every connection sets `PRAGMA journal_size_limit=67108864` (64 MiB), and the
  nightly prune ends with `PRAGMA wal_checkpoint(TRUNCATE)`. A checkpoint that a reader or writer
  blocks is skipped and logged at info, never an error.
- **No `VACUUM` and no `auto_vacuum` change.** Most of the file is `activity`, which is never pruned, so
  there is little to give back. `VACUUM` takes an exclusive lock (every writer waits) and needs free
  disk roughly equal to the database; switching `auto_vacuum` only takes effect after a `VACUUM`. Free
  pages are reused by new rows.
- `hull doctor` reports `db.size`: the database, `-wal` and free-page bytes. It warns when the WAL is over
  256 MiB (the checkpoint is being starved), and never fails.
- `hull doctor` reports `db.integrity`: SQLite's `quick_check` on the database. It fails when the file is
  damaged. A backup run whose copy of the database fails the same check still archives the raw file, but
  marks the set `partial` (error `manager_db`) so it never looks like a good set.

## Free space

The doctor reports low free space on each root (`storage.free_space`) and how full the Plex
transcode scratch is (`storage.transcode_capacity`). See [troubleshooting.md](troubleshooting.md).

`storage.data_usage` speaks up earlier, by how full `data_root` is. It only advises: nothing is deleted, paused or
blocked.

| Used | Shown as | What to do |
|---|---|---|
| 70 % | info | Look for media you no longer need |
| 80 % | warning | Free up space, or plan a bigger disk |
| 85 % | warning | Protect the space that is left: pause large downloads |
| 90 % | warning, marked critical | Free up space now |

While `storage.free_space` already warns or fails for `data_root`, this check is shown as info, so one full disk is not
counted twice.
