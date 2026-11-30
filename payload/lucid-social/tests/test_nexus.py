from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lucid_social import images
from lucid_social.adapters import nexusmods
from lucid_social.adapters.nexusmods import NexusModsAdapter

URL = "https://www.nexusmods.com/skyrimspecialedition/mods/42"


class FakeConfig:
    def source(self, source_id):
        return {"api_key": "test"}

    def setting(self, key, default=None):
        return default


class NexusCardTests(unittest.TestCase):
    def setUp(self):
        self.adapter = NexusModsAdapter()
        self.stream = {"id": "nexusmods/notifications"}

    def test_card_always_carries_the_mod_link(self):
        item = self.adapter._to_item(
            {
                "name": "A mod",
                "summary": "A summary",
                "author": "Author",
                "updated_time": "2026-01-01T00:00:00Z",
            },
            self.stream,
            "skyrimspecialedition",
            FakeConfig(),
            mod_id=42,
        )
        self.assertEqual(item["url"], URL)
        self.assertEqual([media["kind"] for media in item["media"]], ["link"])
        self.assertEqual(item["media"][0]["url"], URL)
        self.assertEqual(item["media"][0]["external_url"], URL)

    def test_picture_and_file_follow_the_link(self):
        with patch.object(nexusmods.images, "decodable", return_value="file:///tmp/cover.jpg"), \
                patch.object(nexusmods.images, "mean_luminance", return_value=0.8045):
            item = self.adapter._to_item(
                {
                    "name": "A mod",
                    "summary": "A summary",
                    "author": "Author",
                    "updated_time": "2026-01-01T00:00:00Z",
                    "picture_url": "https://cdn.example/cover.webp",
                    "file_name": "mod.zip",
                    "file_size": "1234",
                },
                self.stream,
                "skyrimspecialedition",
                FakeConfig(),
                mod_id=42,
            )
        kinds = [media["kind"] for media in item["media"]]
        self.assertEqual(kinds, ["link", "image", "file"])
        self.assertEqual(item["media"][0]["url"], URL)
        self.assertEqual(item["media"][1]["url"], "file:///tmp/cover.jpg")
        self.assertEqual(item["media"][2]["url"], URL)
        self.assertEqual(item["extra"]["cover_luminance"], 0.8045)


class LuminanceTests(unittest.TestCase):
    def test_local_image_luminance(self):
        tool = shutil.which("magick") or shutil.which("convert")
        if not tool:
            self.skipTest("ImageMagick is not installed")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            white = root / "white.png"
            black = root / "black.png"
            for path, colour in ((white, "white"), (black, "black")):
                subprocess.run(
                    [tool, "-size", "8x8", "xc:" + colour, str(path)],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            config = SimpleNamespace(paths=SimpleNamespace(cache=root / "cache"))
            self.assertGreater(images.mean_luminance(config, white.as_uri()), 0.9)
            self.assertLess(images.mean_luminance(config, black.as_uri()), 0.1)


if __name__ == "__main__":
    unittest.main()
