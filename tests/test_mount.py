"""End-to-end test: mount against the fake server from test_core and read through FUSE.

Skipped when pyfuse3 or /dev/fuse is not available. Run: python -m unittest discover -s tests
"""

import http.server
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from test_core import FILES, SRT, Fake  # noqa: E402

try:
    import pyfuse3  # noqa: F401
    HAVE_FUSE = os.path.exists("/dev/fuse") and os.access("/dev/fuse", os.R_OK | os.W_OK)
except ImportError:
    HAVE_FUSE = False

CONFIG = """
[jellyfin]
url = {url}
username = u
password_file = {dir}/password

[mount]
mountpoint = {dir}/mnt
allow_other = no
chunk_mb = 1
other_dir =

[paths]
/srv/media/movies = movies
/srv/media/shows = shows
"""


@unittest.skipUnless(HAVE_FUSE, "needs pyfuse3 and /dev/fuse")
class MountTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.dir = tempfile.mkdtemp()
        cls.mnt = os.path.join(cls.dir, "mnt")
        os.mkdir(cls.mnt)
        pw = os.path.join(cls.dir, "password")
        with open(os.open(pw, os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
            f.write("p")
        cfg = os.path.join(cls.dir, "config.ini")
        with open(cfg, "w") as f:
            f.write(CONFIG.format(url=f"http://127.0.0.1:{cls.srv.server_port}", dir=cls.dir))
        root = os.path.join(os.path.dirname(__file__), "..")
        cls.proc = subprocess.Popen([sys.executable, "-m", "jellyfin_fuse", cfg], cwd=root,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        deadline = time.monotonic() + 20
        while not os.path.ismount(cls.mnt):
            if cls.proc.poll() is not None or time.monotonic() > deadline:
                out = cls.proc.communicate(timeout=5)[0] if cls.proc.poll() is not None else ""
                cls.tearDownClass()
                raise RuntimeError(f"mount did not appear:\n{out}")
            time.sleep(0.2)

    @classmethod
    def tearDownClass(cls):
        if cls.proc.poll() is None:
            cls.proc.send_signal(signal.SIGTERM)
            try:
                cls.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
        subprocess.run(["fusermount3", "-uz", cls.mnt], capture_output=True)
        cls.srv.shutdown()

    def test_listing(self):
        self.assertEqual(sorted(os.listdir(self.mnt)), ["movies", "shows"])
        season = os.path.join(self.mnt, "shows", "Example Show", "Season 1")
        self.assertEqual(sorted(os.listdir(season)),
                         ["Example Show.S01E01.mkv", "Example Show.S01E01.srt"])

    def test_read_video(self):
        path = os.path.join(self.mnt, "movies", "hd", "Example Movie (2024).1080p.mkv")
        self.assertEqual(os.path.getsize(path), len(FILES["ms1"]))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), FILES["ms1"])
            f.seek(123_456)
            self.assertEqual(f.read(100), FILES["ms1"][123_456:123_556])

    def test_read_subtitle(self):
        path = os.path.join(self.mnt, "shows", "Example Show", "Season 1", "Example Show.S01E01.srt")
        self.assertEqual(os.path.getsize(path), len(SRT))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), SRT)

    def test_read_only(self):
        path = os.path.join(self.mnt, "movies", "hd", "Example Movie (2024).1080p.mkv")
        for op in (lambda: open(path, "r+b"),
                   lambda: open(os.path.join(self.mnt, "movies", "new.mkv"), "wb"),
                   lambda: os.remove(path),
                   lambda: os.mkdir(os.path.join(self.mnt, "x"))):
            with self.assertRaises(OSError):
                op()

    def test_sighup_refresh_keeps_mount(self):
        self.proc.send_signal(signal.SIGHUP)
        time.sleep(1)
        self.assertIsNone(self.proc.poll())
        self.assertTrue(os.path.ismount(self.mnt))
        self.assertIn("movies", os.listdir(self.mnt))


if __name__ == "__main__":
    unittest.main()
