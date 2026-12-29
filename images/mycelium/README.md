# The Mycelium image of StackHull

The app `mycelium` uses `ghcr.io/automationnexus/stackhull-mycelium`. It is the image of
[Mycelium](https://github.com/corveck79/mycelium) 0.6.3 (MIT, by corveck79) with one program replaced, `spore-smb`, the
server of its network share.

**Why.** Three faults of that server are corrected.

1. It gives every file the time 0, the year 1601. Plex then answers 404 when a player asks for the file
   itself (direct play). It is reported as [corveck79/mycelium#52](https://github.com/corveck79/mycelium/issues/52). Here every
   file is dated 2024-01-01, always the same, so Plex never takes a file for a changed one.
2. It keeps up to 48 MB for every file it ever read, so about 30 files fill 1.5 GB and it ends while others may be watching.
   Here it keeps that for at most 16 files, and lets go of files nobody has read for a minute when a new one is opened.
3. When TorBox refuses the question for a size, Mycelium answers 0, and the server kept that for 30 minutes. The file could
   not be read for as long. Here a size of 0 is an error and is asked again at the next try.

| File | What it is |
|---|---|
| `Dockerfile` | fetches Mycelium's source at the commit of v0.6.3, applies the patches, tests and builds `spore-smb` and puts it on Mycelium's own image; everything is pinned by commit, digest or `Cargo.lock` |
| `fixed-date.patch` | correction 1 |
| `read-ahead.patch` | corrections 2 and 3, with unit tests |
| `cargo-lock.patch` | the seven crates that are missing in the `Cargo.lock` of v0.6.3, in the versions its published program was built with, so that `--locked` works |
| `fake_mycelium.py` | stands in for Mycelium when the share is tested |

## Numbers

The tag is Mycelium's version plus a fourth number for the build of this directory: `0.6.3.2`. `IMAGE_VERSION` in the
`Dockerfile` and `tag` in `src/stackhull/apps/mycelium/app.yml` are the same, and a unit test compares them.

- A published number is never used again. Raise the fourth one for every change here, also in `docs/settings-catalog.yml` and in
  `ALLOW_V4` of `tests/unit/test_repo_hygiene.py`, which takes four numbers for an address.
- Never publish a plain `0.6.3`, and no suffix such as `0.6.3-1`. A redeploy looks for the running tag in the new repository
  first, so a plain `0.6.3` there would be taken instead of the corrected build. `series` in `app.yml` accepts no suffix, so
  StackHull would not know such a tag as a version.

## Publish

Do this before the release of StackHull that names the number, or Mycelium can't be installed or redeployed with it.

1. Merge the change into `dev`. The pull request has built both architectures and checked the three corrections.
2. Run the workflow **Mycelium image** on `dev`. It builds and checks again, publishes the number and attests it.
3. The first time only: make the package public (its page, Package settings, Change visibility).
4. Check it without being signed in to ghcr.io, with the number in place of `NUMBER`:
   `docker buildx imagetools inspect ghcr.io/automationnexus/stackhull-mycelium:NUMBER` must list `linux/amd64` and `linux/arm64`,
   and `gh attestation verify oci://ghcr.io/automationnexus/stackhull-mycelium:NUMBER --repo AutomationNexus/StackHull
   --signer-workflow AutomationNexus/StackHull/.github/workflows/mycelium-image.yml --source-ref refs/heads/dev` must pass.

The tags that end in `-amd64`, `-arm64` and `-candidate` are steps of the workflow; StackHull ignores them.

## Back to Mycelium's own image

When a Mycelium release has all three corrections, point `app.yml` at `ghcr.io/corveck79/mycelium` with that release (it must be
above 0.6.3) and delete this directory, its workflow and the entry in `.claude/hooks/upstream-waits.json`. Leave the published
packages: installs use them until they are redeployed.
