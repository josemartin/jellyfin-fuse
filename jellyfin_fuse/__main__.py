"""jellyfin-fuse: mount the files of a Jellyfin server as a read-only folder.

    jellyfin-fuse /path/to/config.ini            # mount (foreground)
    jellyfin-fuse /path/to/config.ini --login    # get a token with Quick Connect
    jellyfin-fuse /path/to/config.ini --list     # no mount: print the tree summary
    jellyfin-fuse /path/to/config.ini --libraries  # list the libraries you can see

``python3 -m jellyfin_fuse`` works the same way.
"""

import argparse
import configparser
import logging
import os
import signal
import socket
import sys
import time

from . import __version__
from .core import DEFAULT_ITEM_TYPES, AuthError, ChunkCache, Jellyfin, Tree, release_memory

log = logging.getLogger("jellyfin_fuse")


def _split(value):
    return [x.strip() for x in value.split(",") if x.strip()] if value else []


def _read_secret(env, path):
    """A secret from an environment variable, or else from a private file."""
    value = os.environ.get(env)
    if value is None and path:
        path = os.path.expanduser(path)
        if os.path.exists(path):
            _check_private(path)
            with open(path, encoding="utf-8") as f:
                value = f.read().strip()
    return value or None


def load_config(path):
    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str  # keep the case of path prefixes
    if not cp.read(path):
        sys.exit(f"cannot read {path}")
    j, m = cp["jellyfin"], cp["mount"]
    username = j.get("username")
    password = _read_secret("JELLYFIN_PASSWORD", j.get("password_file"))
    if password is not None and not username:
        sys.exit("a password is set but [jellyfin] username is missing")
    token_file = os.path.expanduser(j.get("token_file", "~/.config/jellyfin-fuse/token"))
    return {
        "url": j["url"],
        "username": username,
        "token_file": token_file,
        "password": password,
        "api_key": _read_secret("JELLYFIN_API_KEY", j.get("api_key_file")),
        "device_id": j.get("device_id", f"jellyfin-fuse-{socket.gethostname()}"),
        "libraries": _split(j.get("libraries")),
        "item_types": _split(j.get("item_types")) or list(DEFAULT_ITEM_TYPES),
        "mountpoint": os.path.expanduser(m["mountpoint"]),
        "refresh_minutes": m.getfloat("refresh_minutes", 1440),
        "chunk_mb": m.getint("chunk_mb", 1),
        "cache_mb": m.getint("cache_mb", 128),
        "readahead_chunks": m.getint("readahead_chunks", 16),
        "sequential_mb": m.getint("sequential_mb", 4),
        "subtitles": m.getboolean("subtitles", True),
        "other_dir": m.get("other_dir", "other") or None,
        "allow_other": m.getboolean("allow_other", True),
        "paths": dict(cp["paths"]) if cp.has_section("paths") else {},
        "rewrites": dict(cp["rewrite"]) if cp.has_section("rewrite") else {},
    }


def _check_private(path):
    if os.stat(path).st_mode & 0o077:
        sys.exit(f"{path} must not be readable by group or others (chmod 600)")


def read_token(path):
    if not os.path.exists(path):
        return None
    _check_private(path)
    with open(path, encoding="utf-8") as f:
        return f.read().strip() or None


def write_token(path, token):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(token)
    os.replace(path + ".new", path)


def library_ids(client, names):
    """Map library names from the config to ids; unknown names are an error."""
    if not names:
        return None
    available = client.libraries()
    missing = [n for n in names if n not in available]
    if missing:
        sys.exit(f"unknown libraries: {', '.join(missing)} "
                 f"(available: {', '.join(sorted(available)) or 'none'})")
    return [available[n] for n in names]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="jellyfin-fuse",
                                 description="Mount the files of a Jellyfin server as a "
                                             "read-only folder.")
    ap.add_argument("config", help="path to config.ini")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--login", action="store_true",
                      help="get a token with Quick Connect and save it in token_file")
    mode.add_argument("--list", action="store_true",
                      help="build the tree, print a summary and exit")
    mode.add_argument("--libraries", action="store_true",
                      help="print the libraries this user can see and exit")
    ap.add_argument("--debug", action="store_true", help="verbose logging")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("urllib3").setLevel(logging.WARNING)

    cfg = load_config(args.config)
    client = Jellyfin(cfg["url"], cfg["device_id"], username=cfg["username"],
                      password=cfg["password"], api_key=cfg["api_key"],
                      token=read_token(cfg["token_file"]))
    try:
        return _run(args, cfg, client)
    except AuthError as e:
        sys.exit(f"authentication failed: {e}")


