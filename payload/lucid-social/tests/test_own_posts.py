from __future__ import annotations

import unittest

from lucid_social.adapters import x_browser
from lucid_social.service import SocialService


class XOwnPostTests(unittest.TestCase):
    def test_own_thread_reply_stays_a_feed_root(self):
        values = [
            {
                "id": "100",
                "status": "https://x.com/me/status/100",
                "handle": "me",
                "name": "Me",
                "text": "my own post",
                "created": "2026-01-01T00:00:00Z",
                "own": True,
                "threaded": True,
                "stats": {},
            }
        ]
        stream = {"id": "twitter/home", "source": "twitter", "extra": {}}
        items = x_browser._items(values, stream, None)
        self.assertEqual([item["id"] for item in items], ["twitter/100"])
        self.assertTrue((items[0].get("extra") or {}).get("own"))

    def test_promoted_comment_filter_keeps_own_posts(self):
        parent = {
            "id": "twitter/1",
            "comments_preview": [{"id": "twitter/2"}, {"id": "twitter/3"}],
        }
        own = {"id": "twitter/2", "extra": {"own": True}}
        other = {"id": "twitter/3", "extra": {}}
        kept = SocialService._drop_promoted_comments([parent, own, other])
        self.assertIn("twitter/2", [item["id"] for item in kept])
        self.assertNotIn("twitter/3", [item["id"] for item in kept])


if __name__ == "__main__":
    unittest.main()
