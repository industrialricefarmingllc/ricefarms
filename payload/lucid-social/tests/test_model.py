from __future__ import annotations

import unittest

from lucid_social import model


class ModelTests(unittest.TestCase):
    def test_twitter_links_are_rewritten_for_vxtwitter(self):
        self.assertEqual(
            model.vx_links("https://x.com/user/status/123?s=20"),
            "https://vxtwitter.com/user/status/123?s=20",
        )
        self.assertEqual(
            model.vx_links("https://twitter.com/user"),
            "https://twitter.com/user",
        )

    def test_message_count_expands_comment_groups(self):
        comments = [
            {"ref": {"message_ids": ["1", "2", "3"]}},
            {"ref": {"message_id": "4"}},
            {"ref": {}},
        ]
        self.assertEqual(model.message_count(comments), 5)
    def test_builders_produce_a_valid_feed(self):
        author = model.author("a", "@a", "A")
        post = model.item(
            "demo/1",
            "demo",
            author,
            "hello",
            model.utcnow(),
            title="Hi",
            media_list=[model.media("image", "file:///tmp/a.png", width=10, height=20)],
            stats_obj=model.stats(likes=2, comments=1),
            capabilities_obj=model.capabilities(like=True, comment=True),
            ref={"x": 1},
            extra={"y": 2},
        )
        stream = model.stream("demo/one", "demo", "One")
        envelope = model.feed([post], [stream])
        self.assertEqual(model.validate_feed(envelope), [])
        self.assertEqual(envelope["schema"], model.SCHEMA)
        self.assertEqual(envelope["items"][0]["comment_count"], 1)

    def test_merge_keeps_streams_and_likes(self):
        author = model.author("a")
        one = model.item("demo/1", "demo", author, "x", model.utcnow(), liked=True, stream_ids=["demo/a"])
        one["stats"]["comments"] = 3
        two = model.item("demo/1", "demo", author, "x", model.utcnow(), stream_ids=["demo/b"])
        merged = model.merge_items([one, two])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["stream_ids"], ["demo/a", "demo/b"])
        self.assertTrue(merged[0]["liked"])

    def test_normalisation_fills_defaults(self):
        value = model.normalize_item({"id": "x/1", "source": "x", "body": "hello", "created_at": "2026-01-01T00:00:00Z"})
        self.assertEqual(value["kind"], "post")
        self.assertEqual(value["body_format"], "plain")
        self.assertEqual(value["stats"]["likes"], None)
        self.assertEqual(value["liked"], None)
        self.assertEqual(value["author"]["id"], "unknown")

    def test_comment_normalisation_derives_source_from_id(self):
        value = model.normalize_comment_value(
            {"id": "twitter/1", "post_id": "twitter/0", "author": {"id": "a"}, "body": "hi"}
        )
        self.assertEqual(value["source"], "twitter")

    def test_time_accepts_unix_and_rss(self):
        self.assertTrue(model.iso(1700000000).startswith("2023-11-14T"))
        self.assertTrue(model.iso("Wed, 01 Jan 2026 10:00:00 GMT").startswith("2026-01-01T10:00:00"))


if __name__ == "__main__":
    unittest.main()