def _run(args, cfg, client):
    if args.login:
        def show(code):
            print(f"Quick Connect code: {code}", flush=True)
            print("Approve it in the Jellyfin web: user menu > Quick Connect. "
                  "Waiting up to 10 minutes...", flush=True)
        token, name = client.quick_connect(show)
        write_token(cfg["token_file"], token)
        print(f"OK: token for user {name} saved in {cfg['token_file']}")
        return
    if args.libraries:
        for name in sorted(client.libraries()):
            print(name)
        return

    tree = Tree(cfg["paths"], other_dir=cfg["other_dir"], subtitles=cfg["subtitles"],
                rewrites=cfg["rewrites"])
    t0 = time.monotonic()
    client.login()
    parents = library_ids(client, cfg["libraries"])

    def rebuild():
        # Consume the paged listing as it arrives, so only one page of JSON is in memory at a
        # time, then hand the freed memory back to the OS.
        stats = tree.build(client.items(item_types=cfg["item_types"], parent_ids=parents))
        release_memory()
        return stats

    stats = rebuild()
    log.info("tree built in %.0fs: %s, %.1f TB", time.monotonic() - t0, dict(stats),
             tree.total_size / 1e12)

    if args.list:
        for name, child in sorted(tree.root.children.items()):
            n = sum(1 for x in tree.nodes.values() if not x.is_dir and _under(x, child))
            print(f"{name}/  {n} files")
        return

    import pyfuse3
    import trio

    from .fs import JellyfinFS, refresher

    cache = ChunkCache(lambda n, s, e: client.read_range(n.item_id, n.source_id, s, e, n.audio),
                       chunk_size=cfg["chunk_mb"] << 20, max_bytes=cfg["cache_mb"] << 20,
                       readahead=cfg["readahead_chunks"], seq_threshold=cfg["sequential_mb"] << 20)
    ops = JellyfinFS(client, tree, cache, os.getuid(), os.getgid())
    options = set(pyfuse3.default_options)
    options |= {"fsname=jellyfin", "subtype=jellyfin", "ro", "default_permissions"}
    if cfg["allow_other"]:
        options.add("allow_other")
    pyfuse3.init(ops, cfg["mountpoint"], options)

    async def run():
        send, receive = trio.open_memory_channel(1)
        async with trio.open_nursery() as nursery:
            nursery.start_soon(refresher, rebuild, cfg["refresh_minutes"], receive)
            nursery.start_soon(log_stats, cache, ops)
            with trio.open_signal_receiver(signal.SIGTERM, signal.SIGINT, signal.SIGHUP) as sigs:
                nursery.start_soon(_handle_signals, sigs, send)
                await pyfuse3.main()
            nursery.cancel_scope.cancel()

    log.info("mounted on %s", cfg["mountpoint"])
    try:
        trio.run(run)
    finally:
        pyfuse3.close(unmount=True)
        cache.close()
        log.info("unmounted")


async def log_stats(cache, ops, minutes=10):
    """Log how much was downloaded, every few minutes when something changed."""
    import trio
    last = (0, 0)
    while True:
        await trio.sleep(minutes * 60)
        now = (cache.fetches, cache.fetched_bytes)
        if now != last:
            log.info("last %d min: %d chunks, %.0f MB downloaded; %d opens; total %.1f GB",
                     minutes, now[0] - last[0], (now[1] - last[1]) / 1e6,
                     ops.opens - ops.last_opens, now[1] / 1e9)
            ops.last_opens = ops.opens
            last = now


async def _handle_signals(signals, refresh):
    """SIGHUP re-reads the catalog; SIGTERM and SIGINT unmount."""
    import pyfuse3
    import trio
    async for sig in signals:
        if sig == signal.SIGHUP:
            try:
                refresh.send_nowait(None)
            except trio.WouldBlock:
                pass   # a refresh is already queued
            continue
        log.info("signal %s, unmounting", sig)
        pyfuse3.terminate()
        return


def _under(node, top):
    while node is not None:
        if node is top:
            return True
        node = node.parent
    return False


if __name__ == "__main__":
    main()
