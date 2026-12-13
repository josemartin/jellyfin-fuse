# How it works

```
Plex ──read()──> kernel FUSE ──> jellyfin-fuse ──HTTP Range──> Jellyfin server ──> file
```

## Catalog

At start-up, and every `refresh_minutes`, jellyfin-fuse asks Jellyfin for all items of the
configured types (`GET /Items?Recursive=true&Fields=Path,MediaSources,...`, 500 per page),
optionally once per configured library. For each media source that is a file on the server it
takes the server path, applies `[rewrite]` and `[paths]`, and adds the file to an in-memory
tree with its size and creation date. External subtitle streams that live in the same folder as
their video are added next to it.

Inode numbers are keyed by local path and kept across refreshes, so open files and the kernel
cache stay valid. If a refresh fails (server down, network error), the previous tree is kept.

## Reads

- Videos: `GET /Videos/{id}/stream?static=true&mediaSourceId=...` with `Range: bytes=a-b`.
  `static=true` makes Jellyfin send the original file, without transcoding. Audio items use
  `/Audio/{id}/stream` the same way.
- Every read is rounded to fixed-size chunks (`chunk_mb`). Chunks live in an LRU cache
  (`cache_mb`) shared by all files; concurrent reads of the same chunk share one request.
- Read-ahead: when a file has been read sequentially for `sequential_mb`, the next chunks are
  requested in the background, up to `readahead_chunks`. Reads within two chunks of the end of
  the current run still count as sequential, because the kernel issues several reads at once.
  Scanners that jump around never trigger read-ahead.
- Subtitles: downloaded whole the first time their folder is listed or the file is opened
  (FUSE needs the size up front), then kept in memory.

## Authentication and retries

Requests carry `Authorization: MediaBrowser Client="jellyfin-fuse", Device=..., DeviceId=...,
Version=..., Token=...`. Network errors and HTTP 5xx are retried twice with back-off. HTTP 401
triggers a new password login when a password is configured; with a saved token it stops with
an error, because a revoked token needs a new `--login`.

## Code layout

| File | Contents |
|---|---|
| `jellyfin_fuse/core.py` | Jellyfin API client, path tree, chunk cache. No FUSE, fully unit-tested. |
| `jellyfin_fuse/fs.py` | pyfuse3 operations (lookup, readdir, open, read) and the refresh task. |
| `jellyfin_fuse/__main__.py` | Configuration, command line, signal handling. |
