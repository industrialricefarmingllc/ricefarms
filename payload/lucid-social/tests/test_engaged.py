from __future__ import annotations

import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from lucid_social import adapters, model
from lucid_social.adapters.demo import DemoAdapter
from lucid_social.config import Paths, load
from lucid_social.service import SocialService

REPO = Path(__file__).resolve().parents[1]


class EngagedItemsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        config = self.root / "config.toml"
        config.write_text(
            textwrap.dedent(
                """
                [sources.hackernews]
                enabled = false
                [sources.twitter]
                enabled = false
                [sources.bluesky]
                enabled = false
                [sources.youtube]
                enabled = false
                [sources.nexusmods]
                enabled = false
                [sources.discord]
                enabled = false
                [sources.demo]
                enabled = true
                """
            )
        )
        self.paths = Paths(
            config=config,
            cache=self.root / "cache",
            state=self.root / "state",
            repo=REPO,
        )
        adapters._ADAPTERS = {"demo": DemoAdapter()}
        self.service = SocialService(load(self.paths))
        self.service.notifications = False

    def tearDown(self):
        adapters._ADAPTERS = {}
        self.temp.cleanup()

    def test_engaged_items_survive_a_rotated_stream_cache(self):
        author = model.author("a")
        first = model.item(
            "twitter/1",
            "twitter",
            author,
            "hello",
            model.iso("2026-01-01T00:00:00Z"),
            stream_ids=["twitter/home"],
            ref={"tweet_id": "1"},
            extra={"latest": {"created_at": "2026-01-02T00:00:00Z"}},
        )
        self.service.store.put_engaged_item(first)
        streams = [{"id": "twitter/home", "source": "twitter", "configured": True}]
        out = self.service._engaged_feed_items(streams)
        self.assertEqual([item["id"] for item in out], ["twitter/1"])
        self.assertEqual(out[0]["stream_ids"], ["twitter/home"])
        # Toggling the only stream off removes it from the feed.
        self.assertEqual(self.service._engaged_feed_items([]), [])
        # A conversation opened from search/profile has no selected stream id
        # but must still stay under its source.
        second = model.item(
            "twitter/2",
            "twitter",
            author,
            "other",
            model.iso("2026-01-01T00:00:00Z"),
            stream_ids=["twitter/user_a"],
            ref={"tweet_id": "2"},
        )
        self.service.store.put_engaged_item(second)
        by_id = {item["id"]: item for item in self.service._engaged_feed_items(streams)}
        self.assertIn("twitter/2", by_id)
        self.assertEqual(by_id["twitter/2"]["stream_ids"], ["twitter/home"])

    def test_comment_keeps_the_item_for_the_feed(self):
        class FakeAdapter:
            id = "demo"

            def capabilities(self, config):
                return {"comment": True}

            def post_comment(self, item, body, config, reply_to="", images=None):
                return model.comment(
                    "demo/c1",
                    item["id"],
                    model.author("me", "me", "Me"),
                    body,
                    model.iso("2026-01-02T00:00:00Z"),
                )

        with patch.dict(adapters._ADAPTERS, {"demo": FakeAdapter()}):
            item = model.item(
                "demo/1",
                "demo",
                model.author("a"),
                "hello",
                model.iso("2026-01-01T00:00:00Z"),
                stream_ids=["demo/one"],
            )
            self.service.store.merge_item_cache("demo/one", [item], 10, keep=10)
            response = self.service.comment("demo/1", "reply")
            self.assertTrue(response["ok"])
        engaged = self.service.store.engaged_items()
        self.assertEqual([value["id"] for value in engaged], ["demo/1"])
        self.assertEqual(engaged[0]["comment_count"], 1)
        self.assertEqual(
            (engaged[0].get("extra") or {}).get("latest", {}).get("body"),
            "reply",
        )


if __name__ == "__main__":
    unittest.main()
