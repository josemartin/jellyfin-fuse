# Using it with Plex

jellyfin-fuse was written to let a local Plex Media Server use the library of a remote
Jellyfin server. A few settings matter, because every byte Plex reads comes over the network.

## Library setup

1. Mount with `allow_other = yes` (and `user_allow_other` in `/etc/fuse.conf`), so the `plex`
   user can read the mount.
2. Add a Plex library pointing to a folder under the mount, e.g. `/mnt/jellyfin/movies`.
3. Keep the remote layout Plex-friendly: if the server's folders already follow Plex naming,
   `[paths]` alone is enough. If you are replacing an older mount (SMB, sshfs) and want Plex to
   keep its matches and watch history, map the new mount to the **same local paths** the old
   one used, using `[paths]` and `[rewrite]`.

## Settings that avoid downloading everything

In the library's **Advanced** settings, and in Settings > Library, turn off:

- Generate video preview thumbnails
- Generate chapter thumbnails
- Generate intro video markers / credits video markers
- Analyze audio tracks for loudness
- Perform extensive media analysis during maintenance

With those off, a scan reads only file headers (a few MB per file), and jellyfin-fuse's
read-ahead stays idle. Playback then streams at the speed of the link to the server.

Also consider turning off "Empty trash automatically after every scan": if the remote server
is briefly unavailable, the next scan would otherwise remove items from Plex.

## Subtitles

External subtitles that Jellyfin can serve as they are (`.srt`, `.ass`, `.ssa`, `.vtt`, and
MicroDVD) appear next to the video with their original names, so Plex picks them up like local
sidecar files.
