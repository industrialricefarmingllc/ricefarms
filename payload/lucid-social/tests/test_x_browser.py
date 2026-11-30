from __future__ import annotations

import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lucid_social.adapters import x_browser
from lucid_social.config import Config, Paths


class FakePage:
    def __init__(self, endpoint: str):
        self.endpoint = endpoint
        self.inserted = ""
        self.closed = False

    def activate(self):
        return None

    def wait_for(self, expression, timeout=20.0, interval=0.35):
        return True

    def insert_text(self, text):
        self.inserted = text

    def evaluate(self, expression, await_promise=True):
        if "AppTabBar_Profile_Link" in expression:
            return {"handle": "me", "avatar": ""}
        if "like button not found" in expression:
            return {"ok": True, "liked": True, "changed": True}
        if "reply composer did not open" in expression:
            return {"ok": True}
        if "reply button is disabled or missing" in expression:
            return {"ok": True, "composerOpen": False}
        return True

    def close(self):
        self.closed = True


class FakeBrowser:
    def __init__(self, endpoint, timeout=30.0):
        self.endpoint = endpoint
        self.page = FakePage(endpoint)

    def open(self, url, background=True):
        return self.page


class XBrowserActionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.paths = Paths(
            config=self.root / "config.toml",
            cache=self.root / "cache",
            state=self.root / "state",
            repo=Path(__file__).resolve().parents[1],
        )
        self.paths.ensure()
        self.config = Config(
            data={
                "sources": {
                    "twitter": {
                        "browser_cdp": "http://127.0.0.1:9223",
                        "browser_actions": True,
                    }
                }
            },
            paths=self.paths,
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_actions_are_opt_in(self):
        self.assertTrue(x_browser.actions_enabled(self.config))
        self.config.data["sources"]["twitter"]["browser_actions"] = False
        self.assertFalse(x_browser.actions_enabled(self.config))

    def test_refresh_window_is_skewed_toward_the_short_end(self):
        self.config.data["sources"]["twitter"]["browser_refresh_seconds"] = 300
        random.seed(7)
        values = [x_browser._refresh_ttl(self.config) for _ in range(3000)]
        self.assertTrue(all(180 <= value <= 420 for value in values))
        short = sum(1 for value in values if value < 260)
        long = sum(1 for value in values if value > 340)
        self.assertGreater(short, long * 2)
        self.assertLess(sum(values) / len(values), 300)

    def test_refresh_shape_is_randomized_too(self):
        self.config.data["sources"]["twitter"]["browser_refresh_seconds"] = 300
        with patch.object(x_browser.random, "random", return_value=0.5):
            with patch.object(x_browser.random, "uniform", return_value=1.2):
                gentle = x_browser._refresh_ttl(self.config)
            with patch.object(x_browser.random, "uniform", return_value=3.2):
                steep = x_browser._refresh_ttl(self.config)
        self.assertLess(steep, gentle)

    def test_like_and_reply_use_the_browser_without_api_tokens(self):
        with patch("lucid_social.adapters.x_browser.browser.Browser", FakeBrowser):
            self.assertTrue(
                x_browser.set_like(
                    self.config,
                    {"id": "twitter/123", "ref": {"tweet_id": "123"}, "url": "https://x.com/u/status/123"},
                    True,
                )
            )
            with patch(
                "lucid_social.adapters.x_browser._extract",
                return_value=[
                    {
                        "id": "999",
                        "status": "https://x.com/me/status/999",
                        "created": "2026-11-14T12:00:00Z",
                        "name": "Me",
                        "handle": "me",
                        "avatar": "",
                        "text": "hello",
                        "photos": [],
                        "liked": False,
                        "stats": {},
                    }
                ],
            ):
                comment = x_browser.post_comment(
                    self.config,
                    {"id": "twitter/123", "ref": {"tweet_id": "123"}, "url": "https://x.com/u/status/123"},
                    "hello",
                )
        self.assertEqual(comment["id"], "twitter/999")
        self.assertEqual(comment["body"], "hello")
        self.assertTrue(comment["ref"]["mine"])


if __name__ == "__main__":
    unittest.main()
