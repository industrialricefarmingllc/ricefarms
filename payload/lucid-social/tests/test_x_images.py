from __future__ import annotations

import unittest

from lucid_social.service import _fix_x_images

BASE = "https://pbs.twimg.com/media/HYKPlHkXgAEJ0jp"


class XImageRenditionTests(unittest.TestCase):
    def test_x_media_keeps_a_small_thumb_and_the_original(self):
        media = [
            {
                "kind": "image",
                "url": BASE + "?format=png&name=360x360",
                "thumbnail_url": BASE + "?format=png&name=360x360",
            }
        ]
        _fix_x_images(media)
        self.assertEqual(media[0]["url"], BASE + "?format=png&name=large")
        self.assertEqual(media[0]["thumbnail_url"], BASE + "?format=png&name=360x360")

    def test_old_webp_urls_still_become_jpeg(self):
        media = [{"kind": "image", "url": BASE + "?format=webp&name=small"}]
        _fix_x_images(media)
        self.assertEqual(media[0]["url"], BASE + "?format=jpg&name=large")
        self.assertEqual(
            media[0]["thumbnail_url"], BASE + "?format=jpg&name=360x360"
        )


if __name__ == "__main__":
    unittest.main()
