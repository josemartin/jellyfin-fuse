"""Tests for config loading in __main__.py. No server and no FUSE needed."""

import os
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from jellyfin_fuse.__main__ import load_config, read_token, write_token  # noqa: E402

MINIMAL = """
[jellyfin]
url = https://jellyfin.example.com/
token_file = {dir}/token

[mount]
mountpoint = {dir}/mnt
"""


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        for k in ("JELLYFIN_PASSWORD", "JELLYFIN_API_KEY"):
            os.environ.pop(k, None)

    def tearDown(self):
        self.env.stop()

    def write(self, text, name="config.ini", mode=0o600):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(textwrap.dedent(text).format(dir=self.dir))
        os.chmod(path, mode)
        return path

    def test_defaults(self):
        cfg = load_config(self.write(MINIMAL))
        self.assertEqual(cfg["item_types"], ["Movie", "Episode"])
        self.assertEqual(cfg["libraries"], [])
        self.assertEqual(cfg["refresh_minutes"], 1440)
        self.assertEqual(cfg["other_dir"], "other")
        self.assertTrue(cfg["subtitles"])
        self.assertTrue(cfg["allow_other"])
        self.assertIsNone(cfg["password"])
        self.assertIsNone(cfg["api_key"])

    def test_lists_and_case_kept(self):
        path = self.write(textwrap.dedent("""
            [jellyfin]
            url = https://jellyfin.example.com
            libraries = Movies, TV Shows
            item_types = Movie,Episode, MusicVideo
            [mount]
            mountpoint = /tmp/x
            other_dir =
            [paths]
            /Data/Movies = Movies
            """))
        cfg = load_config(path)
        self.assertEqual(cfg["libraries"], ["Movies", "TV Shows"])
        self.assertEqual(cfg["item_types"], ["Movie", "Episode", "MusicVideo"])
        self.assertEqual(cfg["paths"], {"/Data/Movies": "Movies"})
        self.assertIsNone(cfg["other_dir"])

    def test_password_file_must_be_private(self):
        self.write("secret\n", name="password", mode=0o644)
        extra = "username = u\npassword_file = {dir}/password\ntoken_file"
        path = self.write(MINIMAL.replace("token_file", extra))
        with self.assertRaises(SystemExit):
            load_config(path)
        os.chmod(os.path.join(self.dir, "password"), 0o600)
        self.assertEqual(load_config(path)["password"], "secret")

    def test_password_needs_username(self):
        os.environ["JELLYFIN_PASSWORD"] = "p"
        with self.assertRaises(SystemExit):
            load_config(self.write(MINIMAL))

    def test_api_key_from_env_and_file(self):
        os.environ["JELLYFIN_API_KEY"] = "fromenv"
        self.assertEqual(load_config(self.write(MINIMAL))["api_key"], "fromenv")
        del os.environ["JELLYFIN_API_KEY"]
        self.write("fromfile\n", name="apikey")
        path = self.write(MINIMAL.replace("token_file", "api_key_file = {dir}/apikey\ntoken_file"))
        self.assertEqual(load_config(path)["api_key"], "fromfile")

    def test_token_roundtrip_is_private(self):
        path = os.path.join(self.dir, "sub", "token")
        write_token(path, "abc")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(read_token(path), "abc")
        os.chmod(path, 0o640)
        with self.assertRaises(SystemExit):
            read_token(path)


if __name__ == "__main__":
    unittest.main()
