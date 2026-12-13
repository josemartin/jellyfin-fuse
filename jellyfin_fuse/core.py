"""Jellyfin client, file tree and chunk cache. No FUSE here, so it can be tested anywhere."""

import collections
import concurrent.futures
import ctypes
import ctypes.util
import logging
import posixpath
import re
import threading
import time

import requests

from . import __version__

log = logging.getLogger("jellyfin_fuse")

CLIENT = "jellyfin-fuse"
VERSION = __version__
DEFAULT_ITEM_TYPES = ("Movie", "Episode")
SUB_EXT = {"subrip": "srt", "srt": "srt", "ass": "ass", "ssa": "ssa", "webvtt": "vtt", "vtt": "vtt",
           # Jellyfin returns MicroDVD as it is when asked for .srt: keep the original name.
           "microdvd": "srt"}
# Everything is published as Jellyfin serves it, never converted. Not served: formats that
# Jellyfin cannot return as they are, such as SAMI (.smi, it converts them) and DVD image
# subtitles (.idx/.sub, it returns garbage).


def release_memory():
    """Ask glibc to return freed heap memory to the OS (no-op elsewhere).

    Building the tree allocates and frees a lot of small objects; without this the process
    keeps that memory for good.
    """
    try:
        libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6")
        libc.malloc_trim(0)
    except (OSError, AttributeError):
        pass


class AuthError(Exception):
    pass


