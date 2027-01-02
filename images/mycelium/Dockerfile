# Mycelium with corrections: valid file dates, bounded memory and whole answers in its share, no error page taken for a film, sizes asked for once, every episode its own file, a waiting series stays a series, no episode above 99 removed, and on request only the original language or a preferred one. README.md says why and how to publish it.

# The number StackHull publishes: Mycelium's version, then the build of this directory. A published number is never reused.
ARG IMAGE_VERSION=0.6.3.9

# The compiler Mycelium 0.6.3 was built with, on the Debian release (and so the glibc) of its image.
FROM rust:1.98-trixie@sha256:a8a5f0a1e5fe7dfe1d352591e4a1c7dd2c08fd70475cae872cf3458ba0df0546 AS build
# the commit of tag v0.6.3
ARG MYCELIUM_COMMIT=e05102f903e6119d16321bc1613044a1e3afe121
WORKDIR /src
RUN git init -q . \
    && git fetch -q --depth 1 https://github.com/corveck79/mycelium.git "$MYCELIUM_COMMIT" \
    && test "$(git rev-parse FETCH_HEAD)" = "$MYCELIUM_COMMIT" \
    && git checkout -q FETCH_HEAD
COPY fixed-date.patch read-ahead.patch full-read.patch size-check.patch remember-size.patch episode-file.patch wanted-series.patch long-series.patch language.patch cargo-lock.patch /patches/
RUN git apply --verbose /patches/fixed-date.patch /patches/read-ahead.patch /patches/full-read.patch /patches/size-check.patch /patches/remember-size.patch /patches/episode-file.patch /patches/wanted-series.patch /patches/long-series.patch /patches/language.patch /patches/cargo-lock.patch
RUN cd spore-smb && cargo test --release --locked && cargo build --release --locked

# only the corrected files: the publish job replaces this stage with the ones it checked (--build-context corrected=<folder>)
FROM scratch AS corrected
COPY --from=build /src/spore-smb/target/release/spore-smb /src/app.py /src/mp4_faststart.py /src/catbox.py /src/cleanup.py /src/db.py /src/monitor.py /src/processor.py /src/strm_generator.py /src/upgrader.py /src/config.py /src/language_rule.py /src/mediafusion.py /src/prowlarr.py /src/settings.py /src/torrentio.py /src/zilean.py /

# ghcr.io/corveck79/mycelium:0.6.3
FROM ghcr.io/corveck79/mycelium@sha256:2e3262e85fdba3d5c7ad537a6f47fbaf5c3930595c92439e93bcd64608a5c8de
ARG IMAGE_VERSION
LABEL org.opencontainers.image.title="mycelium for StackHull" \
      org.opencontainers.image.description="Mycelium with a corrected SMB share, size questions, choice of episodes, waiting series and a language rule" \
      org.opencontainers.image.version="${IMAGE_VERSION}" \
      org.opencontainers.image.source="https://github.com/AutomationNexus/StackHull" \
      org.opencontainers.image.licenses="MIT"
COPY --from=corrected --chmod=0755 /spore-smb /usr/local/bin/spore-smb
COPY --from=corrected --chmod=0755 /app.py /catbox.py /cleanup.py /db.py /monitor.py /processor.py /strm_generator.py /upgrader.py /config.py /language_rule.py /mediafusion.py /prowlarr.py /settings.py /torrentio.py /zilean.py /app/
COPY --from=corrected --chmod=0644 /mp4_faststart.py /app/mp4_faststart.py
