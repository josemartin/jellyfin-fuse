# Using it with Plex

jellyfin-fuse lets a local Plex Media Server use a remote Jellyfin server as its storage
backend: Plex sees ordinary files and does everything it normally does (matching, metadata,
direct play, transcoding). The only real difference from local disks is that reads travel
over the network, so this page is mostly about bandwidth trade-offs.

## Library setup

1. Mount with `allow_other = yes` (and `user_allow_other` in `/etc/fuse.conf`), so the `plex`
   user can read the mount.
2. Add a Plex library pointing to a folder under the mount, e.g. `/mnt/jellyfin/movies`.
3. If the server's folders already follow Plex naming, `[paths]` alone is enough. If you are
   replacing an older mount (SMB, sshfs) and want Plex to keep its matches and watch history,
   map the new mount to the **same local paths** the old one used, using `[paths]` and
   `[rewrite]`.

## Bandwidth trade-offs

A normal scan only reads file headers (a few MB per file), and jellyfin-fuse fetches just the
parts that are read. Some Plex features read entire files instead. They all work through the
mount; the question is whether you want to download the whole library once (and every new
file afterwards) to get them:

| Plex setting | What it reads | Consider |
|---|---|---|
| Generate video preview thumbnails | Whole file | Nice seek previews; costs a full download of each video. |
| Generate chapter thumbnails | Several points per file | Moderate cost. |
| Generate intro / credits video markers | Large parts of each episode | "Skip intro" buttons; costly on big TV libraries. |
| Analyze audio tracks for loudness | Whole audio track | Volume levelling; costly. |
| Extensive media analysis during maintenance | Whole file | Better bitrate info; costly. |

With a fast link to a server you trust to handle it, leaving them on is fine. On a slow or
metered link, or when the remote server belongs to someone else, turning them off for the
libraries on the mount keeps the load low. You can also leave them on and let the first pass
run overnight.

Playback streams at the speed of the link; jellyfin-fuse reads ahead during playback so short
hiccups do not stall it.

## Remote server availability

If the Jellyfin server is unreachable, files on the mount return I/O errors and the tree keeps
its last known content. With "Empty trash automatically after every scan" on, a scan during an
outage can remove items from Plex; turning it off for these libraries avoids that.

## Subtitles

External subtitles that Jellyfin can serve as they are (`.srt`, `.ass`, `.ssa`, `.vtt`, and
MicroDVD) appear next to the video with their original names, so Plex picks them up like local
sidecar files.