class Jellyfin:
    """Minimal Jellyfin API client. Secrets only travel in headers, never in URLs or logs.

    Three ways to authenticate, tried in this order:

    - ``api_key``: an API key created by an administrator (Dashboard > API Keys). It is not
      tied to a user and sees every library.
    - ``username`` + ``password``: a local Jellyfin user. Logs in again by itself when the
      session is revoked.
    - ``token``: an access token saved by :meth:`quick_connect`. Works for users who sign in
      through SSO and have no Jellyfin password.
    """

    def __init__(self, url, device_id, username=None, password=None, token=None, api_key=None,
                 timeout=30):
        self.url = url.rstrip("/")
        self.username = username
        self.password = password
        self.api_key = api_key
        self.device_id = device_id
        self.timeout = timeout
        self.token = api_key or token
        self.user_id = None
        self._authenticated = False
        self._local = threading.local()
        self._auth_lock = threading.Lock()

    def _session(self):
        s = getattr(self._local, "s", None)
        if s is None:
            s = self._local.s = requests.Session()
            adapter = requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=8)
            s.mount("https://", adapter)
            s.mount("http://", adapter)
        return s

    def _auth_header(self, token=True):
        h = (f'MediaBrowser Client="{CLIENT}", Device="{CLIENT}", '
             f'DeviceId="{self.device_id}", Version="{VERSION}"')
        if token and self.token:
            h += f', Token="{self.token}"'
        return {"Authorization": h}

    def _post(self, path, body):
        return self._session().post(self.url + path, json=body, timeout=self.timeout,
                                    headers={**self._auth_header(token=False),
                                             "Content-Type": "application/json"})

    def login(self):
        """Check the API key, log in with the password, or check the saved token."""
        with self._auth_lock:
            if self.api_key:
                r = self._session().get(self.url + "/System/Info", headers=self._auth_header(),
                                        timeout=self.timeout)
                if r.status_code in (401, 403):
                    raise AuthError(f"API key rejected: HTTP {r.status_code}")
                r.raise_for_status()
                self._authenticated = True
                log.info("API key valid for server %s", r.json().get("ServerName"))
                return
            if self.password is not None:
                r = self._post("/Users/AuthenticateByName",
                               {"Username": self.username, "Pw": self.password})
                if r.status_code != 200:
                    raise AuthError(f"password login failed: HTTP {r.status_code}")
                data = r.json()
                self.token, self.user_id = data["AccessToken"], data["User"]["Id"]
                self._authenticated = True
                log.info("logged in with password as %s", data["User"].get("Name"))
                return
            if not self.token:
                raise AuthError("no credentials: run with --login first (Quick Connect), "
                                "or configure a password or an API key")
            r = self._session().get(self.url + "/Users/Me", headers=self._auth_header(),
                                    timeout=self.timeout)
            if r.status_code == 401:
                raise AuthError("token rejected (revoked or expired): run with --login again")
            r.raise_for_status()
            me = r.json()
            self.user_id = me["Id"]
            self._authenticated = True
            log.info("token valid for user %s", me.get("Name"))

    def quick_connect(self, show_code, timeout=600):
        """Get a token with Quick Connect: show_code(code) is called, the user approves it
        in the web (user menu > Quick Connect). Returns (token, user name)."""
        r = self._post("/QuickConnect/Initiate", None)
        if r.status_code != 200:
            raise AuthError(f"Quick Connect not available: HTTP {r.status_code}")
        qc = r.json()
        show_code(qc["Code"])
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(5)
            st = self._session().get(self.url + "/QuickConnect/Connect",
                                     params={"secret": qc["Secret"]}, timeout=self.timeout)
            st.raise_for_status()
            if st.json().get("Authenticated"):
                break
        else:
            raise AuthError("Quick Connect code not approved in time")
        r = self._post("/Users/AuthenticateWithQuickConnect", {"Secret": qc["Secret"]})
        if r.status_code != 200:
            raise AuthError(f"Quick Connect login failed: HTTP {r.status_code}")
        data = r.json()
        self.token, self.user_id = data["AccessToken"], data["User"]["Id"]
        self._authenticated = True
        return self.token, data["User"].get("Name")

    def request(self, path, params=None, headers=None, stream=False):
        if not self._authenticated:
            self.login()
        for attempt in range(3):
            try:
                r = self._session().get(self.url + path, params=params, stream=stream,
                                        headers={**self._auth_header(), **(headers or {})},
                                        timeout=self.timeout)
            except requests.RequestException as e:
                if attempt == 2:
                    raise
                log.warning("GET %s failed (%s), retrying", path.split("?")[0], e.__class__.__name__)
                time.sleep(1 + attempt * 2)
                continue
            if r.status_code == 401 and attempt == 0:
                log.info("token rejected, logging in again")
                self.login()   # with a saved token, raises AuthError if it was revoked
                continue
            if r.status_code >= 500 and attempt < 2:
                time.sleep(1 + attempt * 2)
                continue
            r.raise_for_status()
            return r
        raise RuntimeError("unreachable")

    def libraries(self):
        """Libraries visible to this client, as {name: id}."""
        if not self._authenticated:
            self.login()
        if self.user_id is None:        # API key: every library on the server
            data = self.request("/Library/MediaFolders").json()
        else:
            try:
                data = self.request("/UserViews", params={"userId": self.user_id}).json()
            except requests.HTTPError as e:   # servers older than 10.9
                if e.response is None or e.response.status_code != 404:
                    raise
                data = self.request(f"/Users/{self.user_id}/Views").json()
        return {it["Name"]: it["Id"] for it in data.get("Items", [])}

    def items(self, page=500, item_types=DEFAULT_ITEM_TYPES, parent_ids=None):
        """Items of the given types, with their file paths and media sources.

        ``parent_ids`` limits the listing to those libraries; None lists everything.
        """
        for parent in parent_ids or [None]:
            start = 0
            while True:
                if not self._authenticated:
                    self.login()
                params = {
                    "Recursive": "true", "IncludeItemTypes": ",".join(item_types),
                    "Fields": "Path,MediaSources,DateCreated", "EnableImages": "false",
                    "EnableUserData": "false", "SortBy": "SortName", "StartIndex": start,
                    "Limit": page,
                }
                if self.user_id is not None:
                    params["userId"] = self.user_id
                if parent is not None:
                    params["ParentId"] = parent
                data = self.request("/Items", params=params).json()
                batch = data.get("Items", [])
                yield from batch
                start += len(batch)
                if not batch or start >= data.get("TotalRecordCount", 0):
                    break

    def read_range(self, item_id, source_id, start, end, audio=False):
        """Bytes [start, end] of the original file, with an HTTP Range request."""
        kind = "Audio" if audio else "Videos"
        r = self.request(f"/{kind}/{item_id}/stream",
                         params={"static": "true", "mediaSourceId": source_id},
                         headers={"Range": f"bytes={start}-{end}"})
        if r.status_code == 200 and start != 0:
            raise OSError("server ignored the Range header")
        return r.content[: end - start + 1]

    def subtitle(self, item_id, source_id, index, ext):
        return self.request(f"/Videos/{item_id}/{source_id}/Subtitles/{index}/Stream.{ext}").content


