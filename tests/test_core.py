"""Tests for core.py against a fake Jellyfin server. Run: python -m unittest discover -s tests"""

import http.server
import json
import os
import random
import re
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from jellyfin_fuse.core import AuthError, ChunkCache, Jellyfin, Tree  # noqa: E402

random.seed(1)
FILES = {
    "ms1": bytes(random.getrandbits(8) for _ in range(300_000)),
    "ms2": bytes(random.getrandbits(8) for _ in range(70_001)),
    "msa": bytes(random.getrandbits(8) for _ in range(12_345)),
}
SRT = b"1\n00:00:01,000 --> 00:00:02,000\nHello\n"
MOVIE = "/srv/media/movies/hd/Example Movie (2024).1080p.mkv"
SHOW = "/srv/media/shows/Example Show/Season 1"
API_KEY = "adminkey"

ITEMS = [
    {"Id": "m1", "Type": "Movie", "MediaType": "Video", "ParentLib": "lib-movies",
     "DateCreated": "2026-08-15T10:12:58.0000000Z", "MediaSources": [
         {"Id": "ms1", "Protocol": "File", "Size": len(FILES["ms1"]), "Path": MOVIE,
          "MediaStreams": []}]},
    {"Id": "e1", "Type": "Episode", "MediaType": "Video", "ParentLib": "lib-shows",
     "DateCreated": "2026-10-17T00:00:00Z", "MediaSources": [
         {"Id": "ms2", "Protocol": "File", "Size": len(FILES["ms2"]),
          "Path": f"{SHOW}/Example Show.S01E01.mkv",
          "MediaStreams": [
              {"Type": "Subtitle", "IsExternal": True, "Codec": "subrip", "Index": 2,
               "Path": f"{SHOW}/Example Show.S01E01.srt"},
              {"Type": "Subtitle", "IsExternal": False, "Codec": "subrip", "Index": 3},
              {"Type": "Subtitle", "IsExternal": True, "Codec": "sami", "Index": 4,
               "Path": f"{SHOW}/Example Show.S01E01.smi"},
              {"Type": "Subtitle", "IsExternal": True, "Codec": "sami", "Index": 5,
               "Path": f"{SHOW}/Example Show.S01E01.ko.smi"},
              {"Type": "Subtitle", "IsExternal": True, "Codec": "dvdsub", "Index": 6,
               "Path": f"{SHOW}/Example Show.S01E01.idx"}]}]},
    # same file listed twice (multi-episode file): must appear once
    {"Id": "e2", "Type": "Episode", "MediaType": "Video", "ParentLib": "lib-shows",
     "DateCreated": "2026-10-17T00:00:00Z", "MediaSources": [
         {"Id": "ms2b", "Protocol": "File", "Size": 10,
          "Path": f"{SHOW}/Example Show.S01E01.mkv", "MediaStreams": []}]},
    {"Id": "x1", "Type": "Movie", "MediaType": "Video", "ParentLib": "lib-movies",
     "MediaSources": [{"Id": "msx", "Protocol": "File", "Size": 5, "Path": "/elsewhere/a.mkv"}]},
    {"Id": "x2", "Type": "Movie", "MediaType": "Video", "ParentLib": "lib-movies",
     "MediaSources": [{"Id": "msy", "Protocol": "Http", "Size": 5, "Path": "http://x/y"}]},
    {"Id": "a1", "Type": "Audio", "MediaType": "Audio", "ParentLib": "lib-music",
     "MediaSources": [{"Id": "msa", "Protocol": "File", "Size": len(FILES["msa"]),
                       "Path": "/srv/media/music/Artist/Album/01 Song.flac"}]},
]
LIBRARIES = [{"Name": "Movies", "Id": "lib-movies"}, {"Name": "Shows", "Id": "lib-shows"},
             {"Name": "Music", "Id": "lib-music"}]

