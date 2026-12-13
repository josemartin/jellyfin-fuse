"""Read-only FUSE filesystem (pyfuse3) on top of core.Tree and core.ChunkCache."""

import errno
import logging
import os
import stat
import time

import pyfuse3
import trio

log = logging.getLogger("jellyfin_fuse")


class JellyfinFS(pyfuse3.Operations):
    def __init__(self, client, tree, cache, uid, gid, max_threads=8):
        super().__init__()
        self.client = client
        self.tree = tree
        self.cache = cache
        self.uid, self.gid = uid, gid
        self.limiter = trio.CapacityLimiter(max_threads)
        self._open = {}       # fh -> Node (kept even if a refresh drops the node)
        self._next_fh = 1
        self.opens = self.last_opens = 0

    # helpers

    def _node(self, inode):
        n = self.tree.nodes.get(inode)
        if n is None:
            raise pyfuse3.FUSEError(errno.ENOENT)
        return n

    async def _ensure_size(self, n):
        if n.size is None:
            try:
                n.data = await trio.to_thread.run_sync(
                    self.client.subtitle, n.item_id, n.source_id, n.sub_index, n.sub_ext,
                    limiter=self.limiter)
                n.size = len(n.data)
            except Exception as e:
                log.warning("subtitle %s: %s", n.name, e.__class__.__name__)
                n.data, n.size = b"", 0

    def _attr(self, n):
        a = pyfuse3.EntryAttributes()
        a.st_ino = n.inode
        if n.is_dir:
            a.st_mode = stat.S_IFDIR | 0o555
            a.st_nlink = 2
            a.st_size = 4096
        else:
            a.st_mode = stat.S_IFREG | 0o444
            a.st_nlink = 1
            a.st_size = n.size or 0
            a.st_blocks = (a.st_size + 511) // 512
        a.st_blksize = 1 << 20
        a.st_uid, a.st_gid = self.uid, self.gid
        ns = int(n.mtime * 1e9)
        a.st_atime_ns = a.st_mtime_ns = a.st_ctime_ns = ns
        a.attr_timeout = a.entry_timeout = 300
        return a

    # metadata

    async def getattr(self, inode, ctx=None):
        n = self._node(inode)
        await self._ensure_size(n)
        return self._attr(n)

    async def lookup(self, parent_inode, name, ctx=None):
        p = self._node(parent_inode)
        name = os.fsdecode(name)
        if name == ".":
            n = p
        elif name == "..":
            n = p.parent or p
        else:
            n = p.children.get(name) if p.is_dir else None
        if n is None:
            raise pyfuse3.FUSEError(errno.ENOENT)
        await self._ensure_size(n)
        return self._attr(n)

    async def opendir(self, inode, ctx):
        n = self._node(inode)
        if not n.is_dir:
            raise pyfuse3.FUSEError(errno.ENOTDIR)
        return inode

    async def readdir(self, fh, start_id, token):
        n = self._node(fh)
        entries = sorted(n.children.items())
        pending = [c for _, c in entries[start_id:] if c.size is None]
        if pending:
            async with trio.open_nursery() as nursery:
                for c in pending:
                    nursery.start_soon(self._ensure_size, c)
        for i in range(start_id, len(entries)):
            name, child = entries[i]
            if not pyfuse3.readdir_reply(token, os.fsencode(name), self._attr(child), i + 1):
                return

    async def releasedir(self, fh):
        pass

    async def statfs(self, ctx):
        s = pyfuse3.StatvfsData()
        s.f_bsize = s.f_frsize = 1 << 20
        s.f_blocks = (self.tree.total_size >> 20) + 1
        s.f_bfree = s.f_bavail = 0
        s.f_files = len(self.tree.nodes)
        s.f_ffree = s.f_favail = 0
        s.f_namemax = 255
        return s

    async def access(self, inode, mode, ctx):
        if mode & os.W_OK:
            raise pyfuse3.FUSEError(errno.EROFS)
        return True

    # data

    async def open(self, inode, flags, ctx):
        n = self._node(inode)
        if n.is_dir:
            raise pyfuse3.FUSEError(errno.EISDIR)
        if flags & os.O_ACCMODE != os.O_RDONLY:
            raise pyfuse3.FUSEError(errno.EROFS)
        await self._ensure_size(n)
        fh = self._next_fh
        self._next_fh += 1
        self.opens += 1
        self._open[fh] = n
        return pyfuse3.FileInfo(fh=fh, keep_cache=True)

    async def read(self, fh, off, size):
        n = self._open.get(fh)
        if n is None:
            raise pyfuse3.FUSEError(errno.EBADF)
        if n.data is not None:
            return n.data[off:off + size]
        try:
            return await trio.to_thread.run_sync(self.cache.read, n, off, size, limiter=self.limiter)
        except Exception as e:
            log.warning("read %s @%d: %s", n.name, off, e)
            raise pyfuse3.FUSEError(errno.EIO)

    async def release(self, fh):
        self._open.pop(fh, None)


async def refresher(rebuild, minutes, wakeup=None):
    """Call rebuild() (in a worker thread) every few minutes, or as soon as ``wakeup`` (a trio
    receive channel) gets a message (SIGHUP). Tree.build swaps the new tree in only when it is
    complete, so a failed refresh keeps the previous tree."""
    while True:
        with trio.move_on_after(minutes * 60):
            if wakeup is None:
                await trio.sleep_forever()
            else:
                await wakeup.receive()
                log.info("refresh requested")
        try:
            t0 = time.monotonic()
            stats = await trio.to_thread.run_sync(rebuild)
            log.info("refreshed in %.0fs: %s", time.monotonic() - t0, dict(stats))
        except Exception as e:
            log.warning("refresh failed, keeping previous tree: %s", e)