class Node:
    __slots__ = ("inode", "name", "parent", "children", "size", "mtime", "item_id", "source_id",
                 "sub_index", "sub_ext", "data", "audio")

    def __init__(self, inode, name, parent):
        self.inode = inode
        self.name = name
        self.parent = parent
        self.children = None   # dict name -> Node for directories, None for files
        self.size = 0
        self.mtime = 0.0
        self.item_id = self.source_id = None
        self.sub_index = self.sub_ext = None
        self.data = None       # subtitle bytes, fetched on first use
        self.audio = False     # served from /Audio instead of /Videos

    @property
    def is_dir(self):
        return self.children is not None


def parse_time(s):
    if not s:
        return 0.0
    try:
        return time.mktime(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
    except ValueError:
        return 0.0


class Tree:
    """Directory tree built from Jellyfin file paths, mapped by prefix to local folders.

    Inodes are kept stable across rebuilds, keyed by local path.
    """

    ROOT = 1

    def __init__(self, path_map, other_dir="other", subtitles=True, rewrites=None):
        # longest prefix first
        self.path_map = sorted(((p.rstrip("/"), d.strip("/")) for p, d in path_map.items()),
                               key=lambda x: -len(x[0]))
        self.other_dir = other_dir
        self.subtitles = subtitles
        # (regex, replacement) applied in order to each remote path, before the prefix map
        self.rewrites = [(re.compile(k), v) for k, v in (rewrites or {}).items()]
        self._inodes = {"": self.ROOT}
        self._next = self.ROOT + 1
        self.root, self.nodes = self._reset()
        self.total_size = 0

    def _inode(self, path):
        ino = self._inodes.get(path)
        if ino is None:
            ino = self._inodes[path] = self._next
            self._next += 1
        return ino

    def _reset(self):
        root = Node(self.ROOT, "", None)
        root.children = {}
        root.mtime = time.time()
        return root, {self.ROOT: root}

    def local_path(self, remote):
        # rewrites work on the remote path, so a rule can target one server folder only
        remote = posixpath.normpath(remote)
        for rx, repl in self.rewrites:
            remote = rx.sub(repl, remote)
        return self._mapped(remote)

    def _mapped(self, remote):
        remote = posixpath.normpath(remote)
        for prefix, target in self.path_map:
            if remote == prefix or remote.startswith(prefix + "/"):
                rest = remote[len(prefix):].lstrip("/")
                return posixpath.join(target, rest) if target else rest
        if self.other_dir is None:
            return None
        return posixpath.join(self.other_dir, remote.lstrip("/"))

    def build(self, items):
        root, nodes = self._reset()
        stats = collections.Counter()
        total = 0

        def ensure_dir(path):
            node = root
            cur = ""
            for part in path.split("/") if path else []:
                cur = posixpath.join(cur, part) if cur else part
                child = node.children.get(part)
                if child is None:
                    child = Node(self._inode(cur), part, node)
                    child.children = {}
                    nodes[child.inode] = child
                    node.children[part] = child
                elif not child.is_dir:
                    return None
                node = child
            return node

        def add_file(path, mtime):
            d = ensure_dir(posixpath.dirname(path))
            name = posixpath.basename(path)
            if d is None or not name or name in d.children:
                stats["skipped"] += 1
                return None
            n = Node(self._inode(path), name, d)
            n.mtime = mtime
            d.children[name] = n
            nodes[n.inode] = n
            if mtime > d.mtime:
                d.mtime = mtime
            return n

        def add_sub(sp, mtime, it, ms, st, ext):
            s = add_file(sp, mtime)
            if s is None:
                return None
            s.size = None  # unknown until fetched
            s.item_id, s.source_id = it["Id"], ms["Id"]
            s.sub_index, s.sub_ext = st["Index"], ext
            stats["subtitles"] += 1
            return s

        for it in items:
            mtime = parse_time(it.get("DateCreated"))
            for ms in it.get("MediaSources") or []:
                if ms.get("Protocol") != "File" or not ms.get("Path") or not ms.get("Size"):
                    stats["no_file"] += 1
                    continue
                path = self.local_path(ms["Path"])
                if not path:
                    stats["unmapped"] += 1
                    continue
                n = add_file(path, mtime)
                if n is None:
                    continue
                n.size = int(ms["Size"])
                n.item_id = it["Id"]
                n.source_id = ms["Id"]
                n.audio = it.get("MediaType") == "Audio"
                total += n.size
                stats["files"] += 1
                if not self.subtitles:
                    continue
                for st in ms.get("MediaStreams") or []:
                    if st.get("Type") != "Subtitle" or not st.get("IsExternal") or not st.get("Path"):
                        continue
                    codec = (st.get("Codec") or "").lower()
                    sp = self.local_path(st["Path"])
                    if not sp or posixpath.dirname(sp) != posixpath.dirname(path):
                        continue
                    if codec in SUB_EXT:
                        add_sub(sp, mtime, it, ms, st, SUB_EXT[codec])
                    else:
                        stats["subtitles_skipped"] += 1
        self.root, self.nodes, self.total_size = root, nodes, total
        return stats

    def lookup_path(self, path):
        node = self.root
        for part in [p for p in path.split("/") if p]:
            if not node.is_dir or part not in node.children:
                return None
            node = node.children[part]
        return node


class ChunkCache:
    """LRU of fixed-size chunks of remote files, with read-ahead. Thread-safe, blocking API.

    Read-ahead only starts once a file is being read sequentially for seq_threshold bytes
    (playback or a copy). Scanners that read a header and a few scattered blocks only
    fetch the chunks they touch.
    """

    def __init__(self, fetch, chunk_size=1 << 20, max_bytes=128 << 20, readahead=16,
                 seq_threshold=4 << 20, workers=6):
        self.fetch = fetch          # fetch(node, start, end) -> bytes
        self.chunk = chunk_size
        self.max_chunks = max(4, max_bytes // chunk_size)
        self.readahead = readahead
        self.seq_threshold = seq_threshold
        self._lru = collections.OrderedDict()   # (source_id, idx) -> bytes
        self._pending = {}                       # (source_id, idx) -> Future
        self._runs = collections.OrderedDict()  # source_id -> (next offset, sequential bytes)
        self.fetched_bytes = 0
        self.fetches = 0
        self._lock = threading.Lock()
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers, thread_name_prefix="fetch")

    def _get_future(self, node, idx):
        key = (node.source_id, idx)
        with self._lock:
            data = self._lru.get(key)
            if data is not None:
                self._lru.move_to_end(key)
                f = concurrent.futures.Future()
                f.set_result(data)
                return f
            f = self._pending.get(key)
            if f is None:
                f = self._pending[key] = self._pool.submit(self._load, node, idx, key)
            return f

    def _load(self, node, idx, key):
        start = idx * self.chunk
        end = min(node.size, start + self.chunk) - 1
        try:
            data = self.fetch(node, start, end)
            if len(data) != end - start + 1:
                raise OSError(f"short read: {len(data)} of {end - start + 1} bytes")
            with self._lock:
                self.fetched_bytes += len(data)
                self.fetches += 1
                self._lru[key] = data
                while len(self._lru) > self.max_chunks:
                    self._lru.popitem(last=False)
            return data
        finally:
            with self._lock:
                self._pending.pop(key, None)

    def read(self, node, offset, size):
        if offset >= node.size or size <= 0:
            return b""
        size = min(size, node.size - offset)
        first, last = offset // self.chunk, (offset + size - 1) // self.chunk
        futures = [self._get_future(node, i) for i in range(first, last + 1)]
        with self._lock:
            # The kernel sends several reads at once, so they can arrive slightly out of
            # order: anything within 2 chunks of where the run ended counts as sequential.
            nxt, run = self._runs.pop(node.source_id, (None, 0))
            if nxt is not None and abs(offset - nxt) <= 2 * self.chunk:
                run, nxt = run + size, max(nxt, offset + size)
            else:
                run, nxt = size, offset + size
            self._runs[node.source_id] = (nxt, run)
            while len(self._runs) > 512:
                self._runs.popitem(last=False)
        if run >= self.seq_threshold and self.readahead:
            ahead = min(self.readahead, (run - self.seq_threshold) // self.chunk + 1)
            nchunks = (node.size + self.chunk - 1) // self.chunk
            for i in range(last + 1, min(last + 1 + ahead, nchunks)):
                self._get_future(node, i)
        buf = b"".join(f.result() for f in futures)
        start = offset - first * self.chunk
        return buf[start:start + size]

    def close(self):
        self._pool.shutdown(wait=False, cancel_futures=True)
