# The Mycelium image of StackHull

The app `mycelium` uses `ghcr.io/automationnexus/stackhull-mycelium`. It is the image of
[Mycelium](https://github.com/corveck79/mycelium) 0.6.3 (MIT, by corveck79) with one program replaced, `spore-smb`, the
server of its network share.

**Why.** That server gives every file the time 0, the year 1601. Plex then answers 404 when a player asks for the file
itself (direct play). It is reported as [corveck79/mycelium#52](https://github.com/corveck79/mycelium/issues/52). Here every
file is dated 2024-01-01, always the same, so Plex never takes a file for a changed one.

| File | What it is |
|---|---|
| `Dockerfile` | fetches Mycelium's source at the commit of v0.6.3, applies the two patches, builds `spore-smb` and puts it on Mycelium's own image; everything is pinned by commit, digest or `Cargo.lock` |
| `fixed-date.patch` | the correction |
| `cargo-lock.patch` | the seven crates that are missing in the `Cargo.lock` of v0.6.3, in the versions its published program was built with, so that `--locked` works |
| `fake_mycelium.py` | stands in for Mycelium when the share is tested |

## Numbers

The tag is Mycelium's version plus a fourth number for the build of this directory: `0.6.3.1`. `IMAGE_VERSION` in the
`Dockerfile` and `tag` in `src/stackhull/apps/mycelium/app.yml` are the same, and a unit test compares them.

- A published number is never used again. Raise the fourth one for every change here, also in `docs/settings-catalog.yml` and in
  `ALLOW_V4` of `tests/unit/test_repo_hygiene.py`, which takes four numbers for an address.
- Never publish a plain `0.6.3`, and no suffix such as `0.6.3-1`. A redeploy looks for the running tag in the new repository
  first, so a plain `0.6.3` there would be taken instead of the corrected build. `series` in `app.yml` accepts no suffix, so
  StackHull would not know such a tag as a version.

## Publish

Do this before the release of StackHull that names the number, or Mycelium can't be installed or redeployed with it.

1. Merge the change into `dev`. The pull request has built both architectures and checked the date.
2. Run the workflow **Mycelium image** on `dev`. It builds and checks again, publishes the number and attests it.
3. The first time only: make the package public (its page, Package settings, Change visibility).
4. Check it without being signed in to ghcr.io, with the number in place of `NUMBER`:
   `docker buildx imagetools inspect ghcr.io/automationnexus/stackhull-mycelium:NUMBER` must list `linux/amd64` and `linux/arm64`,
   and `gh attestation verify oci://ghcr.io/automationnexus/stackhull-mycelium:NUMBER --repo AutomationNexus/StackHull
   --signer-workflow AutomationNexus/StackHull/.github/workflows/mycelium-image.yml --source-ref refs/heads/dev` must pass.

The tags that end in `-amd64`, `-arm64` and `-candidate` are steps of the workflow; StackHull ignores them.

## Back to Mycelium's own image

When a Mycelium release gives files a valid date, point `app.yml` at `ghcr.io/corveck79/mycelium` with that release (it must be
above 0.6.3) and delete this directory, its workflow and the entry in `.claude/hooks/upstream-waits.json`. Leave the published
packages: installs use them until they are redeployed.
