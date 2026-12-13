# jellyfin-fuse

[![CI](https://github.com/josemartin/jellyfin-fuse/actions/workflows/ci.yml/badge.svg)](https://github.com/josemartin/jellyfin-fuse/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**Use a Jellyfin server as the backend of your Plex.** jellyfin-fuse mounts the files of a
remote Jellyfin server as a read-only local folder, so a local Plex Media Server (or anything
else that reads files) can add them to its libraries, scan and play them, without copying
anything. All you need is a Jellyfin account on that server: no SMB, NFS or SSH access.

Typical uses: watch a friend's or family member's Jellyfin library from your own Plex, keep
using Plex as your front end while the media lives behind someone else's Jellyfin, or give
any file-based tool (media players, `ffprobe`, backup or sync tools) read access to a
Jellyfin library.

```
/mnt/jellyfin/
├── movies/
│   └── Example Movie (2024)/Example Movie (2024).mkv
└── shows/
    └── Example Show/Season 1/
        ├── Example Show.S01E01.mkv
        └── Example Show.S01E01.en.srt
```

## Features

- **Real server paths.** Folders and file names are the ones Jellyfin reports for each file,
  so Plex matches them exactly like local files. Remote prefixes are mapped to local folders,
  and optional regex rules can rename parts of the path.
- **Original files, no transcoding.** Reads use `/Videos/{id}/stream?static=true` with HTTP
  `Range` requests, in chunks, with an LRU cache in RAM.
- **Scan-friendly read-ahead.** Read-ahead starts only after a few MB of sequential reads
  (playback, copies). A library scan that reads headers only downloads what it touches.
- **External subtitles** (`.srt`, `.ass`, `.ssa`, `.vtt`) appear next to their video, exactly
  as Jellyfin serves them.
- **Strictly read-only.** `ro` mount, files `0444`, any write returns `EROFS`.
- **Three ways to log in:** Quick Connect (works for SSO users without a Jellyfin password),
  username and password, or an administrator API key. Secrets only travel in the
  `Authorization` header, never in URLs or logs. See [docs/authentication.md](docs/authentication.md).
- **Library and type filters.** Publish only some libraries, and choose item types (movies,
  episodes, music videos, home videos, audio).
- **Resilient catalog.** Re-read every `refresh_minutes` or on `SIGHUP`; a failed refresh
  keeps the previous tree, and inode numbers stay stable across refreshes.

## Requirements

- Linux with FUSE 3 (`fuse3`)
- Python 3.10+
- A Jellyfin server (10.8 or newer) and an account on it. For Quick Connect, it must be
  enabled on the server (Dashboard > General > Quick Connect).

## Install

On Debian or Ubuntu the FUSE bindings come from the distribution:

```bash
sudo apt install fuse3 python3-pyfuse3 python3-trio python3-requests pipx
pipx install --system-site-packages git+https://github.com/josemartin/jellyfin-fuse
jellyfin-fuse --version
```

Elsewhere, `pip install git+https://github.com/josemartin/jellyfin-fuse` builds `pyfuse3`,
which needs `libfuse3-dev`, `pkg-config` and a C compiler.

## Quick start

```bash
mkdir -p ~/.config/jellyfin-fuse
curl -o ~/.config/jellyfin-fuse/config.ini \
  https://raw.githubusercontent.com/josemartin/jellyfin-fuse/main/deploy/config.example.ini
chmod 600 ~/.config/jellyfin-fuse/config.ini
$EDITOR ~/.config/jellyfin-fuse/config.ini           # set url, mountpoint and [paths]

jellyfin-fuse ~/.config/jellyfin-fuse/config.ini --login      # Quick Connect, once
jellyfin-fuse ~/.config/jellyfin-fuse/config.ini --libraries  # what you can see
jellyfin-fuse ~/.config/jellyfin-fuse/config.ini --list       # tree summary, no mount
jellyfin-fuse ~/.config/jellyfin-fuse/config.ini              # mount; Ctrl+C unmounts
```

To find the right `[paths]` prefixes, run `--list` first: anything outside `[paths]` shows up
under `other/` with its full remote path.

## Run as a service

```bash
echo user_allow_other | sudo tee -a /etc/fuse.conf     # if allow_other = yes (default)
sudo mkdir -p /mnt/jellyfin && sudo chown "$USER": /mnt/jellyfin
sudo cp deploy/jellyfin-fuse@.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now "jellyfin-fuse@$USER"
journalctl -u "jellyfin-fuse@$USER" -f
```

`sudo systemctl reload jellyfin-fuse@$USER` re-reads the catalog without unmounting. If a mount
is left stuck, `fusermount3 -uz /mnt/jellyfin` releases it. More in [docs/deployment.md](docs/deployment.md).

## Using it with Plex

Point a Plex library at a folder of the mount and Plex treats the remote files like local
ones: matching, metadata, direct play and transcoding all work as usual. The one thing to
keep in mind is that every byte Plex reads travels over the network from the Jellyfin
server, so Plex features that read whole files (video preview thumbnails, chapter
thumbnails, intro and credits detection, loudness analysis) download the whole library once.
Leave them on if the link and the remote server can take it, or turn them off for that
library to keep scans light. [docs/plex.md](docs/plex.md) explains the trade-offs.

## Documentation

- [Configuration reference](docs/configuration.md)
- [Authentication](docs/authentication.md)
- [Deployment](docs/deployment.md)
- [Using it with Plex](docs/plex.md)
- [How it works](docs/how-it-works.md)

## Limitations

- Read-only by design. Changes on the server show up after the next catalog refresh.
- Only items whose media source is a file on the server are published. Remote streams
  (`.strm`, HTTP sources) and live TV are skipped.
- Subtitles that Jellyfin cannot return as they are (SAMI `.smi`, VobSub `.idx`/`.sub`) are
  not published. Embedded subtitles stay inside the video file, as usual.
- Every byte read from the mount comes over the network from the Jellyfin server, so
  throughput depends on that link.

## Development

```bash
python3 -m venv --system-site-packages .venv && . .venv/bin/activate
pip install -e . ruff
ruff check .
python -m unittest discover -s tests -v
```

The tests run against a fake Jellyfin server. `tests/test_mount.py` also mounts the
filesystem for real, and is skipped when `/dev/fuse` is not usable. See
[CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE). This project is not affiliated with Jellyfin or Plex.
