# Deployment

## systemd (recommended)

[`deploy/jellyfin-fuse@.service`](../deploy/jellyfin-fuse@.service) is a template unit: the
instance name is the local user that runs the mount, and it reads
`/home/<user>/.config/jellyfin-fuse/config.ini`.

```bash
echo user_allow_other | sudo tee -a /etc/fuse.conf    # needed for allow_other = yes
sudo mkdir -p /mnt/jellyfin && sudo chown alice: /mnt/jellyfin
sudo cp deploy/jellyfin-fuse@.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now jellyfin-fuse@alice
```

- If the mount point is not `/mnt/jellyfin`, run `sudo systemctl edit jellyfin-fuse@alice`
  and add `Environment=MOUNTPOINT=/your/path` under `[Service]` (it is used to clean up stale
  mounts), and set the same path in `config.ini`.
- If you installed jellyfin-fuse somewhere other than `~/.local/bin` (pipx default), change
  `ExecStart=` with `systemctl edit --full`.
- `Before=plexmediaserver.service` makes Plex start after the mount, so it never sees an
  empty folder at boot.
- `MemoryMax=768M` caps memory; the default cache uses 128 MiB plus the catalog (about
  80 MB for a 20 000-file library).
- No `NoNewPrivileges=`: mounting as a normal user needs the setuid helper `fusermount3`.

Day to day:

```bash
systemctl status jellyfin-fuse@alice
journalctl -u jellyfin-fuse@alice -f
sudo systemctl reload jellyfin-fuse@alice     # re-read the catalog now (SIGHUP)
sudo systemctl restart jellyfin-fuse@alice    # full restart
```

Every 10 minutes with activity, the log shows how much was downloaded.

## Removing it

```bash
sudo systemctl disable --now jellyfin-fuse@alice
sudo rm /etc/systemd/system/jellyfin-fuse@.service
pipx uninstall jellyfin-fuse
```

Revoke the token in the Jellyfin web (Dashboard > Devices) if you used Quick Connect.

## Troubleshooting

| Symptom | What to do |
|---|---|
| `Transport endpoint is not connected` | The process died with the mount still attached: `fusermount3 -uz /mnt/jellyfin`, then start again. |
| `fusermount3: option allow_other only allowed if 'user_allow_other' is set` | Add `user_allow_other` to `/etc/fuse.conf`, or set `allow_other = no`. |
| `authentication failed: token rejected` | The device was removed on the server: run `--login` again. |
| `unknown libraries: ...` | Names must match `--libraries` output exactly. |
| Files missing | Run `--list`; check `[paths]`, `libraries` and `item_types`, and the `no_file`, `unmapped` and `skipped` counters in the log. |
| Slow playback | Check the link to the server; raise `readahead_chunks`, or `chunk_mb` for high-latency links. |
