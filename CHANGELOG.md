# Changelog

All notable changes to StackHull are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [2.12.7] - 2027-01-02

### Changed

- Mycelium: with `ONLY_ORIGINAL_OR_PREFERRED` on, the original language is now enough, also next to other languages; until now a release with a third language had to hold a preferred one as well. Of releases in the same quality Mycelium takes the original alone first, then the original with a preferred language. A release without the original is only taken when no other can be had, whatever its quality, or when the others are cinema recordings or too small to be the film. Upgrades keep the original language as far as the name of a release tells. Releases that were blocked for a third language stay blocked until you take them off Mycelium's blacklist page.

## [2.12.6] - 2027-01-01

### Added

- Mycelium: a new setting, `ONLY_ORIGINAL_OR_PREFERRED` ("Languages" in Mycelium's settings, off by default), takes a title only in its original language, in a language you prefer, or in both. A release with any other language is only accepted when it has the original and a preferred one as well. Mycelium looks at the names of the releases and, after adding a title, at its real audio tracks; a wrong one is removed, blocked and searched for again. Titles added before you switch it on stay.

### Fixed

- Mycelium: a telecine copy (`TC`) counts as a cinema recording, the series monitor and the upgrades no longer take a release that is blocked, and the audio tracks are read again when another release takes the place of a file.

## [2.12.5] - 2027-01-01

### Fixed

- Heimdall: with version 2.8.10 and newer, pages behind StackHull loaded without styles and scripts and signing in could fail, because Heimdall no longer trusts a proxy by itself. StackHull now tells it which networks Traefik reaches it from (`TRUSTED_PROXIES`). An installed Heimdall gets this with `hull redeploy heimdall`, or with its next update that brings a new image.
- Mycelium: its daily clean-up took the episodes 110 to 119 of a season for copies of episode 11 and removed all but one, and the same for every other number above 99. Plex then showed them as unavailable. It now reads the whole number. Episodes that are gone already come back when you request the season again.

## [2.12.4] - 2026-12-30

### Fixed

- Mycelium: a requested series without a release was put on the list of wanted films and later added as a film, often with its IMDb number (`tt1234567`) as its name in Plex. It now waits as a monitored series with the requested seasons only, and a title that is known only by its number gets its name from TMDB. Mycelium also no longer searches again and again for episodes of the seasons 1 to 9 that it has registered already. Films that were made of a series before stay until you remove them in Mycelium. Update Mycelium to get the correction (`hull update mycelium`).

## [2.12.3] - 2026-12-30

### Fixed

- Mycelium: all episodes of some season packs played the same wrong episode, because Mycelium did not recognise names such as `S03E01_Title` or `3x01` and took the largest file of the pack. It now finds these episodes, refuses one it can't find instead of playing another, and corrects earlier wrong picks by itself after its next start. An episode that its release names only in a way Mycelium doesn't know, such as `Season 3/01 - Title`, no longer plays, and a release whose episodes all share one file loses that pick at its next start. Update Mycelium to get the correction (`hull update mycelium`).
- Links: when Maintainerr starts before Plex, it looks the server up again and saves the address and port it found. A sync now puts StackHull's address, port and SSL setting back when the stored Plex token is still the one StackHull wrote and StackHull linked the slot before, so the link stays ok instead of showing a conflict. A slot with another token, or one StackHull never linked, is still left alone as a conflict. This also applies if you point Maintainerr at another Plex server yourself while it keeps the token StackHull stored: the link is put back to the address StackHull wrote. Set the link to manual or off first if you want Maintainerr to keep your own server.

## [2.12.2] - 2026-12-29

### Changed

- SnappyMail: a new install now gets version 3.3.3. Before, it got 3.2.1, which lacks the security fixes of 3.3.1, and StackHull held every 3.3 version back as "not yet validated". Installed ones are now offered the 3.3 versions, and automatic updates take them. Newer versions are found from there on too: this one has a fourth number, and StackHull would have skipped every later version with three. The link to Stalwart works as before. If you sign in with a plus address (user+tag@example.com), your settings and contacts look empty after the update: since 3.3.1 SnappyMail keeps them in a folder with a new name and does not move the old one, whose files stay where they are.
- Mycelium: StackHull now offers three-part releases (0.6.4, 0.7.0) after its four-part build. Before, a newer release with fewer numbers counted as a moving tag and was never offered. Mycelium sets `min_parts: 3` in its update block.

### Fixed

- Mycelium: a TorBox film or episode could look damaged or without sound in Plex although the file was fine, because Mycelium's share answered some reads with less than was asked for and Linux kept zeros in place of the rest. The share now always answers in full. It also no longer fetches the same 16 MB again for every read after a short one. Update Mycelium to get the correction (`hull update mycelium`).
- Mycelium: every scan by Plex asked TorBox's file servers for the size of each file again, and after thousands of these questions they refused all connections for hours. Mycelium now remembers a size for 7 days, also after a restart. Update Mycelium to get the correction (`hull update mycelium`).

## [2.12.1] - 2026-12-29

### Fixed

- Mycelium: a TorBox title could stay unreadable, for 30 minutes or for good, after TorBox refused one question about it, because Mycelium took the length of the error page for the size of the film. The next try now asks again, and wrong sizes that were kept earlier are ignored.
- Mycelium: its share kept up to 48 MB for every file it had ever read, and restarted when about 30 files filled its memory. It now keeps that for at most 16 files. Update Mycelium to get both corrections (`hull update mycelium`); a redeploy keeps the running version. A Mycelium installed before 2.12.0 that was not redeployed since gets them with its redeploy.

## [2.12.0] - 2026-12-28

### Changed

- Storage: **Prepare titles from a collection** (`paths.virtual_ready_collection`) now takes two Maintainerr collections, one with films and one with series, each name on its own line. Films and series take turns, and the titles a day, the limit of 30 an hour and the pause of a day count for both together. When one of the two can't be read, nothing is started from the other one. One name works as before. Before you go back to 2.11.0 or older, take one of the two names out. [docs/storage.md](docs/storage.md#prepare-titles-for-the-tag) explains it.

### Fixed

- Updates: when StackHull takes an app's image from another repository than the installed one, the check no longer offers versions from the old repository, and an update is refused with "redeploy the app first". Before, such an update pulled one image and started another, failed and was rolled back.
- Clean-up of old images: images from a repository that StackHull used for an app earlier are now found too.
- Mycelium: Plex answered 404 when a player asked for a file itself (direct play), because Mycelium's share gave every file the year 1601 as its date. StackHull now uses its own build of Mycelium 0.6.3, `ghcr.io/automationnexus/stackhull-mycelium`, in which every file is dated 2024-01-01, until Mycelium corrects it ([corveck79/mycelium#52](https://github.com/corveck79/mycelium/issues/52)). Redeploy Mycelium once to apply this (`hull redeploy mycelium`); it shows as pending until then, and its data and settings stay. Plex then sees a new date on every streamed file once and may analyse them again, which TorBox can answer by refusing connections for a while: read [docs/storage.md](docs/storage.md#before-you-redeploy-for-the-new-file-date) before the redeploy.
- Storage: a title that StackHull was preparing for the tag `virtual-ready` was given up for 90 days as "no longer in the collection" when Maintainerr could not check its rules once, or when the name of the collection was emptied just as a run began. It now goes on while it is in the collection. New titles are still chosen only when Maintainerr could check them.

## [2.11.0] - 2026-12-28

### Added

- Storage: StackHull can prepare titles for the tag `virtual-ready`, off by default. Name one Maintainerr collection in **Prepare titles from a collection** (`paths.virtual_ready_collection`), and StackHull lets Mycelium add a streamed copy of its largest titles and opens each copy once, so that the tag can be decided. It prepares 5 titles a day (`paths.virtual_ready_daily`), starts nothing while 30 titles went into TorBox in the last hour, and stops for a day after a rate limit. Your own Maintainerr rule chooses the titles, and StackHull deletes nothing. The new doctor check `storage.copy_prepare` shows what was prepared and why others were left out. Read [docs/storage.md](docs/storage.md#prepare-titles-for-the-tag) first.

### Changed

- The tag `virtual-ready` also accepts a streamed copy in the title's original language when every soundtrack of the local file is in that language, for example for a film without an English release. A copy in the language of Mycelium's setting **Audio language** is still enough.

### Fixed

- Clyde accepted requests but added nothing, because it had no source for title data. The install now also asks for a TVDB API key and a TMDB API key. Both can be left empty: leave TVDB empty when you use Trakt, and sign in to Trakt in Clyde. A key you empty in Clyde later stays empty at redeploys and updates; a reinstall or a restore writes StackHull's copy again, the TVDB key only while Clyde has no Trakt client ID. For a Clyde that is already installed, add the TVDB key in Clyde under Settings, Required Settings; until then a step on its page says so.

## [2.10.0] - 2026-12-28

### Added

- Mycelium has a new setting, **Start new series with the newest season**, off by default. With it and **Add titles from MDBList every day** on, StackHull reads your MDBList lists itself (at `api.mdblist.com`) and adds a new series with the newest season that has started, and later seasons as they come, instead of season 1. It starts at most 40 titles or episodes an hour, below TorBox's limit of 60, and nothing for an hour after a sign of a rate limit. Series you added yourself are left alone. The new doctor check `app.list_watch` names what was left out. [docs/apps.md](docs/apps.md#virtual-media-mycelium) explains it.
- **Library report** under Health, also as `hull storage report`: where the local files in Radarr and Sonarr and the streamed copies in Mycelium differ, for films and for each season of a series. It lists local files without a streamed copy, streamed copies that were not found in Radarr and Sonarr, titles with neither, and streamed copies that did not play the last time or were never opened. It runs only when you start it and changes nothing. When Radarr or Sonarr is away, the counts that need it read "Not known"; when Mycelium is, no report is made and the last one stays. [docs/storage.md](docs/storage.md#library-report) explains it.

### Changed

- The tag `virtual-ready` now asks for more: the copy in Mycelium must be at least 1080p and have a soundtrack marked with the language of Mycelium's setting **Audio language** (`No preference` accepts any). Titles that do not meet this lose the tag at the first run after the update.

### Fixed

- Clyde could not be installed: StackHull waited for its login page at an address that does not exist, and rolled the install back after five minutes. The check that Clyde's own login is on used a wrong address too.
- Clyde: a new install had no version, although its Seerr source asks for `Default`, so it took releases up to 2160p. It now starts with a version `Default`: at most 1080p, the higher resolution first, no HDR and no cinema recordings. An installed Clyde keeps its settings and shows as pending until you redeploy it. [docs/apps.md](docs/apps.md#virtual-media-clyde) says what to check, how old a title may be for an upgrade, and what Clyde does in your Plex.

## [2.9.1] - 2026-12-28

### Fixed

- Mycelium: when its network share reached its memory limit, it left a crash file of about 1.5 GB in the container each time. It no longer writes one. Redeploy Mycelium to apply this; that also removes the files already there.

## [2.9.0] - 2026-12-28

### Added

- Mycelium has a new setting, **Add titles from MDBList every day**, off by default. With it on, StackHull starts Mycelium's own list sync once a day, which adds up to 10 new titles; a new series starts with season 1. Enter your MDBList key and choose your lists in Mycelium first. `hull doctor` shows the last run. [docs/apps.md](docs/apps.md#virtual-media-mycelium) explains it.
- Storage: the setting **Tag titles that can be streamed** (`paths.virtual_ready_tag`), off by default. Every hour StackHull puts the tag `virtual-ready` on films in Radarr and series in Sonarr while Mycelium has a good copy of every local file of them, and takes it off as soon as that is not certain. A title that nobody has opened in Mycelium for 45 days loses it too. Your own Maintainerr rules can ask for the tag before they delete a local file; StackHull deletes nothing itself. The new doctor check `storage.copy_tag` shows how it goes. Read [docs/storage.md](docs/storage.md#a-tag-for-titles-that-can-be-streamed) before you let a rule delete by it.

### Fixed

- Mycelium: its network share could stop after many titles had been opened, and its titles were then unavailable in Plex until the app was restarted. The share keeps memory for every title it reads and never frees it. Once Mycelium is redeployed, its container starts the share afresh after a quiet moment, and starts it again if it ever ends. Mycelium shows as pending until you redeploy it.

## [2.8.0] - 2026-12-28

### Added

- New app **Mycelium**, an alternative to Clyde: films and series from a TorBox account for Plex, with its own web page to look titles up. It needs the virtual media folder, a TorBox key and a TMDB key. It is `internal` by default, a domain is allowed behind the StackHull sign-in, a LAN port is not. Its setting **Audio language** chooses the language of new titles. Add titles in small batches: each new one goes into TorBox once when Plex scans it, at most 9 a minute. Read [docs/apps.md](docs/apps.md#virtual-media-mycelium) before you install it.
- Storage: StackHull mounts the network share of Mycelium in the virtual media folder by itself, read-only. It follows a new address after a redeploy, repairs a mount that no longer answers, and takes it off when the app stops or goes. The mount stays while StackHull restarts, and `hull doctor` says why when it is away. No other app may ask for this. [docs/storage.md](docs/storage.md#the-share-of-mycelium) explains it.
- Seerr is linked to Mycelium: approved requests go to Mycelium through Seerr's webhook, next to Sonarr and Radarr. A webhook that already sends elsewhere, or to Clyde, is not overwritten. A title that is new to Seerr only arrives after you enter Seerr's address and API key in Mycelium yourself; [docs/apps.md](docs/apps.md#virtual-media-mycelium) says why.
- **Local files first** also works with Mycelium. With Clyde and Mycelium both installed it follows one of them.
- qui: the option `data_access`, off by default, gives qui a read-only view of the data folder at the path qBittorrent sees, so the hardlink condition of its automations works. StackHull turns Local filesystem access on for the qBittorrent instance it manages, and off again with the option. It turns on no automation or orphan scan, but a rule you had turned on before starts to see the files. [docs/apps.md](docs/apps.md#qui-and-the-media-folder) explains it.

### Changed

- qui: the first link sync after this update turns Local filesystem access **off** on the instance StackHull manages if you had switched it on by hand, because that qui has no data folder. Instances you added yourself stay as they are.

## [2.7.0] - 2026-12-27

### Added

- Storage: the setting **Virtual media folder** (`paths.virtual_root`), the parent folder for apps that stream remote files through a mount. It is not set by default, and nothing changes until you set it. [docs/storage.md](docs/storage.md#virtual-media) explains it.
- New app **Clyde**: films and series from a TorBox account as files Plex can play, through a mount in the virtual media folder. It is internal by default and needs more rights than other apps. Read [docs/apps.md](docs/apps.md#virtual-media-clyde) before you install it.
- Maintainerr is linked to Seerr by StackHull: with both installed, Seerr's address and API key are entered in Maintainerr's settings, and the manual step to connect Seerr is gone. A different Seerr that you entered there yourself shows as a conflict and is not overwritten. So does the same Seerr under another address; there **Take over** only switches it to the internal one.
- New app **qui**, a web interface for qBittorrent, in the Downloads stack. StackHull makes its account and connects it to qBittorrent. It is `internal` by default, a domain is allowed, a LAN port is not. It gets no access to your media files, and StackHull turns on none of its automations, orphan scan or cross-seed. Automatic updates are off for it.
- Plex: reads the virtual media folder, read-only at `/mnt/virtual`, once the folder is set and Plex is redeployed or updated. While Plex has it, StackHull keeps its automatic trash emptying and media deletion off, so a streaming mount that is away cannot empty a library, and puts your own values back when the folder goes. The new doctor check `apps.plex_library` warns when that failed. [docs/apps.md](docs/apps.md#plex-and-virtual-media) explains it.
- Storage: the setting **Local files first** (`paths.virtual_library`). Plex then sees a streamed title only while there is no local file of it: the streamed one goes when a local file arrives, and comes back when that file is gone. It is off by default. `hull storage library --preview` shows what it would do, and the new doctor check `storage.virtual_library` how it goes. When anything is unknown, for example because the streaming mount is away, it changes nothing, and a link whose file is still on the mount goes only when there is a local file, or when a better version of the title replaces it. [docs/storage.md](docs/storage.md#local-files-first) has the steps in Plex.
- Plex: the option `data_read_only` mounts the data folder read-only in Plex. It is off by default.
- Doctor check `storage.data_usage`: how full the data folder is, as info from 70 %, a warning from 80 % and 85 %, and marked critical from 90 %. It only advises and never blocks an install. [docs/storage.md](docs/storage.md#free-space) has the levels.
- Doctor check `storage.virtual_mount`: warns when the mount of an app that streams into the virtual media folder is missing or does not answer. It never opens a media file.
- Seerr is linked to Clyde: approved requests go to Clyde through Seerr's webhook, next to Sonarr and Radarr. A webhook address you entered yourself shows as a conflict and is not overwritten.

## [2.6.1] - 2026-12-27

### Added

- BetterDesk: the setting **Calls from devices that share an address**, for devices behind one router that call without a BetterDesk login. It is off, as before. Turn it on when such a device reads that the ID does not exist although the other one is online; with 3.6.80 this can also happen to a single device after its UDP port has changed. While it is on, the server does not check whether a caller at a shared address is banned or not yet approved. The update to 3.6.80 warns about it.
- App packs: a hook `before_start(ctx)`, which runs right before an app's containers are pulled or started: at an install, at a redeploy that changes something and when a stopped app is started, but not at an update or a rotation of a secret. A pack that uses it sets `min_manager: 2.6.1`.

### Changed

- Loki: new installs get Traefik v3.7.23 for the gateway in front of Loki, with its publisher's security fixes.
- Bazarr: new installs get 1.6.3, with its publisher's security fixes. From 1.6.3 on, Bazarr sees the visitor's own address behind the proxy, on a new install and after an update to it. An install that already runs 1.6.3 gets this with its next update. After five wrong passwords Bazarr now makes the next login wait for up to 30 seconds. The providers Subs4Free and Subs4Series are gone.
- Loki: the gateway in front of Loki gets update offers of its own again. Until now StackHull skipped it whenever it ran the same Traefik version as the built-in proxy.
- Cleanuparr: new installs get 2.11.5, with its publisher's security fixes.
- BetterDesk: new installs get 3.6.80, with its publisher's security fixes. An existing install is never updated by itself: start the update by hand. **Devices that connect to the device bridge (CDAP, port 21122) with an API key need one step after it:** a device that is already registered is refused until an administrator binds its key to it, once. A key belongs to one device, so devices that share a key each need their own. [docs/apps.md](docs/apps.md#remote-desktop-three-servers-one-group) has the commands. Ordinary RustDesk clients do not use these keys. Accounts that sign in through OpenID Connect are linked again at the next login and need a verified e-mail address.
- code-server: new installs get 4.151.0, and updates up to 4.151 count as tested. It fixes a flaw by which a crafted session cookie could use up the memory of code-server, and login cookies now carry the `Secure` attribute behind HTTPS. You may have to sign in once more after the update.
- Paperless: new installs get 3.6.3, and updates up to 3.6 count as tested. Two things change in Paperless itself: a list of PDF passwords in a workflow is split at line breaks only, no longer at commas, and a user needs the general permission to view notes to see the notes of a document. Its helper Gotenberg moves from 8.7.0 to 8.38.1, the line Paperless itself names, and its page converter may only open its own temporary files.

### Fixed

- An update that crosses several warnings of an app shows all of them. Before, only the newest one was shown.
- SnappyMail: a login on a new install no longer ends in an error. The domain file StackHull writes had no part for mail filters (Sieve), which SnappyMail needs at every login. It is added, switched off; a file from before gets it at the next link sync, which runs every night. A part that is there already is not changed.
- Apps taken over from 1.x show the version that really runs. Before, a redeploy wrote the catalog's version beside the old image, so an old app looked current, and a step over a major version was offered as a patch that the schedule could apply. The version now comes from the registry or from the image itself, and is `unknown` when neither names it. An unknown version needs the same confirmation as a major, also for an app without version offers, and is never updated by the schedule. The next update check corrects existing installs, and no container is recreated for it.
- A container without version offers, for example a sidecar, keeps the tag of the image it runs when a release of StackHull raises the pinned one. Before, the new tag was shown while the old image ran. The update is still offered, but the schedule and `hull update --all` no longer take it: there is no version to compare, so it can be a major, and you start it yourself. `hull update --all` says so under its list.
- A raised pin alone no longer makes the next redeploy recreate the containers of such an app.
- An update check that breaks on one app still checks the others. The job then fails at its end and names the app.
- The check before a Stalwart upgrade, and the rollback steps of a v1 migration for Plex, Stalwart and Cross-Seed, no longer follow a link (to a file or to a folder), wait on a pipe or read a file of any size in the config folder of the app. The Stalwart check now refuses such an `etc/config.toml` and says why; before, it passed or hung.
- Tautulli on a domain now sees the address of each visitor instead of Traefik's, so wrong passwords from a stranger no longer lock everybody out. StackHull sets `http_proxy` in Tautulli's `config.ini` only while Traefik is the only way in: not on `lan` or `internal`, and not with a host port or an extra network of your own. When you open such a way in later, StackHull takes the setting back before the containers start. A value you set yourself for another proxy stays. An installed Tautulli gets it with its next update.

## [2.6.0] - 2026-12-26

### Added

- App packs: `settings_extra_env.secrets` names extra settings of an app that are secret. The Settings tab of the app shows one field for each, the API refuses a plain value for it, and `hull app settings <app> --env NAME=-` stores it as a secret. A pack that uses the list sets `min_manager: 2.6.0`. No built-in app uses it yet.
- Doctor check `apps.plain_secrets`: names the app and the variable, never the value, while a setting that is secret now still has a plain value from before. Entering a new value moves it to the secret store.
- `hull backup finish-restore --go-back` and `--go-on`: after a restore of StackHull itself was cut off, put the previous state back or finish the restore. Both work while the service cannot start.
- `hull dns release`, and **Release the hold** under Settings, DNS: make the present machine the one that manages the zone. The new doctor check `dns.machine` says when a hold is on.
- `hull dns restore <id> --dry-run` shows how many records a DNS backup would create, change and delete, names those to be deleted, and writes nothing.

### Changed

- DNS: a copy of an install, or an install restored on another machine, changes no record by itself until the hold is released there. In `auto` mode every change waits in the review queue, and no DNS backup can be restored. The first run after the update remembers the present machine without a hold. Replacing the only network card or the machine id, or installing the system again, causes a hold. A restore on the same machine normally needs no release, but it holds DNS when the set names another machine, when it would make DNS more active than it is now, for example from `off` to `auto`, or when StackHull cannot tell which machine the set is from. When StackHull was installed again on the same machine and DNS has not been switched on since, its own set needs no release. Two installs that already share a zone are not held, because each remembers its own machine: stop one of them or set its DNS mode to `off`.
- DNS: when the public IPv4 changes, the A records of the panel, the apps and the mail host move by themselves only once the ports have answered at the new address. Until then the change waits for your review. Behind a router without hairpin NAT the test cannot succeed: approve the change, or use a manual row set to `nat`. A record that already carries the present address is not offered for deletion because a test failed. A manual row set to `nat` follows the address without the test. After you approve the deletion of an address record, a DNS run starts at once, so its replacement does not wait for the schedule.
- `hull dns restore <id>` and the panel say how many records are created, changed and deleted, and name those to be deleted. The command now asks first. Without a terminal it needs `--yes`: scripts that call it have to add it. A backup of another zone is refused.
- An extra setting that ends in a backslash cannot be stored as a secret, because the environment file of the app could not hold it.

### Fixed

- Restoring an app: after a power cut or a stopped service in the middle, the next start puts the previous config folder back. When StackHull cannot rule out that newer data is in place, it moves nothing, and **Needs attention** names the folder with the data from before. The app is not started then: start it yourself. While the app's folder is missing, a start, redeploy, update or restore of the app is refused with the way to put it back. Before, the app could be left without its config folder.
- Restoring StackHull itself: after a cut the service does not start on parts from two different states. Its log names the folder with the previous parts and the command or commands that end it.
- Restored files are written to disk before the previous copy is removed.
- Updating StackHull: a helper process that is killed is started again and goes on where it stopped. After a restart of the server in the middle of an update or a rollback, the panel shows how it ended instead of "running" for ever. After a rollback that was cut off, the newest copy of the changes made since the update stays in the folder `selfupdate/` until you delete it. The update from 2.5.0 is still run by the old helper: if it is cut off and the panel stays away, run `systemctl start stackhull`.
- When an update of StackHull fails and is taken back, the database goes back before the program, so a cut in between can no longer start the older version on a database it cannot read.

## [2.5.0] - 2026-12-25

### Added

- Notification event `backup_stale`: a message when the panel shows "Backups need attention". It is sent once a day until one channel has delivered it, at most 14 times, and again only after the backups were fresh in between. A host whose first backups never complete is reported 48 hours after its oldest attempt. Existing channels get the event once it is ticked in Settings, Notifications.
- An app that kept its config is installed again with the version that ran last when that is newer than the catalog's version, because an older version could damage the kept data. The install dialog and the job log name that version. When it cannot be downloaded, nothing is installed. After a rollback it is the version you went back to; after a rollback done before this release it can be the newer one.
- The service unit sets `MemoryHigh=50%`, so the manager is slowed down before it can use up the memory of the host. No job is killed. An existing install gets the limit when `install.sh` runs again.
- Notification events `vpn_outside` and `vpn_boot_down`: an app that runs outside its VPN although its VPN is on is stopped, held and reported once, and one message after a boot names the apps that stay stopped because their tunnel is not healthy. A start of such an app is refused until it is redeployed, and a backup or a restore does not start it either. Existing channels get the events once they are ticked in Settings, Notifications.
- The rollback preview names the date the data goes back to and the paths the snapshot leaves out.
- A question comes before a certificate is removed, a secret is rotated or reset, and two-factor authentication is turned off.
- **Needs attention** names an app whose password rotation was interrupted, because the app and StackHull may then hold different passwords. The entry goes away when the password was rotated again, when the stored one was checked, or when the secret was deleted.

### Changed

- A message that could not be delivered is tried again after 10 seconds, 1 minute, 5 minutes, 30 minutes and 2 hours.
- With `dns.mode = auto`, a certificate waits until its DNS record is written, and the DNS run then requests it. While there is no record it is tried about every 10 minutes, at most five times, then once a day, with a `cert_failed` message for each failure after the short tries. In `review`, approving a record requests its certificate; `off` behaves as before.
- A request body over 4 MiB is refused with 413 before it is read into memory. The routes that receive Observe data keep their own limit.
- Running `install.sh` again without a version repairs the installed version instead of upgrading it. `--version` still hands over to `hull self-update`. When the version to repair is not on PyPI, the script names `--wheel`; when pypi.org cannot be reached, it says so.
- App catalog: Portainer 2.45.6, Traefik 3.7.23, code-server 4.149.1 and Wizarr 2026.12.2.
- The folder a rollback replaces is no longer deleted. It stays beside the app's folder as `<folder>.hull-before-rollback-<job>`, or inside it when the app's folder is a mount point, until the next successful update of the app. The job log and the activity list show the path, and backups leave it out. The folder of a rollback that failed or was cut off is never deleted by StackHull.
- A rollback to a snapshot older than 24 hours needs the typed phrase `roll back <app>`, on the command line `--confirm "roll back <app>"`; `--yes` does not replace it. A rollback is refused, with the reason, when there is too little free space to keep the present folder, when the VPN of the app was turned on or off since the snapshot, or when the snapshot would bring back a port, a network or a fixed address the present settings no longer have.
- After an update that was cut off, and after a rollback that did not finish, a redeploy, an update and every change that needs a redeploy are refused until the app is rolled back. Before, a redeploy could start the old version on data the new one had already changed. The same goes for an app switch, the upgrade of the mail server, secret rotation, a change of the host name, a move to another stack network and a start that would have to create containers. A redeploy that was refused is queued again after the rollback. An app whose rollback failed under an earlier version is free again as soon as it runs the old version.
- The preview of a removal warns when an update of the app was cut off, because installing the app again on the kept data can start the older version on data the newer one changed.
- When the folder of an app is a mount point, a restore no longer deletes the `.hull-pre-restore-*` folders an earlier restore left there. Delete them by hand once you do not need them.
- The mode of a link and the certificate an app serves change only with **Apply**. Before, the arrow keys on the closed list were enough.
- The restore preview says which folder is replaced and what is lost with it, and names a backup as the way to keep it.
- A backup that is asked for while a different one runs is refused with 409 instead of ending as if it were done. The nightly backup tries again every five minutes.
- An IPv6 address for the shared WireGuard tunnel is refused on a host with IPv6 switched off, with the reason. Before, the tunnel was saved and did not come up. `hull doctor` warns about a saved one.
- Pack hooks read at most 16 MiB per file (`max_bytes=` raises it) and 4 GiB per database file, and list at most 100,000 names in a folder.
- Portainer is stopped briefly for every backup and before an update, because its database cannot be copied safely while it runs.
- App packs: the sign-in limits of BetterDesk count the real client instead of the proxy, and SFTPGo can be adopted when its data folder is a link to the same folder.

### Fixed

- Backups: what an app writes while it closes is now in the set. A file that was replaced during the online copy is stored in its new form, a file or database that is gone is named in `index.json` under `vanished`, and a file that is missing although the app was stopped makes the set `partial` instead of complete. A download breaks off when a file ends early.
- `--json` output and the parameters stored with a job are always valid JSON. Hiding a secret could leave a bare `****` where a value belonged, so other tools could not read the output. A job whose stored parameters were masked is not retried with the mask as a value.
- An unhealthy app counts as reported only once a channel has delivered the message, with at most three messages per failure. The first message dropped by the rate limit leaves a `notify.failed` row in the activity log.
- The log line of a refused Observe push names the sender instead of the proxy in front of it.
- At shutdown the database is not closed while a refused connection is still being recorded.
- The backup metrics of a Proxmox node leave templates out. Copy the new script to the node; StackHull does not install it.
- Updates: when Docker stops answering for a moment while an update waits for the new version, the wait goes on, and an update that fails this way after the new containers were started is rolled back like any other failed update. Before, it was left half done.
- A second click, or a second request while a rollback is queued or running, does not roll back one more version.
- The stored report of a v1 dry run shows the result of the check of Vaultwarden's admin token, which was masked. Its name in the JSON is now `vaultwarden_admin_check`.
- A log-out that fails keeps you signed in and says so. Before, the sign-in page appeared while the session could still be good. A lost or outdated CSRF cookie is renewed for a valid session, so the log-out works again.
- The update page can be used again after its job failed, was cancelled or was interrupted.
- Edits in Settings, Observe that belong to another role are kept while you look at the roles.
- Screen readers announce the end of a job and the removal of an old name.
- A password rotation whose last step failed says that the app already took the new password, instead of only reporting an error.
- A slow answer from Docker or DNS about the address of the edge proxy no longer holds up the panel.

## [2.4.2] - 2026-12-24

### Fixed

- After a dialog closes, the keyboard focus stays on the page when the button that opened it is disabled by the job it started, or goes away with its row. Removing the last TCP entry point in the list no longer loses the focus either.
- Storage: a category or library name that was typed but not added joins the list when you leave the field, so it is saved with the page instead of being lost without a warning.
- v1 import: confirming folders in the answers file no longer drops the folder settings saved earlier for other folders and apps. The dry-run now checks an app's own data source in that case too.

## [2.4.1] - 2026-12-24

### Fixed

- Stalwart (1.x) is no longer restarted at every start of the manager and in every link run. StackHull compared the trusted proxy networks of the SMTP, submissions and IMAPS listeners as text, and Stalwart returns a single address without its `/32` or `/128`, so the same values were written again and mail was interrupted for a few seconds each time.

## [2.4.0] - 2026-12-24

### Added

- Colours, in the account menu: nine palettes, each dark and light, with Match device, Dark or Light, and a Calm motion switch that turns decorative movement off. The choice is kept per browser, and the sign-in page and the setup wizard use it too.
- A Settings page that lists every settings page by topic, with a search over the single settings. The command palette (Ctrl+K) finds single settings as well.
- `GET /api/migrate/dry-run` lists the stored v1 dry-run reports and says which can be applied now, and why not.
- `GET /api/apps/{app}/takeover` says whether an install's route takeover can be undone, until when, and why not.
- `GET /api/dns/pending` marks the rows that only rewrite a previous owner's note (`restamp`).
- The panel can now do what only the command line could: undo a route takeover, forget the credentials of a removed app, switch Exchange for Stalwart, rewrite DNS owner notes, choose the v1 dry-run report to apply, install a specific StackHull version, and check the VPN with your own test address.
- Settings > Domain shows the state of the edge (Traefik), with a Repair edge button. Networks & ports shows the gateways of the default network.

### Changed

- The panel has a new look: a floating top bar with a short menu instead of the sidebar, larger controls and clearer cards. On a phone the menu opens from a button. Pages that belong together are tabs (Jobs, Logs and Audit log under Activity; Doctor, Stats and Cleanup under Health), and all addresses stay the same.
- "Domain & certs" is now three pages in the menu: Domain, Certificates and Remote access.
- Log out is now in the account menu, behind the button with your initial at the end of the top bar.
- A confirmation can no longer be closed while its action runs, so its result is always shown.
- "Self-update" is now called "StackHull updates" in the menu, and "Auth" is "Sign-in & security".
- The core network's gateways can no longer be changed once the network exists, like its subnets. The manager listens on the gateway, so another value would have cut off the edge and the sign-in in front of apps. A wrong value stored before can still be corrected to the network's own gateway, or to `null` when that is the default.
- `network.probe_target` is checked when it is saved: it must be `host:port` with a host name and a port from 1 to 65535. An IPv4 address is refused, because the IPv6 check could never pass with it. A value stored before is kept.
- Undoing a route takeover is refused while another job of the app is queued or running, and before the app is removed when the old route could not be put back or another app needs this one.
- Undoing the takeover of a route without the StackHull login asks for the password again, like creating such a route. The question says that the route becomes public again (`public` in `GET /api/apps/{app}/takeover`).
- Turning on Exchange for Stalwart from the panel asks first and needs the password again, because it opens addresses to the internet. Turning it off and the command line work as before.

### Fixed

- Signing in returns to the exact address you opened, including the part after `#`.
- An app's update profile and the DNS settings show what was saved right after a save, instead of the old value.
- Restarting a stopped app now also records that it should run. Before, it ran but was treated as stopped on purpose: it did not come back after a server restart.
- A dialog stays open while its action runs, so its result or error is not lost.
- Resume on the v1 import page continues only the stopped import it shows. From an old browser tab it could start a new import with a newer report nobody had looked at.
- Applying a v1 migration accepts the phrase the panel and the guide show, `migrate stackhull`. The API and `hull migrate --apply` still asked for the product's old name, so an apply from the panel was always refused. The old phrase is no longer accepted.
- Switching away from an app that took over an external route ends the undo of that takeover, like removing the app does. A switch that fails and puts the old app back keeps it. Before, the old route could come back on its own at the next start. That is also so when the manager stops in the middle of the switch or of a normal removal.
- A CrossSeed that is installed again after it moved back to the shared data root gets its `cross-seeds` folder there too. Without the folder it could not start.
- The migration dry run compares SFTPGo's own data source with the v1 folder, as the migration itself does. It looked at the shared data root only, so the two could disagree.

## [2.3.0] - 2026-12-23

### Added

- An app's Settings tab has a Folders panel: the host folders the app uses, where each one appears in its containers, and where they can be changed. It replaces the line that showed migrated mounts only.
- The storage guide says which folders can be changed and when, and how to move one app's data or a whole root.

### Changed

- Stalwart moves from 1.2.4 to 1.3.2, and `hull update stalwart` now offers 1.3.x. Upstream withdrew 1.2.0 to 1.3.1. The update adds the booking, poll and video permissions of 1.3.0 to Stalwart's default roles with one brief extra restart and keeps the Exchange setting. From 1.3.0 on, a mail user can publish booking pages and polls that anyone on the internet can open on the mail host; take the `sysBooking*` and `sysPoll*` permissions out of the User and Group roles after the update if you do not want that. Read Stalwart's own 1.3.0 to 1.3.2 release notes first.

### Fixed

- The install dialog shows the folders the app will really use. It always named the shared data root, even for an app with its own data source or with no data folder at all.
- SABnzbd and CrossSeed get their folders (`usenet/complete`, `usenet/incomplete` and `cross-seeds`) in their own data source when they have one. StackHull always made them in the shared data root, where the app could not see them.
- `hull doctor` checks CrossSeed's data and link directories in its own data source, and the SFTPGo migration check compares SFTPGo's own data source with the v1 folder; both looked at the shared data root only.

## [2.2.0] - 2026-12-21

### Added

- Every notification now starts with a plain-language sentence built from the event's own fields (with a generic fallback when a field is missing) and lists below it only the fields the sentence does not already name. Internal bookkeeping counters (`state`, `episode`, `break_id`) are no longer shown.
- The update applied notification names the version move in its title and first line (for example `Update applied: sonarr v4.0.14 -> v4.0.15` and "sonarr (main) was updated from v4.0.14 to v4.0.15."), next to the old and new image digests and the job id; a digest-only update says "a new image build." and carries no version move.
- `update_applied`, `update_available` and the Updates API carry the app's release-notes link when its manifest sets `update.release_notes` (`{tag}` / `{version}` filled, kept whole up to 200 characters, `https://` only).

### Changed

- `vpn_self_heal` and `vpn_self_heal_gave_up` list the stuck apps comma-separated; `update_failed` names the error class in its first line.

## [2.1.1] - 2026-12-21

### Changed

- Release tooling only: StackHull is now released from the `dev` branch through `main`, and the promote workflow runs on GitHub-hosted runners. No user-facing changes since 2.1.0.

## [2.1.0] - 2026-12-20

### Added

- Built-in remote access for a site reached through another site's edge: `hull edge remote-access enable --from <edge-ip>` makes StackHull listen on a LAN address of the host (port 9444 by default) and serve the panel and the observe ingest paths to the named edge addresses only, replacing a hand-run reverse proxy. `status` prints the `hull routes add` line for the edge site; `GET /api/edge/remote-access` reports whether the listener is bound. `hull doctor` warns when it is on but not bound and names a hand-made `hull-panel-proxy.service` that still runs. The bind and edge addresses must be private unless `--allow-public` is given; the edge addresses are trusted on that listener only.
- The panel's Settings → Domain & certs page has a Remote access card for the same setting: the switch, listen address, port, edge addresses and the public-address checkbox, the live listening state, and the route command to copy for the edge site. Changing it asks for the password again, like the panel proxy and host lists.

### Fixed

- A panel behind another site's edge keeps its session: the edge now strips only its own domain-wide sign-in cookie (`hull_sso`) before a backend, not the backend host's own host-only cookies. Upgrade the edge site too.

## [2.0.4] - 2026-12-20

### Added

- `hull edge panel-proxy list|add|rm` and `hull edge panel-host list|add|rm` edit the panel's trusted reverse-proxy addresses and extra host names without a raw settings call.
- `hull doctor` warns when the bridge listener refused panel requests from a non-public address while the panel answers a forwarded host name, and names the `hull edge panel-proxy add` command to run.

### Changed

- Changing the panel proxy or panel host list from a browser session asks for the password again once
  the last sign-in is older than the re-auth window; the CLI is unaffected. A host name ending in a line
  break is refused.

### Fixed

- `hull credentials forget <app>` can no longer delete the one-shot inputs (such as a Plex claim) of an install
  that was just requested: the install request stores them and queues its job under a per-app secrets lock, and answers
  409 if a forget is deleting that app's secrets at that moment (a custom app's secrets are written the same
  way). A running job of the app never makes the request wait.
- `hull credentials forget <app>` is also refused while a queued or running job names the app in its parameters
  (a switch away from it that has not started yet, a restore) or may still use any app's secrets (a switch
  rollback or finalize, a 1.x migration step or dry run, a host rename), not only while a job of the app itself
  or an install is queued or running. It is also refused for an app the newest 1.x dry run lists while no
  migration has been applied yet, so a value stored for that migration stays; `--ignore-pending-migration`
  (API `?ignore_pending_migration=true`) skips only that check for an operator who will not migrate.
- `hull credentials forget <app>` will also find an app a future release retires whose secrets a 1.x migration
  copied without an owner (every such app is still shipped today). StackHull's own secrets stay out of reach. A
  malformed app id is a usage error (exit 2) before any request is sent.

## [2.0.3] - 2026-12-19

### Added

- `hull credentials forget <app>` (`GET` and `POST /api/apps/{app}/credentials/forget`) deletes the stored
  secrets of a removed app, including one this release no longer ships. It names them first and asks, or takes
  `--yes`, which a non-terminal run requires. It is refused while the app is installed or anything may still read
  them (a queued or running job of the app or any app install, a switch that can still be rolled back or
  finalized, an unfinished migration cutting it over, a custom app definition); the delete runs under the app's
  job lock. Only an id that is an app counts, and StackHull's own secrets (panel login and TOTP, CSRF key, DNS
  tokens, registry logins, backup key, notification channels, the shared VPN) are never touched. The delete needs a fresh password confirmation from a
  browser session, never prints a value, and records each deleted name in the activity log. `hull remove` now
  points to it.

## [2.0.2] - 2026-12-19

### Added

- `hull observe legacy list` and `hull observe legacy purge` (`GET /api/observe/legacy`,
  `POST /api/observe/legacy/purge`). Once a 1.x upgrade is verified, they delete the 1.x observe and federation
  credentials the upgrade kept for a rollback. The purge names them first and asks, or takes `--yes`, which a
  non-terminal run requires. It deletes only stored credentials with those 1.x names, never prints a value, and
  records what it deleted in the activity log. The `observe.legacy` doctor hint points to it.

### Fixed

- Removing an app a release retired (the 1.x `pve-exporter`) now clears Prometheus's link to it and its scrape
  file. Before, the link stayed in error ("left the catalog") and could not be unlinked. A links sync also clears
  such a link and its file on a host where it is already stuck.
- Edge: Loki's operational endpoints (ingester flush and shutdown, log deletion, the compactor, the ring pages,
  the ruler's API and rule writes, the runtime config and services pages, and the config dump) no longer route
  through its public domain, whatever the auth mode. Its query API, `/ready` and `/metrics` route as before.
- Push tokens (`hullpush_…`) are masked in logs, job logs, API errors and command output wherever other secrets
  are, even when the token was never registered with the redactor.
- Node agent install steps (the bundle README, the Alloy drop-in comment and docs/observe-agents.md) now enable
  Alloy at boot. The Alloy package leaves its unit disabled, so after a reboot the agent did not come back.

### Changed

- docs/observe-agents.md covers installing `prometheus-pve-exporter` for a node agent (a virtualenv, a 0640
  config, a systemd unit on `127.0.0.1:9221`, enabled at boot) and removing the kept 1.x credentials after an
  upgrade.
- The observe ingest capacity tests no longer depend on the machine's speed: the decode deadline is checked by
  its own test with a controlled clock. The production limits are unchanged.

## [2.0.1] - 2026-12-19

### Fixed

- Observe ingest: a Loki push in protobuf now accepts `Content-Encoding: snappy`, which Grafana Alloy sends.
  Before, the hub answered 415 and every agent's logs were dropped while its metrics arrived.
- Observe alerts: "Guest stopped that starts at boot" matched guests on `id` and `instance` only. With two Proxmox
  agents (each scrapes its exporter as `localhost:9221`), guests with the same VM id on both nodes made the rule fail
  with a duplicate-series error. It now matches on `site`, `agent` and `id`.
- Links: Take over now replaces a conflicting slot in Maintainerr, Bazarr, Jackett and Tautulli instead of failing
  with the same conflict.

## [2.0.0] - 2026-12-19

Observe is now push-based. Grafana Alloy agents on each Proxmox host and each StackHull site send metrics
(Prometheus `remote_write`) and logs (Loki push) over HTTPS to an ingest host on the hub. See
[docs/observe-agents.md](docs/observe-agents.md) and [docs/federation.md](docs/federation.md).

### Added

- `hull observe agent add|list|show|rm|config|bundle` and `hull observe agent token mint|list|revoke`. Each agent
  has its own tokens, minted on the hub and shown once (the hub keeps a SHA-256 digest only); the hub stamps the
  `agent` and `site` labels itself. A Settings, Observe page in the panel manages agents and mints tokens.
- Authenticated ingest routes, `POST /api/observe/ingest/metrics` and `/logs`, answered on the hosts in
  `observe.ingest_hosts` (those hosts serve nothing else and need no StackHull sign-in); the token is checked
  before the body is read, and requests are size-bounded.
- Retention settings `observe.retention_metrics_days` and `observe.retention_logs_days` (hub defaults 90 days of
  metrics and 30 of logs; other hosts 15 and 14), and `observe.agent_silent_s` (default 180).
- StackHull-managed logins for Prometheus (basic auth) and Loki (a login gateway). Every StackHull client is
  configured with them, and the edge adds the Prometheus login behind the StackHull sign-in.
- The Fleet view reads from pushes: states `ok`, `stale`, `waiting`, `no-token` and `disabled`; a stale or
  never-seen site shows no facts. Per-app container figures are exported on `/api/metrics`.
- Grafana: a `severity` label on every alert rule, a notification policy provisioned by StackHull (critical goes
  to ntfy and email at once; warning goes to email, repeated every 12 hours), and new rules (agent silent, probe
  failed, certificate expiry, backup failed, overdue or uncovered, ZFS pool degraded, SMART failing) and six
  dashboards (estate, Proxmox, hosts, containers, probes and certificates, storage and backups).
- Agents run blackbox probes (HTTP, TCP, ICMP) and a node agent can ship a Proxmox backup-status script.

### Removed

- Pull federation: the spoke routes `/api/federation/*`, the hub's fetch, the log cursors and the
  `hull federation site|logs|token` commands. `hull federation status` and `role` remain.
- `observe.targets`, `observe.scrape_interval_s`, `hull observe target` and the matching routes.
- The `pve-exporter` app and the `hull-pve` network.

### Upgrading from 1.x

- **Upgrade the hub first.** Expect a short gap in the fleet view while the hub is on 2.0 and sites are still on
  1.x: a site shows as waiting until it is upgraded and given a token.
- **Automatic migration.** On first start the daemon turns each Proxmox target into a `node` agent and each
  federation site into a `site` agent, all "waiting for first push" with no token, removes the old scrape files
  and stored target and federation credentials, and restarts Prometheus once. A node-exporter target that cannot
  be folded into an agent is reported by `hull doctor` (`observe.legacy`). Mint a token for each agent
  (`hull observe agent token mint <id>`) and install the pushing side. A migrated agent does not raise an
  "agent silent" alert while it is waiting: it becomes expected, and alerts when it goes quiet, after its
  first push.
- **Standalone hosts with observe targets.** Agents push only to a hub. On a host with federation off that
  used `observe.targets`, those targets are migrated to agents but nothing scrapes them any more until the host
  is made a hub (`hull federation role hub`) and agents push to it.
- **Retired `pve-exporter`.** Its container keeps running unused after the upgrade; remove it with
  `hull remove pve-exporter`.
- **Ingest host.** List the name agents push to in `observe.ingest_hosts` and route it to the hub on your edge
  or reverse proxy (no sign-in, ingest paths only); see [Observe agents](docs/observe-agents.md#the-ingest-host).
- **Spoke token.** A spoke stores the token its hub minted with `hull federation push-token set` (CLI only; the
  panel and setup wizard show only whether it is stored). Changing the federation settings or the push token
  from the panel now asks for your password again.
- **Grafana notification policy.** StackHull now owns Grafana's whole notification policy tree and replaces
  your edits to it; set up routing through the notification channels instead. The ntfy topic changes with it, so
  check which topic you are subscribed to under Settings, Notifications.
- **Alert changes.** Target down now fires after 5 minutes and is critical. Muting the `ntfy-local` channel
  (its enabled flag) also mutes Grafana's ntfy route.
- **SMART is opt-in.** Nothing scrapes `smartctl_exporter` by default; add a generic scrape of `127.0.0.1:9633`
  to the node agent to use it.
- **Logins.** Prometheus and Loki now require logins. StackHull's own clients are configured automatically; any
  client of your own must use the login (`hull credentials reveal`).
- **Pinned Alloy.** Install the same Alloy version on each Proxmox host that the bundled Alloy app uses.
- **Rolling back to 1.10.x.** The database schema is forward-only, so restore a backup or snapshot taken
  before the upgrade.

## [1.10.1] - 2026-12-17

### Security

- An observe target address is refused when it is link-local (`169.254.0.0/16`, `fe80::/10`), multicast or
  broadcast (`224.0.0.0/4`, `ff00::/8`, `255.255.255.255`), in `0.0.0.0/8`, or an IPv4 number not written as a
  dotted quad of plain decimal numbers (such as `127.1`, `2130706433`, `0x7f000001` or `010.0.0.1`, which the
  system resolver reads differently). Private (RFC 1918) addresses stay accepted.
- A stored observe target that an earlier release accepted but these rules refuse no longer stops the settings
  from loading: it is left out with a warning naming its id, its scrape files go at the next sync, and when a
  target with that id is added again it starts without the old credential.
- The observe target check resolves the target's name first and refuses the probe when any answer is a loopback,
  link-local, unspecified or multicast address; it then connects only to an address it checked, so a name that
  answers differently on a second lookup cannot redirect it. TLS still verifies the certificate against the name.
- Storing or removing an observe target's credential and the target check (which sends the credential) now need
  a recent password confirmation from a panel session, like other credential changes; the panel asks for it and
  retries. The CLI (local token) is unaffected.

### Changed

- Only one check of an observe target runs at a time: a second check of the same target while one is in flight
  is answered at once with 409 (conflict) instead of starting another probe. A check that hit its deadline while
  its probe was still blocked (for example in a name lookup) keeps the target busy until that probe ends.
- A node observe target that sends a basic or bearer credential over plain `http` is still accepted, but now
  warned about: `hull observe target add` and `list` print a warning, `GET /api/observe/targets` carries
  `credential_over_http`, and the panel shows a short warning on the target.

## [1.10.0] - 2026-12-17

### Added

- A hub can watch machines that do not run StackHull. The new `observe` setting holds scrape targets of two kinds:
  `node` (any host running node_exporter) and `pve` (a Proxmox VE node or cluster, read through the new
  `pve-exporter` app, so every VM and container on it shows up). Each target has labels (host, role, site), its own
  interval and an alerts switch; credentials are stored as secrets and written only to `.cred` files.
- `hull observe target add|list|remove|test` and `hull observe sync`, matching API routes, and a Settings → Observe
  page in the panel.
- Grafana dashboards "Proxmox overview" and "Hosts", and eight alert rules: target down, targets not scraped,
  filesystem or Proxmox storage over 85 percent, memory pressure, failed systemd unit, a start-at-boot guest
  stopped, and Proxmox node down.
- `hull doctor` checks the observe setup and the `hull-pve` network.

### Changed

- The `pve-exporter` app runs on its own network, `hull-pve`, shared only with Prometheus; a temporary network
  grant cannot attach it to another network.
- App updates and secret rotations create any link network the app declares before rendering it.

## [1.9.2] - 2026-12-16

### Added

- The browser tab title starts with the host's name (`<host> - <page> - StackHull`), also on the sign-in page, so
  tabs of several hosts can be told apart. The name is the site name set with `hull setup --site-name`, else the
  machine hostname; the public `GET /api/auth/setup` probe now returns it as `host_name`.

### Fixed

- A secret delete cut off by a crash no longer leaves a hidden, moved-aside copy of the file in the secret
  store. Startup finishes the delete: the file comes back when the delete never committed, and the copy is
  removed when it did. `hull doctor` (`state.secrets`) now reports such a leftover by name, with a restart hint.

## [1.9.1] - 2026-12-16

### Changed

- Raised the minimum versions of the main Python dependencies (FastAPI, Uvicorn, Pydantic, PyYAML, argon2-cffi,
  cryptography) to current releases, and moved the frontend toolchain and CI to Node 24.

### Fixed

- An install refused because the edge cannot come up deletes only the one-shot inputs its own request
  stored: the job carries a value-free identity of each stored file, so a value another request stored
  under the same name since is kept.
- That identity is now a random id stored with each secret write (database migration 2210), and the
  check and the removal happen in one database transaction, so two writes in the same instant or a
  write from another StackHull process can no longer be mistaken for each other.
- The error of a failed edge (Traefik) bring-up is shown in the install refusal with known secret
  values and credential shapes masked, on one line and clipped to 240 characters.

## [1.9.0] - 2026-12-16

### Added

- Installing an app that the edge (Traefik) serves - on the `domain` exposure, or with TCP or raw
  TCP routes - now brings the edge up first: when Traefik is absent or stopped the install job installs
  or starts it as its own step, under the edge locks, before the app is touched. When the edge cannot
  come up (ports 80/443 held by something else, unhealthy, or the bring-up fails) the install stops with
  the reason before anything about the app is written. The install preview (app and stack) reports the
  edge state and what will happen, and the install dialogs show an "Edge (Traefik)" line with
  "Repair edge" and "Install on LAN instead".
- `GET /api/edge/status` and `POST /api/edge/repair`, with `hull edge status` and `hull edge repair`.
- Doctor check `edge.running`: fails when something is routed (a domain-exposed app, a TCP route or an
  enabled external route) but Traefik is not running and healthy.
- External routes can be imported from and exported to a file. `hull routes import FILE`
  (`--update-existing`, `--dry-run`, `--yes`) reads a StackHull routes file or a Traefik dynamic YAML,
  shows a preview and writes only after you confirm; `hull routes export [FILE]` writes the current
  routes. The API gains `POST /api/edge/external-routes/import` (the write needs a recent re-auth and
  queues one edge apply) and `GET /api/edge/external-routes/export`. Traefik middlewares, paths, TLS
  options and env templates are not carried.

### Fixed

- An install refused because the edge cannot come up no longer leaves the one-shot inputs it was
  given (such as a claim token) in the vault.
- An install that starts while another job is restarting Traefik waits for that job and checks the
  edge again, instead of being refused with a request to repair the edge.
- The routes import preview names a row that has no host (a TCP or UDP router) by its place in the
  file, in the CLI and in Settings; a skip reason no longer repeats an env template name of any length.
- Reading a large routes file for import is several times faster when PyYAML has libyaml.
- `POST /api/edge/repair` answers 503 instead of 500 when the repair job cannot be queued.
- A routes file holding a value PyYAML cannot build (such as an integer of thousands of digits) is
  refused as a file error instead of an internal error.

## [1.8.0] - 2026-12-15

### Added

- A site's panel can now be reached through the edge of the site that owns the public domain (or any
  reverse proxy you run). Two `edge` settings, both empty by default: `panel_hosts` (up to 16 fully
  qualified hostnames the bridge listener accepts in its `Host` header, besides
  `<panel_host>.<domain>` and the listener's own address) and `panel_proxies` (up to 16 IPv4
  addresses of reverse proxies whose `X-Forwarded-For` / `X-Forwarded-Proto` headers the panel
  believes; loopback, unspecified, `0.0.0.0/8`, multicast and reserved addresses are refused, and
  removing an entry revokes its trust at once). Changing the edge settings reloads the host policy
  and the trusted-peer cache.
- Notification emails (and the test notification) from a site with `edge.panel_hosts` set and no
  `edge.domain` of its own now carry `https://<first panel host>/` as the panel link; a site with
  its own edge domain keeps `https://<panel_host>.<domain>/`.

## [1.7.2] - 2026-12-15

### Changed

- Doctor checks now have an `info` status for notes: counted separately in the summary (CLI text
  and JSON, API document, panel) and never given a "Fix it" link. `storage.fs_type` reports its
  notes (network share such as CIFS/SMB, tmpfs, an untested filesystem kind) as `info`; an
  unreadable `/proc/mounts` stays a warning.

### Fixed

- The ownership scan, dry-run preview and ownership fix skip config subpaths owned by a sidecar
  that runs as its own image user (`runs_as: image`) — for example Immich's Postgres `postgres/`
  directory, which the image entrypoint chowns to its own user. Before, those paths were reported
  as wrong-owner warnings and the ownership fix would have tried to chown them. The v1 migration
  ownership passes and dry-run count honour the same excludes.

## [1.7.1] - 2026-12-15

### Fixed

- qBittorrent: credential handling now understands both qBittorrent config layouts — the sectioned
  `[WebUI]` layout qBittorrent 5.3+ saves (plain `Username`, `Password_PBKDF2` and `Port` keys under
  `[WebUI]`, save path under `[BitTorrent]`) and the legacy `WebUI\*` keys under `[Preferences]`.
  Credential verify, rotation, migration adopt, the preseed and the v1 migration probes all read a
  sectioned config, and a write to it drops stale legacy copies of the keys it sets. Before, verify
  against a sectioned config reported the username as different and a rotation wrote keys the app
  ignored.

## [1.7.0] - 2026-12-15

The per-host certificates release: with a domain set, every host gets its own certificate and its own
DNS record instead of one shared wildcard, so a reissue for one app touches nothing else, and a host
moving to a new public IPv4 address or IPv6 prefix updates its records in one automatic run.

### Added

- Per-host certificates: one certificate per host the edge publishes (the panel host, each app host
  including group hosts, each enabled external route host and the Traefik dashboard host), created and
  removed automatically as the edge changes. A certificate consumer (stalwart, sftpgo, plex, adguard)
  gets one certificate covering all its host names; AdGuard's on the `domain` exposure also carries
  `*.<adguard host>.<domain>` for its DoT/DoQ ClientIDs under `dns01_cloudflare`. Each certificate is
  issued, renewed, swapped, edge-checked and verified on its own.
- Upgrade: the first start creates the host rows and keeps the legacy `default` certificate as
  Traefik's fallback until every host certificate serves a production certificate covering all of its
  names, then retires it and prunes its directory. `hull cert issue` without `--name` queues every host
  certificate that still needs one. Host certificates follow `edge.domain` and `certs.challenge`; they
  cannot be assigned, edited, given a token or removed individually. Named certificates are unchanged.
- DNS: an explicit A/AAAA record per host, written by the reconciler. The zone-wide `*.<domain>` record
  is no longer desired and the reconciler removes it once the legacy `default` certificate is retired;
  the nested `*.<adguard>.<domain>` record for AdGuard DoT/DoQ clients stays.
- DNS: fact-explained address moves - an A record moving to the fresh public IPv4, or an AAAA record
  moving into the host's new `/64` (same suffix, or the host's own new address) - no longer count
  toward `dns.write_cap` and pass the family guard, so a new provider or IPv6 prefix updates every
  record in one `auto` run. Creates, unexplained updates, metadata-only drift and deletes are still
  counted or held for review.

### Fixed

- A domain cleared and set again, or changed twice before the new host certificates are issued, queues
  the new host certificates at once instead of waiting for the daily check.
- Preflight and renewal checks use the certificate's own challenge and Cloudflare token, so a named
  certificate with its own token passes the DNS-01 check.
- A certificate whose host row disappears while its swap is running is discarded cleanly and leaves no
  key behind.

## [1.6.0] - 2026-12-14

The federation onboarding release: a hub and a spoke can be set up from the wizard or from the CLI
without opening Settings, and notification titles carry the site identity so mail from several
installs is easy to tell apart.

### Added

- `hull federation` command group: `status` (role, site, roster and live fleet state), `role off|hub|spoke`,
  `token mint [--json]`, `site list|add|set|token|rm` and `logs run`. Tokens are read from stdin or asked
  for with echo off, validated before any write and registered for redaction; they are never taken from
  the command line or printed back by the CLI.
- `hull setup --role standalone|hub|spoke --site-id <slug> [--site-name <name>]` sets the federation role
  and the site identity during headless setup and asks the running daemon to queue a links sync.
- Notification titles (daemon events and test sends) are prefixed with the site identity - `[Name]` or
  `[id]` - when the install has a site name or id.
- Setup wizard: a Role step between Domain and certs and Updates, with Standalone, Hub and Spoke cards.
  A hub can add its first site and token; a spoke can mint a token, copy it and is told to paste it on
  the hub.
- Settings, Federation: a Get started checklist that shows which setup steps remain and refreshes after
  a token is saved or removed; the site-settings error is shown next to it.
- Fleet and Settings, Federation empty states link to the next step.

### Changed

- Doctor federation checks now name the exact next command.
- Settings, Federation fetches the fleet once and shares it between the checklist and the site form.
- Docs: federation quickstart "Connect two sites in 5 minutes" and the `hull federation` reference.

## [1.5.0] - 2026-12-14

The central observe release: sites stay independent StackHull installs, and a host given the hub role adds a read-only view of the sites it lists - a Fleet page fed by each spoke's metrics and recent logs. There is no database migration for existing hosts beyond the new federation cursor table.

### Added

- Federation (Central Observe): sites remain independent StackHull installs, and a host given the hub
  role adds a read-only view of the sites it lists. Settings, Federation sets the role, the site roster
  and each site's bearer token; the token is stored in the hub's own secret store and is never returned.
  A spoke serves `GET /api/federation/metrics` and a bounded `GET /api/federation/logs` to the bearer
  only while federation is on. The hub scrapes each site's metrics into its own Prometheus with a
  `site` label and pulls each site's recent logs into its own Loki every five minutes. The new Fleet
  page lists each site's reachability, app count, unhealthy apps and updates, and shows a stale or
  never-seen site as such rather than green. The doctor reports the role, token, sites and log store.

## [1.4.2] - 2026-12-13

Fixes `hull migrate-host` on pre-rename hosts and opens a static WireGuard provider's forwarded ports on the
shared tunnel. There is no database migration.

### Fixed

- `hull migrate-host` works on a host whose Compose plugin lists projects through `docker compose ls`
  (the read-only Docker wrapper now allows that call).
- The rename keeps the sink environment file's own mode and owner when it rewrites it, instead of
  replacing a group-readable secret file with a root-only one.
- An app on the shared tunnel behind a custom WireGuard provider now accepts inbound peers: the tunnel
  opens each member's resolved `p2p` listen ports (qBittorrent: its Torrent listen port) on its own
  interface, from the members' settings, never assuming a port number. A changed listen port counts as a
  pending change, so an update cannot recreate the app on its new port while the tunnel keeps the old one.
## [1.4.1] - 2026-12-13

Fixes the blockers a host still carrying pre-rename names hit in 1.4.0: the one-time rename now runs as a
background job instead of holding application startup, the startup work and scheduled jobs that write the
networks, the edge or the link references wait for it, and its edge step takes the locks a Traefik recreate
asserts instead of failing the pass. There is no database migration.

### Fixed

- The one-time host rename runs as a background job after the panel is up instead of blocking application
  startup. Run inline, the pass held startup for its whole duration, so a self-update off a pre-rename
  release never saw the new version become healthy within its two-minute window and rolled itself back.
  The startup work that would run after it, and the jobs that reconcile the stack networks, the edge, link
  references, the shared VPN and segmentation, now wait until the pass is finished instead of racing it.
- The rename's edge step takes the same locks a normal edge apply does (the network, the edge and
  Traefik's own app lock) before re-rendering and reloading the edge; without them the step failed with a
  lock error and left the pass unfinished. A host whose pass stopped there finishes it on the next start.

## [1.4.0] - 2026-12-13

The sites release: a host can declare who it is for the metrics a hub collects, any app's data mount
can point at a volume or share of its own instead of `data_root`, and the fleet gauges cover sites,
apps and pending updates. It also finishes the one-time host rename for hosts whose pass stopped
part-way after updating from 1.1.x. There is no database migration.

### Upgrade notes

- A declared app data source that is missing at start now holds its app (`restart: "no"`, startup
  owned by the manager) instead of letting the app write into the empty local directory beneath the
  mountpoint. This is deliberate: an app only ever writes to the storage the operator declared, so a
  vanished disk cannot silently receive new data. Nothing changes for hosts that declare no app
  bind.
- A host whose one-time rename stopped part-way (the new default network's addresses collided with
  the old one) finishes it on the first start of this release. Affected containers and networks are
  recreated once; app data is untouched. Do not run `hull migrate-host` by hand meanwhile.

### Added

- Per-app data source (Settings, Storage): an app bind `app:<app>:<container>:<target>` with a
  `path` renders that directory into the app's data mount instead of `data_root`; declared
  `required_external` it is gated like a root, declared `optional_external` it never blocks or
  holds anything. Any bundled media app can keep its data on a dedicated disk or NAS share of its
  own without editing its bundle, a declared source that is absent fails the doctor's
  `storage.app_mountpoint` check (doctor-only; it never blocks installing another app) and holds
  that app's deploy and start, and a live app's bind is read-only once installed.
- Site identity (Settings, Site): an optional short id and name marking this host as one of
  several sites for a hub to collect; unset means a standalone install, and a name requires an id.
- Fleet metrics for a hub: `hull_site_info{site,version}`, `hull_site_configured`,
  `hull_apps_total`, `hull_updates_available` (installed apps only) and `hull_apps_unhealthy`.

### Fixed

- The one-time host rename never lets the old and new default networks claim the same addresses at
  once: it removes the old containers, then the old networks, then creates the new network, then
  redeploys the apps, taking the network lock for every recreate. A resumed pass rediscovers the
  old networks from the stored values it already rewrote, keeps the network creation planned across
  a second interruption, and redeploys every app the failed pass had left down instead of trusting
  a stale journal.

## [1.3.0] - 2026-12-13

The settings release: the tuneables the catalog had fixed in code are typed settings with their
upstream defaults, a generated catalog documents every variable a manifest declares, qBittorrent's
listen port can finally change (and moves the published port with it), and every app container runs
in the system time zone. There is no database migration. Several apps show a pending redeploy after
the update because their rendered output now carries `TZ` and the new settings defaults; app data is
untouched, and each app picks the new rendering up on its next redeploy.

### Upgrade notes

- Nothing that ran before the update changes behaviour on its own: every setting defaults to the
  value the release pinned in code, so an app's environment is the same except for `TZ`, which now
  carries the host's own zone instead of the container image's UTC default. Change a setting in the
  panel's Settings tab or with `hull app settings <app>`; it reaches the container on that app's
  next redeploy, and it never changes the app's stored data.

### Added

- A per-app settings catalog (`docs/settings-catalog.md`, generated from the manifests): every
  variable a manifest declares is either a typed setting or a recorded constant, and each app
  records the image tag whose upstream environment reference was reviewed — an image bump fails
  the unit tier until the new tag is reviewed.
- Settings (panel Settings tab; `hull app settings <app>`):
  - the four Servarr apps (radarr, sonarr, lidarr, prowlarr): log level, analytics, automatic
    updates, instance theme and name;
  - autobrr: log level/size/backups, update check, profiling, metrics;
  - immich: log level/format, the setup wizard toggle (turn it off once the admin exists), ML model
    TTL/workers/timeout/arena;
  - ntfy: log level/format, cache and keepalive, attachment limits, visitor limits;
  - trawl: intercepting proxy, browser pool, scrape deadline, named sessions, first-tier transport;
  - flaresolverr: log level, HTML logging, captcha solver, headless, media, wait timeout,
    Prometheus, browser language;
  - betterdesk: enrollment mode, relay, P2P first, signal rate limit, peer timeout, session idle;
  - better-ccflare: model and pricing refresh, offline pricing, auto-vacuum, usage polling, stream
    timeout, pool-exhausted status, daily spend alert, on top of the existing fourteen;
  - vaultwarden: sign-ups, invitations, sends, verification, push, WebSocket, trash retention;
  - sftpgo: the brute-force defender's five knobs, idle timeout, connections per address;
  - grafana: sign-ups, analytics (three), versions kept, default theme;
  - wizarr: rate limit, session lifetime/threshold/cookie, gunicorn workers;
  - heimdall (internal requests, locale), alloy (GOGC), portainer (database compaction),
    profilarr (bulletin URL), seerr (log level), snappymail (upload/memory limits, start tracing),
    stash (external host), maintainerr (Sportarr-only), firefox and chrome (command-line
    arguments), byparr (log level), cortendesk (update check), paperless (mail fetch schedule),
    qbittorrent (torrent listen port), wg-easy (initial setup).
- A global time zone (Settings → General), defaulting to the host's own, rendered as `TZ` into
  every app container so app logs and schedules agree with the host clock.
- Manifest port rows may follow an integer setting (`setting: <key>`): the value drives the
  container port and the advertised port and, off the shared VPN, the published host port;
  collision checks see the resolved number, and a value that would collide is refused when it is
  saved or the app redeployed.

## [1.2.0] - 2026-12-13

The rename release: the command is now `hull` and the old two-letter tag is gone from every name
StackHull writes — the command links, the Docker containers and networks, the stack networks, the
environment prefix (`HULL_…`) and the stored state files. A host that ran an earlier release is
moved to the new names in one journalled pass the service performs itself on its first start.
Every app also accepts operator environment variables now. No new database migration; app data is
untouched.

### Upgrade notes

- The primary command is `hull` (`/usr/local/bin/hull`, linked to `/opt/stackhull/current/bin/stackhull`),
  with `stackhull` kept as the long form. The old command links, the Docker objects created under the
  old prefix, the stack networks, the recorded values that carry the old prefix and every managed file
  inside the apps that names it are moved once, on the first start after the update. The pass is
  journalled and resumes from where it stopped if the host restarts midway. Docker has no rename
  operation, so the affected containers and networks are recreated.
- `hull migrate-host` previews that pass: it opens the database read-only and prints every action,
  with anything that needs a decision marked blocked — while an action is blocked the first start
  changes nothing, and `hull doctor` reports the same state.
- Panel sessions end with the update (the session cookie follows the tag), and any `HULL_*`/old-prefix
  variables a service file set outside StackHull's own configuration are expected to be re-set. The
  state directory is the exception: the old `CS_STATE_DIR`, and a custom `state_dir` written in the
  old config file, both still resolve.
- `hull self-update --rollback` to a release from before the rename is refused by name: that version
  would open the old state path and come up empty. Restore the pre-update database backup by hand
  instead. A failed self-update that rolls back onto this same release is unaffected.

### Added

- Every app accepts extra environment variables, from the panel (Settings → Extra environment
  variables) and the CLI (`hull app settings <app> --env NAME=VALUE`; `--secret` keeps the value in
  the secret store and never shows it again). A name StackHull sets itself is refused with the
  reason, because the app's wiring, probes and routes read that same value.
- `hull migrate-host` prints the one-time host-rename plan without changing anything.

### Changed

- The authenticator issuer stays `Stackhull`; an authenticator enrolled before a display rename of the
  product keeps its label, with no re-enrolment needed.

### Fixed

- `hull doctor` names the stale command links it finds and the target they point at, instead of only
  reporting that some exist.
- `hull app settings <app>` on an app with no declared settings lists that fact and names the extra
  environment mechanism instead of printing nothing.
- The host migration never re-points a command link at an entry point the release does not ship, and a
  broken install keeps a working old link.

## [1.1.2] - 2026-12-12

A one-fix release. BetterDesk's backup no longer stops its containers; there are no migrations,
schema changes or rendered-output changes, so an installed host needs nothing beyond the update
itself and nothing has to be redeployed.

### Fixed

- A BetterDesk backup no longer stops the app. Its three SQLite databases (the console's sign-in
  database, the console's and the server's own databases) are declared, so the backup copies them
  with the online backup API while the app keeps running.

## [1.1.1] - 2026-12-12

A follow-up to 1.1.0: the mail DNS plan reads every key a Stalwart 1.x host publishes, the Wizarr
backup no longer stops the app, and the CI workflows are green again. No migrations or schema
changes; an installed host needs nothing beyond the update itself.

### Fixed

- The mail DNS plan reads the wrapped DKIM records a Stalwart 1.x host writes. A key whose value
  spans several lines (the RSA key) was reported as an unexpected entry, so its DNS record was
  skipped. Parentheses inside a quoted value or a comment no longer merge two records or cut one
  short, a record whose parenthesis opens on the following line reads in full, and a record still
  open at the end of the file is refused with its own reason instead of being taken as a malformed
  entry.
- Wizarr declares its cache database in the manifest, so its backup takes a hot snapshot instead of
  stopping the app and copying files.

### Changed

- The two CodeQL steps run the same version again (they had drifted apart, which failed the job for
  a pull request that bumped only one of them), and the panel shell tests wait for the tab title
  instead of reading it before the route has settled.

## [1.1.0] - 2026-12-13

A hardening and truthfulness release: backups, certificates, the edge and background jobs survive a
manager restart, monitoring and the CLI report what is really going on, and many app definitions are
repaired. It adds one additive database migration and a few image pin changes.

### Upgrade notes

- One migration (`runtime_state`, a new table; nothing else changes in the schema). It is forward-only:
  an older release refuses to start on a database that has it. `cs self-update` rollback restores the
  database taken before the update, so it is safe; a hand-made downgrade of the package is not.
- These apps show a pending redeploy after the upgrade because their rendered output changed. Redeploy
  them when convenient (`cs redeploy <app>`); containers are recreated and app data is untouched:
  better-ccflare (start command), Whisparr (one variable fewer), Seerr (runs under Docker's init),
  Plex (an unused variable is gone), Wizarr (proxy trust, health path, one mount fewer), Byparr,
  Prometheus (retention moved into its config), Alloy, Homepage and every other app with a Docker API
  proxy (watchdog flags), BetterDesk (port 21121 is no longer published), Firefox on the shared VPN,
  and SFTPGo, Immich, autobrr and Paperless (forwarded-address trust now limited to the edge network).
  Traefik restarts once when the static config is next applied (long-upload timeouts, HSTS middleware).
- Stalwart and qBittorrent get their trusted-proxy lists rewritten by the next links sync, or by
  `cs redeploy stalwart` / `cs redeploy qbittorrent`, without showing a pending redeploy.
- Stalwart: the step that adds permissions to its default roles now records the exact release it ran
  for. A host that already ran it on 1.2.4 runs it once more on the next update, `cs redeploy stalwart`
  or turning Exchange on. It pauses the mail server briefly. `cs doctor` warns until it has run.
- CLI exit codes changed; scripts may depend on them. A declined confirmation, or one needed without a
  terminal and not given, now exits 2 for every verb and changes nothing (before: 1, or 0 for
  `cs self-update` and its rollback). `cs remove` now previews and asks `[y/N]`; without a terminal it
  needs `--yes`. `cs update --json` (without `--check`) and `cs switch --json` for a switch, rollback
  or finalize are refused with exit 2. `cs links sync` exits 0 for intended states (a deferred link, a
  checklist step), 1 for a link in `error`, `conflict` or `exists-unmanaged`, and 2 when the sync job
  itself failed; `--strict` restores the old rule. `cs adopt` exits 1 when a broken `auto` link is found
  at the end of an adoption. The full table is in `docs/cli.md`.
- New or newly visible doctor checks may turn yellow or red on an existing host:
  - `links.status`, `db.integrity`, `apps.adguard_doh`, `apps.webhook_delivery`,
    `apps.definition_missing`, `dns.old_zone` and `edge.raw_tcp` are new.
  - `auth.login_policy`, `edge.lan_without_login` and the ten DNS checks existed but were missing from
    `cs doctor` and the panel's doctor in practice; they now run in every process, so DNS drift, a
    pending review queue or a broken DNSSEC chain can show up for the first time.
  - `apps.adguard_dot` warns when the allowed-clients list holds ClientIDs but no network, and
    `apps.credentials_in_use` no longer warns for an app whose login the operator manages.
  - `apps.ccflare_api_keys` judges by login mode: it fails with no active key when `/v1` is left open.
  - `edge.app_login_only` names an installed AdGuard that runs on its own login only.
- New AdGuard installs start behind the StackHull sign-in (DoH and Apple profile paths stay open). An
  installed AdGuard keeps its stored mode. Turning "Require StackHull login" off restores the old state.
- New better-ccflare installs start on the strict StackHull sign-in until an API key exists, then move
  to the app's own login as before.
- Prometheus, Loki and Alloy now default to a page on the domain behind the StackHull sign-in. Without
  a domain a new install needs one (or an explicit `internal` choice). SnappyMail likewise needs a
  domain on a first install. Installed apps keep their stored exposure.
- Image pins: a new Paperless install gets Tika 3.3.1 (update ceiling 3); a host already on Tika 4
  keeps it and must move its Tika container to a 3.x tag by hand. A new SFTPGo install pins
  `v2.8.0-alpine-slim` (ceiling 2.8) instead of the rolling edge build; an installed SFTPGo keeps its
  image until updated, and 2.8 supports upgrades from 2.7.x only and switches its SQLite database to WAL.
  The two helper probe images are re-pinned to current digests.
- wg-easy's `password` secret is no longer rotatable from StackHull (v15 reads it on first start only).
  Change it in the app: Account, Password, or the image's `cli db:admin:reset`.
- Pack authors: a pack that ships a `rotate(ctx, name)` hook, or uses `{{ network.trusted_cidrs }}` /
  `network.trusted_subnets` in a template, must set `min_manager: 1.1.0`; older managers refuse the
  hook and fail that render. Installing a pack, or replacing one with a new app id, now refuses ids that
  start with `custom-`; ids an installed pack already has still load. A webhook-sink `provide` must
  declare its `webhook:` block (a pack that does not is logged as a warning and stays loaded).
- Browsers remember HSTS for a year (`max-age=31536000`) for each host served over HTTPS. Anonymous
  calls to `GET /api/health` through the edge now get only `{"status": "ok"}`; monitors that read the
  version or checks there need the local token or a session.
- DNS: a record whose note already reads `managed by StackHull [..]` is now treated as owned, so a
  content or TTL difference becomes a normal update instead of a review-gated adopt.
- After the first start, Needs attention can show `jobs.interrupted` items once for jobs a restart cut
  off in the last 24 hours, until the same kind succeeds again.
- Each credential check now also runs once a day and after every install, redeploy, start, restart and
  rotation. A stored value the app refuses sends one `credential_rejected` notification.

### Added

- Opt-in raw TCP routes served by the edge: setting `edge.raw_tcp` (off by default, nothing renders
  while off), app definitions declare `raw_tcp` routes, and the bundled Plex app declares one on 32400.
  Settings > Domain & certs gets a "Raw TCP routes" switch that states what the route bypasses. The
  `edge.raw_tcp` doctor check reports a missing entrypoint, router or publish; `cs forwards` counts
  the route as a required forward; saving edge settings refuses a host port another listener uses.
- Apps whose own login only exists after first setup (Seerr, Wizarr, autobrr) install behind the
  StackHull sign-in and move to their own login once, when the app reports its first account exists.
  The move is recorded in activity and emits `app_login_ready`.
- Doctor check `links.status` and a link-aware `links.sync` summary that names failed links.
- `cs dns old-zone` lists the records the previous zone still holds after a domain change
  (`--export <file>` writes them atomically as 0600 JSON, `--forget` clears the note); doctor check
  `dns.old_zone` warns while the note exists. A domain change now remembers the zone it leaves.
- `cs dns restamp` lists records a previous owner's note marks as exact copies of what StackHull wants;
  `--apply` (with `--yes` off a terminal) re-stamps them through `POST /api/dns/pending/restamp`, after
  a backup, writing only the note. While `dns.mode` is `off` nothing is approved.
- Doctor check `db.integrity` (SQLite `quick_check`) and Needs attention items `jobs.stalled`
  (a queued job waiting over 30 minutes), `jobs.overdue` (a running job past its kind's limit, report
  only), `jobs.interrupted` (jobs a restart cut off) and `update.interrupted`.
- `cs update <app> --rollback` and the app's Roll back action accept the snapshot of an update the
  manager stopped in the middle of; the preview warns that containers may already run new images.
- Queued system jobs (`edge.apply`, `edge.reconcile`, `links.sync`, `system.drift_check`,
  `update.check`, `cert.issue`) queued by the scheduler or manager are replayed once after a restart.
- A credential is checked when it is set or rotated: `cs credentials set <app> <name> --current` (and
  the panel and API) waits for the app's verdict via a `credentials.verify` job. Packs may define
  `rotate(ctx, name)` in `hooks.py`; the panel's Credentials tab gains Reset for rotatable secrets.
- Doctor check `apps.webhook_delivery` and failure files for webhook sinks (see Fixed), `apps.adguard_doh`
  for AdGuard's DoH state, and `apps.definition_missing` for installed apps whose pack was removed.
- A new StackHull mark in the panel header, login and setup pages, tab and home-screen icons, the docs
  header and the README, plus a "<page> - StackHull" browser title on every route.
- `NOTICES` (fonts, icons, app logos and bundled JavaScript licences) ships in the package and sdist.

### Changed

- Monitoring and Needs attention: the update line accounts for every app ("N apps have an update -
  k auto, m manual only, j auto-update off"), and the dashboard tile, the `cs updates` header, the
  attention item and the apps list all use one rule for "an update is available" (a rolled-back digest
  or version no longer counts). Missing and unhealthy apps are named, and supporting containers are
  grouped under their app on the Updates page, with one Apply per app.
- `cs remove` previews what it will do and asks first; an app other apps require is refused.
  `--json` is refused where only text is printed, a call that outlives the client wait is reported as a
  timeout rather than as the service being down, and `cs logs --container NAME` reads sidecars.
- Clearing `edge.domain` queues an `edge.apply` at once, so routes and certificates stop being served
  right away instead of at the nightly reconcile.
- The login lockout: a successful sign-in clears the global lock, which now lasts at most 5 minutes
  (the per-address lock is unchanged).
- `cs adopt --apply` and `--resume` check the app links at the end through the running service. While
  an app still mounts the old state dir no sync is queued and the stored state is printed.
- Link tests: a webhook sink is not probed, and the Test result carries `checked`; the Connections tab
  shows "not checked" instead of "ok". A link waiting for its consumer to join the shared VPN says so.
- Settings that tell the truth: the storage jobs "Fix ownership" and "Re-create layout" ask first and
  need a recent re-authentication; refused saves name the field; save buttons stay busy until done.
- New AdGuard, better-ccflare and monitoring-app defaults: see Upgrade notes.
- A failed link unlink keeps its row as `error` with the reason ("the entries it created stay in
  <consumer>: remove them there") instead of deleting it; switching the link to `off` retries it.
- The authenticator issuer stays `Stackhull`; an authenticator enrolled before a display rename of the
  product keeps its label, with no re-enrolment needed.
- Release notes shipped in the package now carry the 1.0.0 to 1.0.2 sections, so `cs self-update --notes`
  and the panel show notes for the installed version.

### Fixed

- Backups: a restored set no longer reads `incomplete` and gets pruned; a symlink that points outside
  the config dir is left out of the archive and recorded as `skipped_links` instead of making the set
  unrestorable; a stop that did not stop the app fails that app's part of the set (the running check
  covers every container of the project); a damaged manager database makes the set `partial` and fires
  `backup_failed`; a half-done config swap undoes itself; retention runs after partial runs and gives
  full sets their own slots; a stop-for-copy no longer leaves a restore marked as stopped on purpose;
  a restore on a new host lists installed apps nothing defines and finds sets moved under the target.
- Backups follow the recorded intent after the stop: an app recorded as stopped is not started again
  after a backup; a corrupt set index no longer stops retention, and `cs backup verify` reports a bad
  entry as failed instead of crashing.
- Certificates: an issued certificate is kept when the store swap is interrupted, so a restart or a
  cancelled lock wait does not place a second order against the CA's duplicate limit. A startup hook
  finishes the swap; an unfinished issue leaves a record in `cert status` and the panel.
- The edge: a pending `edge.apply` survives a manager restart and runs at the next start; a remove
  records the apply before rewriting the dashboard watchers; a removal ends the route-takeover undo
  window right after the app is gone. Pending exposure changes (`edge.set_app`, `app.close_ports`) are
  settled at the next start: a change that would leave the app more exposed is rolled back, one that
  only narrows is completed, and an "undone" info item appears under Needs attention.
- Choosing a domain checks raw-TCP host ports stored while no domain was set (a 422 naming the field)
  instead of letting the apply job fail.
- The hourly health sweep keeps its failure counts and reported apps across a restart, skips containers
  still starting right after a host boot, and runs soon after start when the last run is overdue.
- Monitoring: a lost Docker daemon is reported once per episode (`docker_unreachable`); an app still in
  its old tunnel is not judged by the shared VPN tunnel; an adopted container carrying only the earlier
  labels is grouped with its app; an unhealthy shared VPN tunnel gets one warning; an installed app
  whose definition disappeared stays listed as `definition-missing` and `cs credentials verify` skips it.
- Updates: the weekly digest job no longer fails before it runs; a Firefox release published only as a
  build tag is offered; an update's own snapshot is usable after an interruption.
- DNS: SRV data and the proxied state survive a round trip (an update no longer turns the proxy off);
  `cs dns verify` exits non-zero on a bad token or zone; either ownership-note spelling is recognised
  for records, restore and LAN rewrites; `cs dns apply` / `reject` with a non-numeric id is a usage
  error; the reverse-lookup doctor check cannot hang on a stuck resolver; `cs dns old-zone --export`
  replaces the file atomically and its help no longer says "read-only".
- Links: legacy webhook sink rows no longer become a body-less GET, failed webhook calls leave
  `webhook-delivery/<sink>.failed` in qBittorrent's config dir, profilarr can unlink its managed
  entries, a link whose declaration is gone is pruned or reported, an unlink on an app still on its v1
  image is deferred and recorded as `link.unlink_failed`, and entries named under either display
  suffix are found and reused instead of duplicated.
- Packs and custom apps: a pack app id starting with `custom-` no longer makes operator custom apps
  disappear; creating a custom app with a held id answers 409 naming the holder; the pack archive size
  cap is enforced while extracting, not after reading.
- Apps: Plex library creation and the remote-access write wait out the post-claim sign-in window, and an
  unclaimed first install is stopped before it fails; SABnzbd on the domain is reachable behind its
  sign-in; trawl is healthy only once its solver answers; AdGuard enables and reports DoH on
  adopted hosts, trusts the edge subnets for client addresses and logs in under the config's own admin
  name; AdGuard `sso` keeps DoH and Apple profiles reachable; Seerr, Wizarr, Paperless, SFTPGo,
  Whisparr, Byparr, CrossSeed, wg-easy, SnappyMail, BetterDesk, Chrome and Firefox manifests are
  corrected; better-ccflare starts with the image's own command; Maintainerr's health gate needs the
  readiness probe; Stalwart's upgrade answers the forwarded-header question and logs unmapped settings;
  wg-easy's v14 to v15 guidance says to start once with `INIT_ENABLED=false`.
- Servarr login: a redeploy no longer rewrites an operator's External or OIDC authentication or a
  Forms/Basic login with a username; the doctor records such logins as operator-managed.
- Wizarr and autobrr staged-login probes match what the pinned images answer, so the move to their own
  login happens.
- The panel: an unreachable server shows "Cannot reach the server" with Retry instead of looking like a
  sign-out; log streams reconnect with backoff; unknown addresses show "Page not found"; Activity
  filters follow the address; Tab leaves the shell terminal; one password answer settles every waiting
  call. The setup wizard names the older install by its package name and version.
- Display text says StackHull, not the old two-letter tag; homepage, Jellyfin, Audiobookshelf, autobrr
  and AdGuard markers written by an earlier install under another spelling are recognised as ours,
  so a display rename reuses them in place instead of listing them as foreign.
- A v1 migration probe reports a stored key of an unexpected type as unreadable, not present.
- Needs attention: a lost Docker daemon turns critical only after three minutes unreachable, and a
  daemon error from another call after the container list answered no longer opens or ends the alarm;
  an interrupted update that can still be rolled back shows once, as a warning, and a successful
  rollback of that app stops asking for the update to be retried. The panel has icons for the VPN
  tunnel, Docker unreachable and interrupted update items.
- The weekly update digest fails its job when sending raises, says whether the notifiers got it, and
  is retried by the next daily run.
- A queued DNS change whose action no longer exists is dropped once with a plain reason (counted as
  skipped in the approval summary) instead of failing every later apply.
- The panel's attention page gives a rolled-back exposure change its own icon (it showed the generic
  bell), and an interrupted job now shares the failed-job icon instead of the clock used for late jobs.
- Stalwart: turning Exchange on or off, or reading its status, when the app's container is missing no
  longer raises and writes a misleading security entry to Activity. The job fails with
  "container missing: run `cs redeploy stalwart`" (or asks for an install), and the status read answers
  with the same hint.
- Error messages, CLI output, help text, hints, migration reports, the installer header and the
  published docs no longer carry internal planning labels or references to documents outside
  this repository; `cs backup list` and `cs backup encryption` point at
  `docs/updates-and-backups.md`. A switch preview taken before the upgrade is reported as stale once
  after it (preview again and confirm).

### Security

- HSTS (`Strict-Transport-Security: max-age=31536000`, no `includeSubdomains`, no `preload`) is sent on
  HTTPS responses only, never on the plain-HTTP redirect, ACME challenge or loopback calls. Anonymous
  callers of `GET /api/health` that arrive through the edge get only `{"status": "ok"}`, and
  `GET /api/health/ready` answers them 401.
- Forwarded client addresses are trusted only from the edge network for SFTPGo, Immich, autobrr and
  Paperless (proxy hop count 1 on `domain`, 0 on `lan` and `internal`); a network's own gateway
  address is never trusted. SFTPGo's login defender now scores the real client.
- A new better-ccflare install keeps `/v1` behind the StackHull sign-in until an API key exists; a new
  AdGuard install no longer exposes its own sign-in form to anonymous visitors.
- The pack archive size cap is enforced during extraction with a bounded stream, so a small archive
  cannot inflate past it in memory.
- An unclaimed Plex server is stopped when the first install's claim fails, so nobody else can claim it.
- Raw TCP routes document that they bypass the StackHull sign-in and TLS termination; the app's own
  login is the only gate.

### Docs

- Browser desktop apps (Chrome, Firefox): the StackHull sign-in is the only gate; SnappyMail's first
  login and its FastCGI port 9000 boundary; the adopt hint now points to the panel's Jobs page.
- The CLI reference lists the dns, updates, grant, forward, legacy-port and credential-verify commands
  and one exit-code table; `--no-start` is in the installer flags.
- `docs/security.md` states the lockout thresholds, HSTS, the reduced anonymous health answer and which
  apps the login guard skips; `docs/operator/dns.md` covers ownership-note spellings, `old-zone`,
  `restamp` and changing the domain; docs for networking, certificates, troubleshooting, backups and
  `docs/operator/mail-exchange.md` follow the behaviour above.
- `docs/development/testing.md` explains what CI runs and which tiers it skips.
- Every repository link, badge, the docs site address and the package metadata name the repository
  `StackHull`.

### Internal

- CI and release: every action is pinned to a commit SHA; a `bandit` job, an `integration (docker)` job
  and a `lock` job (hash-locked host install) run; coverage floors apply; `release.yml` verifies that
  the tag matches `pyproject.toml`, refuses a local version and a tag off `main`, and pins `build` and
  `hatchling`; the GitHub release title reads `StackHull <tag>`.
- Tests: Docker tests are selected by marker, every registered job kind is checked against the runner
  contract, the display-wording and planning-tag scans fail if old names return, and new unit and
  contract tests cover every change above.
- Tests: 41 more background job kinds run end to end through the real job runner, and a ratchet makes
  every new kind either driven or explicitly listed. The panel's attention icon table is checked against
  every kind the server can send, and against a kind listed twice. Test files, golden cases and test
  functions are named after the behaviour they check; the hardening gate's steps have word names and
  an unknown step name stops the gate before it runs.

## [1.0.2] - 2026-12-09

Follow-ups from the first in-place adopt of a production host. No migrations, no pin changes.

### Added

- `cs pack add <src> --replace` upgrades a pack in place while its apps are installed. The
  new tree is staged, checked (ownership, manifest, `min_manager`, digest, app ids, registry)
  and swapped in with its trust entry; any failure puts the old pack back. A replace is
  refused only when the new pack drops an installed app. It waits for running app jobs, and
  reports each installed app's pending redeploy. A pinned tag never moves backwards.
- `cs pack add --replace --restart` restarts `stackhull.service` so the new definitions load
  at once.
- Doctor check `adopt.legacy_mounts`: warns about containers still bound to the state dir an
  adopt renamed. They cannot start again after a restart or reboot until redeployed.
- Doctor check `install.cli_link`, and `cs doctor --fix install.cli_link` to create a missing
  `stackhull` command link. It never replaces an entry it did not create.

### Changed

- `cs pack add` run without a terminal (a script, or a remote command with no tty) needs
  `--yes` to trust a pack. Before, it trusted the pack without asking. It now refuses, exits
  2 and changes nothing. The prompt on a terminal is unchanged.

### Fixed

- `cs pack remove` and the panel's pack delete wait for a running install, update or
  redeploy on the pack's apps instead of racing it. The installed-apps check and the panel's
  registry reload run under the same locks.
- The API and the panel no longer offer to import a v1 install whose migration was
  finalized. `GET /api/migrate/v1` reports it as `retired`, and the v1 import page shows
  "Already migrated". `cs migrate --dry-run`, the dry-run and apply endpoints refuse to start
  a second migration of it; `--v1-state` stays a deliberate override.
- `cs pack add` installs a pack with the state dir's modes (0700/0600), so the first pack no
  longer turns `state.perms` red. Trust is unchanged: the pack digest does not cover modes.
- `cs adopt --purge-old` refuses while a container still mounts the old state dir, or while
  Docker is unreachable. `cs adopt --apply` and `cs adopt --resume` end by listing the
  `cs redeploy <app>` commands needed first.
- `cs adopt --resume` compares containers again (it skipped the check before), and only
  fails when managed containers disappeared.
- `install.sh` links `stackhull` on hosts that were migrated from v1, unless something else
  already provides the command.
- A finalized v1 migration's leftover state file no longer reads as a live v1 install. The
  preflight shows it as `v1.leftover_state` and never opens it.
- A plain `cs pack add` refuses an app id that another pack already provides.

### Docs

- Panel screenshots in the docs home page and the comparison page, and how to re-capture
  them (`docs/development/testing.md`).
- "Upgrading a pack" in `docs/app-packs.md`.
- The adopt guide describes the purge guard and the redeploy step. The install,
  migration and troubleshooting pages describe the `stackhull` link and the leftover v1
  state file.

## [1.0.1] - 2026-12-09

Polish found by the 1.0.0 fresh-install smoke test. No migrations, no pin changes.

### Fixed

- Doctor: a host without IPv6 egress is a warn naming `stackhull setup --v6-mode off`,
  not a v6 masquerade failure; a host with egress whose containers cannot reach the
  probe target still fails with the masquerade/return-route hint.
- Doctor: `storage.transcode_capacity` reads as one plain sentence and names Plex only
  when Plex is installed.
- Updates: the registry tag listing follows up to 100 pages with its own 180 s deadline,
  so a long lexical listing no longer cuts off the newest tags and reports the check
  truncated.
- Panel: a job's step list and health-gate result now render (the stored log's ISO
  timestamp prefix is tolerated).
- Panel: update rows show states as words, keep the `v` on both tags of an offer, and
  the dashboard Updates tile counts version offers as well as digest offers.
- Panel: installed apps show an "Update available" badge.
- Store: card names wrap between words beside their badges; the custom stack is titled
  "Custom apps" and listed after the bundled stacks.

### Changed

- Release notes in the panel render a small, safe Markdown subset (paragraphs, headings,
  bullets, bold, emphasis, code, and http(s) links); raw HTML stays literal text.
- README: CI, PyPI, Python, license and docs badges.
- Frontend development dependencies: npm minor/patch group update.

### Docs

- The nat66 `/48` pool comment and `docs/networking.md` now say the pool covers stack and
  sidecar subnets, not the core network's `/80`.

## [1.0.0] - 2026-12-08

### Added

- First public release under the StackHull name.
- App packs: install a private or third-party app from a signed, hash-pinned pack
  without adding it to the bundled catalog.
- Update profiles with safe automatic updates as the onboarding default.
- "Apply all safe" takes only patch, minor and tracked releases at or below the tested
  ceiling (never held, never a digest-only image move); the panel previews the exact
  list first and `stackhull update --all --safe` prints the same preview.
- A weekly update digest (optional per channel) and a second line on the Attention
  entry that separates safe from manual offers.
- A global "Recent update activity" list on the Updates page (every app, not one).
- `POST /api/jobs/{id}/retry` retries a failed, cancelled or interrupted job of a kind
  that re-reads live state (installs, redeploys, backups, certs, edge and update runs);
  one-shot kinds (migrations, cleanup previews, secret rotation, switch) refuse.
- A warn or fail in Doctor now links to the settings page that fixes it.
- Import an existing docker-compose file into a custom app: `POST /api/custom-apps/import`
  reads the file (nothing is stored) and the new-app form opens one service as a draft;
  named volumes, port ranges and variable values that cannot be carried are listed, not guessed.
- The setup wizard has a read-only "This machine" step (cores, memory, free space, GPU)
  with notes where the host may be tight; it never blocks setup.
- Backups can be drilled and copied off-site: `POST /api/backups/{set}/verify`
  (or `stackhull backup verify`) reads every archive of a set back, checking its
  size and sha256 and then every member's data, without extracting anything; the
  result is a `backup.verify` activity row and a failed job when any archive is bad.
  `GET /api/backups/{set}/export` (or `stackhull backup export`) streams the whole
  set as one tar for an off-site copy, and the panel's Export button mints a
  one-time, re-auth'd download link.
- The dashboard installs as an app (PWA): a manifest, 192/512/maskable icons and an
  apple-touch icon, and a service worker that deliberately caches nothing — a phone
  opens the panel standalone and a stale shell can never show old state.
- A gitleaks secret scan runs in CI over the whole history; `.gitleaks.toml` silences
  only the synthetic values the tests plant.
- Both install dialogs list the host ports an install would clash over — the holder,
  the next free port when there is one, and where a first install's web port would
  move — before it starts; the stack dialog previews the whole batch in one read.
- A digest-only image move (same tag, new digest) is shown as a diff under
  "same tag", on the Updates page and an app's Actions tab.
- A running job's view names the steps it has reached and shows the health gate's
  live line: what it is waiting for, the passing probe with its elapsed seconds, or
  the failure's own words.

### Changed

- The Python package and CLI are `stackhull`; `cs` remains as a compatibility alias.
- Bundled app pins moved to current upstream patch and LSIO rebuilds (Bazarr, Chrome,
  Cleanuparr, Heimdall, Jackett, Lidarr, Plex, qBittorrent, Radarr, SABnzbd, Sonarr, Tautulli,
  Uptime Kuma, Firefox, better-ccflare, and Stalwart generation 1); each stays inside
  its tested ceiling.
- A VM-gated pin wave raises the tested ceilings for AdGuard Home `1.0` (0.107 → 1.0.2),
  WG-Easy `15.5` (the breaking v15 rewrite), Autobrr 1.92, BetterDesk 3.6, code-server 4.149,
  CortenDesk 1.24, Homepage 2.9, Maintainerr 3.33, Prowlarr 3.1, SnappyMail 3.2, Trawl 1.13
  and Wizarr 2026.12; AdGuard's 1.0 and WG-Easy's new major are no longer blocked.
- A release above its tested ceiling (and every major) is offered but never applied
  automatically; the updates view says which and why.
- Webhook sinks declare their own request fields in the app manifest; no app name is
  hard-coded in the qBittorrent integration.

### Removed

- Private first-party apps are no longer bundled in public builds.

### Fixed

- SFTPGo's untested edge image no longer moves on the schedule: a manifest can pin a
  container with `auto_update: false`, the digest offer waits for a manual update, and
  the app badge reports it as manual-only.
- A version listing the registry cuts short (a repo with thousands of tags, such as
  Prowlarr's) no longer hides the catalog pin: a build the pin already moved to is
  still offered, so updating past a cut listing cannot strand an app on an old tag.
- WG-Easy's v15 credential check sends the `remember` field its login schema requires;
  a bare username/password pair was rejected as a validation error instead of a login.
- WG-Easy's v15 tunnel is IPv4-only (`DISABLE_IPV6`): the IPv6 path runs `ip6tables`,
  whose module v15 can only load with `SYS_MODULE` plus a `/lib/modules` mount, which
  the container registry forbids — on a host without `ip6_tables` preloaded, `wg-quick`
  failed and the app crash-looped.
- The Stalwart 0.15 → 1.2 upgrade's final verification only requires the `/opt/certs`
  mount when a certificate actually exists for the app (a host that never issued one is
  checked against its own mail configuration instead), and only a lost DKIM selector
  fails the upgrade — selectors a 0.15 store without DKIM had generated during the
  migration are logged, not treated as data loss.
- The health gate starts a container that Compose created but never ran (a racing
  recreate can leave one in the `created` state) instead of waiting out its timeout
  with "no address this host can reach".
- `GET /api/apps` and the panel's app list accept an app that comes from an installed
  pack; a loaded pack answered the list with a 500 ("source" only knew bundled, custom
  and fixture).
- A manual update re-takes the version a rollback restored away from before the next
  scheduled check re-offers it: the rollback clears `available_tag`, so a manual apply
  now falls back to `held_tag` instead of reporting the app "up to date".
- `stackhull self-update` returns as soon as a job fails before the swap (a refused
  wheel or version): it no longer waits out the full result-poll timeout for a result
  file that a pre-swap refusal never writes.

[Unreleased]: https://github.com/AutomationNexus/StackHull/compare/v1.2.0...HEAD
[1.2.0]: https://github.com/AutomationNexus/StackHull/compare/v1.1.2...v1.2.0
[1.1.2]: https://github.com/AutomationNexus/StackHull/compare/v1.1.1...v1.1.2
[1.1.1]: https://github.com/AutomationNexus/StackHull/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/AutomationNexus/StackHull/compare/v1.0.2...v1.1.0
[1.0.2]: https://github.com/AutomationNexus/StackHull/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/AutomationNexus/StackHull/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/AutomationNexus/StackHull/releases/tag/v1.0.0