STATE = {"valid": {"tok1"}, "logins": 0, "ranges": 0, "paths": []}


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _token(self):
        m = re.search(r'Token="([^"]+)"', self.headers.get("Authorization", ""))
        return m and m.group(1)

    def _send(self, code, body=b"", ctype="application/json", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj):
        return self._send(200, json.dumps(obj).encode())

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n)) if n else None
        if self.path == "/QuickConnect/Initiate":
            return self._json({"Code": "123456", "Secret": "sec"})
        if self.path == "/Users/AuthenticateWithQuickConnect" and body == {"Secret": "sec"}:
            STATE["valid"].add("qctok")
            return self._json({"AccessToken": "qctok", "User": {"Id": "uid", "Name": "u"}})
        if self.path == "/Users/AuthenticateByName" and body == {"Username": "u", "Pw": "p"}:
            STATE["logins"] += 1
            tok = f"tok{STATE['logins']}"
            STATE["valid"].add(tok)
            return self._json({"AccessToken": tok, "User": {"Id": "uid"}})
        self._send(401)

    def do_GET(self):
        STATE["paths"].append(self.path)
        token = self._token()
        is_admin = token == API_KEY
        if token not in STATE["valid"] and not is_admin and not self.path.startswith("/QuickConnect/"):
            return self._send(401)
        path, _, qs = self.path.partition("?")
        q = dict(p.split("=", 1) for p in qs.split("&") if p)
        if path == "/Users/Me":
            return self._send(400) if is_admin else self._json({"Id": "uid", "Name": "u"})
        if path == "/System/Info":
            return self._json({"ServerName": "fake"})
        if path == "/QuickConnect/Connect":
            return self._json({"Authenticated": q.get("secret") == "sec"})
        if path == "/Library/MediaFolders":
            return self._json({"Items": LIBRARIES}) if is_admin else self._send(403)
        if path == "/UserViews" and q.get("userId") == "uid":
            return self._json({"Items": LIBRARIES[:2]})
        if path == "/Items":
            if not is_admin and q.get("userId") != "uid":
                return self._send(400)
            types = set(q["IncludeItemTypes"].split("%2C"))
            items = [i for i in ITEMS if i["Type"] in types]
            if "ParentId" in q:
                items = [i for i in items if i["ParentLib"] == q["ParentId"]]
            s, n = int(q["StartIndex"]), int(q["Limit"])
            return self._json({"Items": items[s:s + n], "TotalRecordCount": len(items)})
        m = re.fullmatch(r"/(Videos|Audio)/(\w+)/stream", path)
        if m:
            data = FILES[q["mediaSourceId"]]
            if (m.group(1) == "Audio") != (q["mediaSourceId"] == "msa"):
                return self._send(404)
            a, b = map(int, re.fullmatch(r"bytes=(\d+)-(\d+)", self.headers["Range"]).groups())
            b = min(b, len(data) - 1)
            STATE["ranges"] += 1
            return self._send(206, data[a:b + 1], "application/octet-stream",
                              {"Content-Range": f"bytes {a}-{b}/{len(data)}"})
        if re.fullmatch(r"/Videos/e1/ms2/Subtitles/2/Stream\.srt", path):
            return self._send(200, SRT, "text/plain")
        self._send(404)


PATHS = {"/srv/media/movies": "movies", "/srv/media/shows": "shows"}


class CoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def client(self):
        c = Jellyfin(self.url, "test", username="u", password="p")
        c.login()
        return c

    def tree(self, c, **kw):
        t = Tree(PATHS, **kw)
        stats = t.build(c.items(page=2))
        return t, stats

    def test_tree_layout(self):
        t, stats = self.tree(self.client())
        self.assertEqual(stats["files"], 3)      # movie, episode, unmapped -> other/
        self.assertEqual(stats["subtitles"], 1)            # only the .srt
        self.assertEqual(stats["subtitles_skipped"], 3)    # two .smi and the dvdsub: not raw
        self.assertIsNone(t.lookup_path("shows/Example Show/Season 1/Example Show.S01E01.ko.srt"))
        self.assertEqual(stats["skipped"], 1)      # duplicate video path
        self.assertEqual(stats["no_file"], 1)      # Http source
        movie = t.lookup_path("movies/hd/Example Movie (2024).1080p.mkv")
        self.assertEqual(movie.size, 300_000)
        self.assertEqual(movie.source_id, "ms1")
        ep = t.lookup_path("shows/Example Show/Season 1/Example Show.S01E01.mkv")
        self.assertEqual(ep.source_id, "ms2")
        sub = t.lookup_path("shows/Example Show/Season 1/Example Show.S01E01.srt")
        self.assertIsNone(sub.size)
        self.assertEqual((sub.sub_index, sub.sub_ext), (2, "srt"))
        self.assertIsNotNone(t.lookup_path("other/elsewhere/a.mkv"))
        self.assertEqual(sorted(t.root.children), ["movies", "other", "shows"])

    def test_rewrite_season_folders(self):
        c = self.client()
        t = Tree(PATHS, rewrites={r"^/srv/media/shows/([^/]+)/Season (\d+)/":
                                  r"/srv/media/shows/\1/S\2/"})
        t.build(c.items())
        self.assertIsNotNone(t.lookup_path("shows/Example Show/S1/Example Show.S01E01.mkv"))
        self.assertIsNotNone(t.lookup_path("shows/Example Show/S1/Example Show.S01E01.srt"))
        self.assertIsNone(t.lookup_path("shows/Example Show/Season 1"))
        self.assertIsNotNone(t.lookup_path("movies/hd/Example Movie (2024).1080p.mkv"))

    def test_no_other_dir(self):
        t, stats = self.tree(self.client(), other_dir=None)
        self.assertEqual(stats["unmapped"], 1)
        self.assertNotIn("other", t.root.children)

    def test_inodes_stable_across_rebuild(self):
        c = self.client()
        t, _ = self.tree(c)
        before = {n.inode for n in t.nodes.values()}
        ino = t.lookup_path("movies/hd/Example Movie (2024).1080p.mkv").inode
        t.build(c.items())
        self.assertEqual(t.lookup_path("movies/hd/Example Movie (2024).1080p.mkv").inode, ino)
        self.assertEqual({n.inode for n in t.nodes.values()}, before)

    def test_chunked_reads_match_file(self):
        c = self.client()
        t, _ = self.tree(c)
        node = t.lookup_path("movies/hd/Example Movie (2024).1080p.mkv")
        cache = ChunkCache(lambda n, s, e: c.read_range(n.item_id, n.source_id, s, e),
                           chunk_size=65536, max_bytes=65536 * 4, readahead=2)
        data = FILES["ms1"]
        for off, size in [(0, 10), (65530, 20), (299_990, 100), (300_000, 5), (0, 300_000),
                          (131072, 65536), (5, 0)]:
            self.assertEqual(cache.read(node, off, size), data[off:off + size], (off, size))
        for _ in range(200):
            off = random.randrange(0, len(data))
            size = random.randrange(1, 200_000)
            self.assertEqual(cache.read(node, off, size), data[off:off + size])
        cache.close()

    def test_cache_dedupes_fetches(self):
        c = self.client()
        t, _ = self.tree(c)
        node = t.lookup_path("movies/hd/Example Movie (2024).1080p.mkv")
        cache = ChunkCache(lambda n, s, e: c.read_range(n.item_id, n.source_id, s, e),
                           chunk_size=65536, max_bytes=1 << 20, readahead=0)
        r0 = STATE["ranges"]
        for _ in range(20):
            cache.read(node, 100, 1000)
        self.assertEqual(STATE["ranges"] - r0, 1)
        cache.close()

    def test_readahead_only_when_sequential(self):
        c = self.client()
        t, _ = self.tree(c)
        node = t.lookup_path("movies/hd/Example Movie (2024).1080p.mkv")   # 300 000 bytes
        cache = ChunkCache(lambda n, s, e: c.read_range(n.item_id, n.source_id, s, e),
                           chunk_size=10_000, max_bytes=1 << 20, readahead=5, seq_threshold=30_000)
        # scattered reads (header, tail, a seek): only the touched chunks
        for off in (0, 290_000, 150_000):
            cache.read(node, off, 1000)
        self.assertEqual(cache.fetches, 3)
        # sequential reads past the threshold start read-ahead, even slightly out of order
        offs = list(range(0, 50_000, 5_000))
        offs[3], offs[4] = offs[4], offs[3]
        for off in offs:
            cache.read(node, off, 5_000)
        for f in list(cache._pending.values()):
            f.result()
        self.assertGreaterEqual(cache.fetches, 3 + 4 + 3)   # touched chunks 1-4, then 5-7 ahead
        self.assertEqual(cache.read(node, 100_000, 5), FILES["ms1"][100_000:100_005])
        cache.close()

    def test_relogin_on_401(self):
        c = self.client()
        STATE["valid"].discard(c.token)
        n0 = STATE["logins"]
        self.assertEqual(c.subtitle("e1", "ms2", 2, "srt"), SRT)
        self.assertEqual(STATE["logins"], n0 + 1)

    def test_quick_connect_then_token_only(self):
        import jellyfin_fuse.core as core
        c = Jellyfin(self.url, "test")
        orig, core.time.sleep = core.time.sleep, lambda s: None
        try:
            codes = []
            tok, name = c.quick_connect(codes.append)
        finally:
            core.time.sleep = orig
        self.assertEqual((codes, tok, name), (["123456"], "qctok", "u"))
        c2 = Jellyfin(self.url, "test", token=tok)
        self.assertEqual(len(list(c2.items())), 5)   # movies and episodes only
        STATE["valid"].discard(tok)
        with self.assertRaises(AuthError):
            c2.subtitle("e1", "ms2", 2, "srt")

    def test_no_credentials(self):
        with self.assertRaises(AuthError):
            list(Jellyfin(self.url, "test").items())

    def test_api_key(self):
        c = Jellyfin(self.url, "test", api_key=API_KEY)
        STATE["paths"].clear()
        items = list(c.items())
        self.assertEqual(len(items), 5)
        self.assertIsNone(c.user_id)
        listed = [p for p in STATE["paths"] if p.startswith("/Items")]
        self.assertTrue(listed)
        self.assertFalse(any("userId=" in p for p in listed))
        self.assertFalse(any(API_KEY in p for p in STATE["paths"]))   # key only in headers
        self.assertEqual(sorted(c.libraries()), ["Movies", "Music", "Shows"])

    def test_api_key_rejected(self):
        with self.assertRaises(AuthError):
            Jellyfin(self.url, "test", api_key="wrong").login()

    def test_libraries_filter(self):
        c = self.client()
        libs = c.libraries()
        self.assertEqual(libs, {"Movies": "lib-movies", "Shows": "lib-shows"})
        items = list(c.items(parent_ids=[libs["Shows"]]))
        self.assertEqual({i["Id"] for i in items}, {"e1", "e2"})

    def test_audio_items(self):
        c = Jellyfin(self.url, "test", api_key=API_KEY)
        t = Tree({"/srv/media/music": "music"}, other_dir=None)
        stats = t.build(c.items(item_types=["Audio"]))
        self.assertEqual(stats["files"], 1)
        song = t.lookup_path("music/Artist/Album/01 Song.flac")
        self.assertTrue(song.audio)
        cache = ChunkCache(lambda n, s, e: c.read_range(n.item_id, n.source_id, s, e, n.audio),
                           chunk_size=4096, max_bytes=1 << 20)
        self.assertEqual(cache.read(song, 0, song.size), FILES["msa"])
        cache.close()

    def test_token_not_in_urls(self):
        c = self.client()
        r = c.request("/Videos/m1/stream", params={"static": "true", "mediaSourceId": "ms1"},
                      headers={"Range": "bytes=0-0"})
        self.assertNotIn(c.token, r.url)


if __name__ == "__main__":
    unittest.main()
