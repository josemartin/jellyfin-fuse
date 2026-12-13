# Changelog

All notable changes are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Changed

- Lower memory use: the catalog is built page by page as it is downloaded instead of
  loading the whole listing first, and freed memory is returned to the OS after each
  (re)build.

## [0.1.0] - 2026-12-13

First public release.

### Added

- Read-only FUSE mount of a Jellyfin server's files, using the paths the server reports,
  with `[paths]` prefix mapping and `[rewrite]` regex rules.
- Chunked HTTP range reads of the original files, LRU cache in RAM and read-ahead that only
  starts on sequential reads.
- External subtitles (`.srt`, `.ass`, `.ssa`, `.vtt`, MicroDVD) next to their videos.
- Authentication with Quick Connect, username and password, or an administrator API key.
- `libraries` and `item_types` options, including audio items.
- `--login`, `--list`, `--libraries`, `--version`; `SIGHUP` re-reads the catalog.
- systemd template unit, documentation, unit tests and an end-to-end mount test.

[Unreleased]: https://github.com/josemartin/jellyfin-fuse/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/josemartin/jellyfin-fuse/releases/tag/v0.1.0
