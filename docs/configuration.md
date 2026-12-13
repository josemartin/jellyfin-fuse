# Configuration reference

jellyfin-fuse reads one INI file, passed as the first argument. Start from
[`deploy/config.example.ini`](../deploy/config.example.ini) and keep it `chmod 600`.
Paths may start with `~`. Secrets never go in this file: see [authentication.md](authentication.md).

## `[jellyfin]`

| Option | Default | Meaning |
|---|---|---|
| `url` | (required) | Base URL of the server, e.g. `https://jellyfin.example.com` or `http://192.0.2.10:8096`. Include the base path if Jellyfin runs under one. |
| `token_file` | `~/.config/jellyfin-fuse/token` | Where `--login` saves the Quick Connect token, and where it is read from. |
| `username` | | Jellyfin user, for password login. |
| `password_file` | | File with the password (must be `chmod 600`). `JELLYFIN_PASSWORD` overrides it. |
| `api_key_file` | | File with an administrator API key (must be `chmod 600`). `JELLYFIN_API_KEY` overrides it. |
| `device_id` | `jellyfin-fuse-<hostname>` | Device id sent to Jellyfin. The session appears under this id in Dashboard > Devices. |
| `libraries` | all | Comma-separated library names to publish. `--libraries` prints the names you can use. |
| `item_types` | `Movie, Episode` | Comma-separated Jellyfin item types. Useful extras: `MusicVideo`, `Video` (home videos), `Audio`. |

## `[mount]`

| Option | Default | Meaning |
|---|---|---|
| `mountpoint` | (required) | Existing, empty folder to mount on. |
| `refresh_minutes` | `1440` | Minutes between catalog re-reads. `SIGHUP` re-reads it now. |
| `chunk_mb` | `1` | Size of each HTTP range request, in MiB. |
| `cache_mb` | `128` | RAM for the chunk cache, in MiB (shared by all open files). |
| `readahead_chunks` | `16` | Maximum chunks fetched ahead during sequential reads. `0` disables read-ahead. |
| `sequential_mb` | `4` | Read-ahead starts after this many MiB read in a row from one file. |
| `subtitles` | `yes` | Publish external subtitles next to their video. |
| `other_dir` | `other` | Folder for files whose remote path matches no `[paths]` prefix. Empty hides them. |
| `allow_other` | `yes` | Let other local users (e.g. `plex`) read the mount. Needs `user_allow_other` in `/etc/fuse.conf`. |

## `[paths]`

Each line maps a remote path prefix, exactly as Jellyfin reports it, to a folder under the
mount point. The longest matching prefix wins. Map a prefix to an empty value to put its
contents at the top of the mount.

```ini
[paths]
/data/movies = movies
/data/shows = shows
```

Remote paths are the ones you see in Jellyfin under a title's "Media info", or in the output
of `--list` under `other/`.

## `[rewrite]`

Optional regular expressions (Python syntax), applied in order to each remote path **before**
`[paths]`. Use them when the local layout must differ from the server, for example to keep the
paths an existing Plex library already knows.

```ini
[rewrite]
# "Season 1" -> "S01", only for /data/shows
^/data/shows/([^/]+)/Season (\d)/ = /data/shows/\1/S0\2/
```

Rules work on full remote paths, so anchor them (`^/data/shows/...`) to affect one folder only.
A rule that makes two files collide keeps the first one and counts the rest as `skipped` in
the log.

## Environment variables

| Variable | Meaning |
|---|---|
| `JELLYFIN_PASSWORD` | Password for `username`; takes precedence over `password_file`. |
| `JELLYFIN_API_KEY` | API key; takes precedence over `api_key_file`. |

## Command line

```
jellyfin-fuse CONFIG [--login | --list | --libraries] [--debug] [--version]
```

| Option | Meaning |
|---|---|
| (none) | Mount in the foreground until `SIGTERM` or `Ctrl+C`. |
| `--login` | Get a token with Quick Connect and save it in `token_file`. |
| `--list` | Build the tree, print the number of files per top-level folder, exit. |
| `--libraries` | Print the libraries the account can see, exit. |
| `--debug` | Verbose logging. |

Signals while mounted: `SIGHUP` re-reads the catalog, `SIGTERM` and `SIGINT` unmount and exit.
