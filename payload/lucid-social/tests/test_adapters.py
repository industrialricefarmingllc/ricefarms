from __future__ import annotations

import base64
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from lucid_social import live, model
from lucid_social.adapters import x_browser
from lucid_social.config import Config, Paths
from lucid_social.adapters.base import AdapterError
from lucid_social.adapters.bluesky import BlueskyAdapter
from lucid_social.adapters.demo import DemoAdapter
from lucid_social.adapters.discord import (
    DiscordAdapter,
    _drop_duplicate_emoji_comments,
    _favorite_gifs,
    _fix_twitter_links,
    _split_emoji_links,
)
from lucid_social.adapters.hackernews import HackerNewsAdapter, _embed_from_html, _vote_auth_from_html
from lucid_social.adapters.twitter import TwitterAdapter
from lucid_social.adapters.youtube import YouTubeAdapter, _duration_ms


class AdapterTests(unittest.TestCase):
    def test_hn_item_is_normalised(self):
        adapter = HackerNewsAdapter()
        value = adapter._to_item(
            {
                "id": 42,
                "type": "story",
                "by": "pg",
                "time": 1700000000,
                "title": "A title",
                "url": "https://example.com",
                "score": 10,
                "descendants": 4,
            },
            {"id": "hackernews/front_page"},
            None,
        )
        self.assertEqual(value["id"], "hackernews/42")
        self.assertEqual(value["stats"]["comments"], 4)
        self.assertEqual(value["stats"]["likes"], 10)
        self.assertEqual(value["stats"]["score"], 10)
        self.assertEqual(value["author"]["id"], "pg")
        self.assertEqual(value["capabilities"]["like"], False)

    def test_bluesky_embed_images(self):
        adapter = BlueskyAdapter()
        item = adapter._to_item(
            {
                "uri": "at://did:plc:x/app.bsky.feed.post/abc",
                "cid": "cid",
                "author": {"did": "did:plc:x", "handle": "a.test", "displayName": "A"},
                "record": {"text": "hello", "createdAt": "2026-01-01T00:00:00Z"},
                "likeCount": 3,
                "replyCount": 1,
                "embed": {
                    "$type": "app.bsky.embed.images#view",
                    "images": [{"thumb": "https://thumb", "fullsize": "https://full", "alt": "alt", "aspectRatio": {"width": 4, "height": 3}}],
                },
                "viewer": {},
            },
            {"id": "bluesky/discover"},
            None,
        )
        self.assertEqual(item["media"][0]["kind"], "image")
        self.assertEqual(item["media"][0]["width"], 4)
        self.assertEqual(item["stats"]["likes"], 3)
        self.assertEqual(item["url"], "https://bsky.app/profile/a.test/post/abc")

    def test_hn_new_prefetches_a_whole_day(self):
        adapter = HackerNewsAdapter()

        class Config:
            def source(self, source_id):
                return {"min_new_score": 7}

        hits = [
            {
                "objectID": str(100 + i),
                "title": f"Story {i}",
                "url": f"https://example.com/{i}",
                "author": "pg",
                "created_at_i": 1794000000 + i,
                "points": 10 + i,
                "num_comments": i,
            }
            for i in range(3)
        ]
        captured = {}

        def fake_get(url):
            captured["url"] = url
            return {"hits": hits, "nbHits": len(hits)}

        with patch("lucid_social.adapters.hackernews.http.get_json", side_effect=fake_get):
            items = adapter.fetch({"id": "hackernews/new"}, Config(), 1)

        self.assertEqual(len(items), 3)
        self.assertIn("created_at_i", captured["url"])
        self.assertIn("points", captured["url"])
        self.assertIn("hitsPerPage=1000", captured["url"])

    def test_hn_link_embed_extracts_open_graph(self):
        value = _embed_from_html(
            "https://example.com/story",
            """
            <html><head>
              <meta property="og:title" content="The Story">
              <meta property="og:description" content="A description">
              <meta property="og:image" content="/cover.jpg">
              <meta property="og:image:width" content="1200">
              <meta property="og:image:height" content="630">
            </head></html>
            """,
        )
        self.assertEqual(value["title"], "The Story")
        self.assertEqual(value["description"], "A description")
        self.assertEqual(value["media"][0]["kind"], "image")
        self.assertEqual(value["media"][0]["url"], "https://example.com/cover.jpg")
        self.assertEqual(value["media"][0]["width"], 1200)
        self.assertEqual(value["media"][0]["height"], 630)

    def test_hn_video_page_embed_uses_watch_url(self):
        value = _embed_from_html(
            "https://www.youtube.com/watch?v=abc",
            '<meta property="og:title" content="Video">'
            '<meta property="og:image" content="https://i.ytimg.com/vi/abc/hq.jpg">'
            '<meta property="og:video" content="https://www.youtube.com/embed/abc">'
            '<meta property="og:video:type" content="text/html">',
        )
        self.assertEqual(value["media"][0]["kind"], "video")
        self.assertEqual(value["media"][0]["url"], "https://www.youtube.com/watch?v=abc")
        self.assertEqual(value["media"][0]["thumbnail_url"], "https://i.ytimg.com/vi/abc/hq.jpg")

    def test_hn_vote_token_accepts_both_quote_styles(self):
        single = "<a id='up_123' class='clicky' href='vote?id=123&amp;how=up&amp;auth=abc123&amp;goto=x'>"
        double = '<a id="un_123" href="vote?id=123&amp;how=un&amp;auth=def456">'
        self.assertEqual(_vote_auth_from_html(single, "123"), "abc123")
        self.assertEqual(_vote_auth_from_html(double, "123"), "def456")

    def test_hn_title_only_embed_becomes_post_body(self):
        adapter = HackerNewsAdapter()
        item = adapter._to_item(
            {
                "id": 43,
                "type": "story",
                "by": "pg",
                "time": 1700000000,
                "title": "HN submission title",
                "url": "https://example.com/story",
                "score": 3,
                "descendants": 1,
            },
            {"id": "hackernews/front_page"},
            None,
        )
        adapter._apply_embed(
            item,
            {"title": "The page's own title", "description": "", "media": []},
            "https://example.com/story",
        )
        self.assertEqual(item["body"], "The page's own title")

    def test_hn_attach_embed_and_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = Config(data={}, paths=Paths(cache=root, state=root, config=root / "config.toml"))
            adapter = HackerNewsAdapter()
            raw = {
                "id": 42,
                "type": "story",
                "by": "pg",
                "time": 1700000000,
                "title": "A title",
                "url": "https://example.com/story",
                "score": 10,
                "descendants": 4,
            }
            item = adapter._to_item(raw, {"id": "hackernews/front_page"}, config)
            page = (
                '<meta property="og:title" content="OG title">'
                '<meta property="og:image" content="https://example.com/cover.jpg">'
            )
            with patch("lucid_social.adapters.hackernews.http.get_text", return_value=page) as fetch:
                adapter._attach_embeds([item], config, 1)
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual([entry["kind"] for entry in item["media"]], ["link", "image"])
            self.assertEqual(item["media"][0]["title"], "OG title")

            second = adapter._to_item(raw, {"id": "hackernews/front_page"}, config)
            with patch("lucid_social.adapters.hackernews.http.get_text", side_effect=AssertionError("should use cache")):
                adapter._attach_embeds([second], config, 1)
            self.assertEqual([entry["kind"] for entry in second["media"]], ["link", "image"])

    def test_hn_vote_auth_failure_is_adapter_error(self):
        adapter = HackerNewsAdapter()
        with patch("lucid_social.adapters.hackernews.http.get_text", side_effect=RuntimeError("offline")):
            with self.assertRaises(AdapterError):
                adapter._vote_auth("42", "cookie")

    def test_hn_vote_auth_uses_page_token(self):
        adapter = HackerNewsAdapter()
        page = '<a id="up_42" href="vote?id=42&amp;how=up&amp;auth=deadbeef&amp;goto=item%3Fid%3D42">'
        with patch("lucid_social.adapters.hackernews.http.get_text", return_value=page):
            self.assertEqual(adapter._vote_auth("42", "cookie"), "deadbeef")

    def test_hn_set_like_sends_auth_and_direction(self):
        adapter = HackerNewsAdapter()
        urls = []

        def fake_get(url, **kwargs):
            urls.append(url)
            return "ok"

        with patch.object(adapter, "_login", return_value="cookie"), \
                patch.object(adapter, "_vote_auth", return_value="abc123"), \
                patch("lucid_social.adapters.hackernews.http.get_text", side_effect=fake_get):
            adapter.set_like({"id": "hackernews/42", "ref": {"hn_id": 42}}, True, None)
            adapter.set_like({"id": "hackernews/42", "ref": {"hn_id": 42}}, False, None)

        self.assertIn("how=up", urls[0])
        self.assertIn("auth=abc123", urls[0])
        self.assertIn("how=un", urls[1])

    def test_discord_groups_a_burst(self):
        adapter = DiscordAdapter()
        messages = [
            {"id": "1", "type": 0, "timestamp": "2026-01-01T10:00:00Z", "author": {"id": "u1", "username": "a"}, "content": "first"},
            {"id": "2", "type": 0, "timestamp": "2026-01-01T10:01:00Z", "author": {"id": "u1", "username": "a"}, "content": "second"},
            {"id": "3", "type": 0, "timestamp": "2026-01-01T10:20:00Z", "author": {"id": "u1", "username": "a"}, "content": "much later"},
            {"id": "4", "type": 0, "timestamp": "2026-01-01T10:21:00Z", "author": {"id": "u2", "username": "b"}, "content": "other"},
        ]
        groups = adapter._group(messages, "c1", {"id": "discord/channel_c1", "extra": {}}, 420, None)
        self.assertEqual(len(groups), 2)
        root, comments = groups[0]
        self.assertEqual(root["body"], "first\nsecond")
        self.assertEqual(comments, [])
        root2, comments2 = groups[1]
        self.assertEqual(root2["body"], "much later")
        self.assertEqual([c["body"] for c in comments2], ["other"])
        self.assertFalse(comments2[0]["grouped"])

    def test_discord_group_span_is_measured_from_group_start(self):
        adapter = DiscordAdapter()
        messages = [
            {"id": "1", "type": 0, "timestamp": "2026-01-01T10:00:00Z", "author": {"id": "u1", "username": "a"}, "content": "first"},
            {"id": "2", "type": 0, "timestamp": "2026-01-01T11:54:00Z", "author": {"id": "u1", "username": "a"}, "content": "second"},
            {"id": "3", "type": 0, "timestamp": "2026-01-01T13:48:00Z", "author": {"id": "u1", "username": "a"}, "content": "third"},
        ]
        groups = adapter._group(messages, "c1", {"id": "discord/channel_c1", "extra": {}}, 7200, None)
        self.assertEqual(len(groups), 1)
        root, comments = groups[0]
        self.assertEqual(root["body"], "first\nsecond")
        self.assertEqual([c["body"] for c in comments], ["third"])

    def test_discord_older_messages_page_back_from_the_cursor(self):
        from datetime import datetime, timedelta, timezone

        adapter = DiscordAdapter()
        base = datetime(2026, 1, 31, 23, 0, tzinfo=timezone.utc)
        calls = []

        def fake_get(path, config, params=None, account=None):
            before = (params or {}).get("before")
            calls.append(before)
            start = int(before)
            return [
                {
                    "id": str(start - 1 - i),
                    "timestamp": (base - timedelta(minutes=i)).isoformat().replace("+00:00", "Z"),
                    "author": {"id": "u1", "username": "a"},
                    "content": "message %d" % (start - 1 - i),
                }
                for i in range(100)
            ]

        with patch.object(adapter, "_get", side_effect=fake_get):
            messages = adapter._older_messages(
                "c1",
                None,
                5,
                "2026-02-01T00:00:00Z",
                "discord/c1/1000",
                {"_slug": "x"},
            )
        self.assertTrue(messages)
        self.assertEqual(calls, ["1000"])
        self.assertEqual(messages[0]["id"], messages[0]["id"])
        self.assertLess(int(messages[-1]["id"]), 1000)
        stamps = [model.parse_time(value["timestamp"]) for value in messages]
        self.assertEqual(stamps, sorted(stamps))

    def test_x_browser_cache_paging_filters_and_merges(self):
        cached = [
            {"id": "twitter/3", "created_at": "2026-01-03T00:00:00Z"},
            {"id": "twitter/2", "created_at": "2026-01-02T00:00:00Z"},
        ]
        self.assertFalse(
            x_browser._item_is_older({"id": "twitter/3", "created_at": "2026-01-03T00:00:00Z"}, "2026-01-02T00:00:00Z", "")
        )
        self.assertTrue(
            x_browser._item_is_older({"id": "twitter/1", "created_at": "2026-01-01T00:00:00Z"}, "2026-01-02T00:00:00Z", "")
        )
        merged = x_browser._merge_cache(cached, [{"id": "twitter/1", "created_at": "2026-01-01T00:00:00Z"}])
        self.assertEqual([value["id"] for value in merged], ["twitter/3", "twitter/2", "twitter/1"])

    def test_hn_user_search_pages_with_algolia(self):
        adapter = HackerNewsAdapter()
        urls = []

        def fake_get_json(url):
            urls.append(url)
            return {
                "hits": [
                    {
                        "objectID": "10",
                        "title": "An older story",
                        "url": "",
                        "author": "pg",
                        "created_at_i": 1700000000,
                        "num_comments": 1,
                        "points": 2,
                    }
                ]
            }

        with patch("lucid_social.adapters.hackernews.http.get_json", side_effect=fake_get_json):
            items = adapter.fetch(
                {"id": "hackernews/user_pg", "source": "hackernews"},
                None,
                5,
                before="2026-01-01T00:00:00Z",
            )
        self.assertEqual([item["id"] for item in items], ["hackernews/10"])
        self.assertIn("author_pg", urls[0])
        self.assertIn("created_at_i%3C", urls[0])

    def test_typing_entries_merge_and_expire(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            paths = Paths(cache=base / "cache", state=base / "state", config=base / "config.toml")
            live.set_typing(paths, "rice", "c1", "u1", "Alice", seconds=30)
            live.set_typing(paths, "rice", "c1", "u1", "Alice", seconds=30)
            live.set_typing(paths, "rice", "c1", "u2", "Bob", seconds=30)
            live.set_typing(paths, "alt", "c2", "u3", "Cid", seconds=30)
            state = live.typing(paths)
            self.assertEqual(sorted(entry["user_id"] for entry in state["rice"]["c1"]), ["u1", "u2"])
            self.assertEqual(state["alt"]["c2"][0]["name"], "Cid")
            # A stale entry disappears on read even if no new event rewrites it.
            stale = live.typing_path(paths)
            payload = json.loads(stale.read_text())
            payload["accounts"]["rice"]["c1"][0]["until"] = 0
            stale.write_text(json.dumps(payload))
            self.assertEqual([entry["user_id"] for entry in live.typing(paths)["rice"]["c1"]], ["u2"])

    def test_demo_every_stream_has_content(self):
        adapter = DemoAdapter()
        for stream in adapter.streams(None):
            self.assertTrue(adapter.fetch(stream, None, 50), stream["id"])

    def test_discord_user_token_header_and_dm_stream(self):
        class FakeConfig:
            def __init__(self, data):
                self.data = data

            def source(self, source_id):
                return self.data

            def setting(self, path, default=None):
                return default

        config = FakeConfig({"user_token": "personal-token", "include_dms": True})
        adapter = DiscordAdapter()
        self.assertTrue(adapter._is_user(config))
        self.assertEqual(adapter._headers(config)["Authorization"], "personal-token")
        config.data = {"user_token": "second-token"}
        self.assertTrue(adapter._is_user(config))
        self.assertEqual(adapter._headers(config)["Authorization"], "second-token")

        config.data = {"user_token": "personal-token", "include_dms": True}
        dms = [{"id": "chan-1", "type": 1, "recipients": [{"id": "u1", "username": "mira", "global_name": "Mira"}]}]
        with patch.object(adapter, "_get", return_value=dms):
            streams = adapter.streams(config)
        self.assertEqual(streams[0]["id"], "discord/dm_chan-1")
        self.assertEqual(streams[0]["title"], "Mira")
        self.assertEqual(streams[0]["kind"], "dm")

    def test_discord_reply_keeps_a_synthetic_quote_segment(self):
        class FakeConfig:
            def source(self, source_id):
                return {"user_token": "t"}

            def setting(self, path, default=None):
                return default

        adapter = DiscordAdapter()
        root = {
            "id": "discord/c/1",
            "ref": {"channel_id": "c", "message_id": "1", "message_ids": ["1"]},
            "body": "root",
        }
        msg = {
            "id": "3",
            "type": 0,
            "timestamp": "2026-01-01T00:00:00Z",
            "author": {"id": "u", "username": "me"},
            "content": "yes",
            "message_reference": {"message_id": "2"},
            "referenced_message": {
                "author": {"username": "other", "global_name": "Other"},
                "content": "the original point",
            },
        }
        comment = adapter._comment(msg, root, {"id": "discord/c", "extra": {}}, False, FakeConfig())
        self.assertEqual(comment["body"], "yes")
        self.assertEqual(comment["body_segments"][0], "> **Other** · the original point")
        self.assertNotIn("original point", comment["body"])

    def test_discord_reaction_round_trip(self):
        class FakeConfig:
            def __init__(self, data):
                self.data = data

            def source(self, source_id):
                return self.data

            def setting(self, path, default=None):
                return default

        config = FakeConfig({"user_token": "personal-token"})
        adapter = DiscordAdapter()
        calls = []

        def fake_request(url, **kwargs):
            calls.append((url, kwargs))
            return b""

        item = {
            "ref": {"channel_id": "c1", "message_id": "m1", "account": "default"},
            "reactions": [
                model.reaction("👍", 2, me=False),
            ],
        }
        with patch("lucid_social.adapters.discord.http.request", side_effect=fake_request):
            on = adapter.set_reaction(item, "👍", True, config)
            off = adapter.set_reaction(item, "👍", False, config)
            adapter.set_reaction(item, "cat:123", True, config)

        self.assertEqual(calls[0][1]["method"], "PUT")
        self.assertIn("%F0%9F%91%8D", calls[0][0])
        self.assertEqual(on[0]["count"], 3)
        self.assertTrue(on[0]["me"])
        self.assertEqual(calls[1][1]["method"], "DELETE")
        self.assertFalse(off[0]["me"])
        self.assertIn("cat%3A123", calls[2][0])

    def test_discord_multiple_accounts(self):
        class FakeConfig:
            def __init__(self, data):
                self.data = data

            def source(self, source_id):
                return self.data

            def setting(self, path, default=None):
                return default

        config = FakeConfig({
            "include_dms": False,
            "accounts": [
                {"name": "personal", "user_token": "user-token", "include_dms": True},
                {"name": "alt", "user_token": "second-token", "include_dms": False, "guilds": []},
            ],
        })
        adapter = DiscordAdapter()
        accounts = adapter._accounts(config)
        self.assertEqual([a["_slug"] for a in accounts], ["personal", "alt"])
        self.assertEqual(adapter._headers_for(accounts[0])["Authorization"], "user-token")
        self.assertEqual(adapter._headers_for(accounts[1])["Authorization"], "second-token")

        def fake_get(path, config, params=None, account=None):
            if path == "/users/@me/channels":
                return [{"id": "dm1", "type": 1, "recipients": [{"id": "u1", "global_name": "Mira"}]}]
            if path == "/guilds/g1":
                return {"name": "Guild One"}
            if path == "/guilds/g1/channels":
                return [{"id": "c1", "type": 0, "name": "general", "position": 0}]
            return []

        config.data["accounts"][1]["guilds"] = ["g1"]
        with patch.object(adapter, "_get", side_effect=fake_get):
            streams = adapter.streams(config)
        ids = {stream["id"] for stream in streams}
        self.assertIn("discord/personal/dm_dm1", ids)
        self.assertIn("discord/alt/server_g1", ids)
        self.assertIn("discord/alt/channel_c1", ids)

    def test_discord_widget_accounts_are_editable(self):
        class FakeConfig:
            def __init__(self, data):
                self.data = data

            def source(self, source_id):
                return self.data

            def setting(self, path, default=None):
                return default

        config = FakeConfig({"widget_accounts": {"personal": {"name": "Personal", "user_token": "one"}}})
        adapter = DiscordAdapter()
        accounts = adapter._accounts(config)
        self.assertEqual([a["_slug"] for a in accounts], ["personal"])
        self.assertTrue(accounts[0]["_from_widget"])
        self.assertEqual(adapter.auth_accounts(config)[0]["id"], "personal")
        self.assertTrue(adapter.auth_accounts(config)[0]["removable"])

    def test_discord_emoji_inventory_links_and_dedupe(self):
        class FakeConfig:
            def __init__(self, data):
                self.data = data

            def source(self, source_id):
                return self.data

            def setting(self, path, default=None):
                return default

        config = FakeConfig({"user_token": "token"})
        adapter = DiscordAdapter()

        def fake_get(path, config, params=None, *, account=None, **kwargs):
            if path == "/users/@me/guilds":
                return [{"id": "g1", "name": "Guild One"}]
            if path == "/guilds/g1/emojis":
                return [
                    {"id": "1", "name": "party parrot", "animated": False},
                    {"id": "2", "name": "dance", "animated": True},
                    {"id": "1", "name": "duplicate", "animated": False},
                ]
            return []

        with patch.object(adapter, "_get", side_effect=fake_get):
            value = adapter.emojis(config)

        self.assertEqual(len(value["emojis"]), 2)
        by_id = {entry["id"]: entry for entry in value["emojis"]}
        self.assertEqual(by_id["1"]["image"], "https://cdn.discordapp.com/emojis/1.png?size=64")
        self.assertEqual(
            by_id["1"]["copy"],
            "https://cdn.discordapp.com/emojis/1.webp?size=48&name=party+parrot&lossless=true",
        )
        self.assertEqual(
            by_id["2"]["copy"],
            "https://cdn.discordapp.com/emojis/2.gif?size=48&name=dance&lossless=true",
        )
        self.assertEqual(value["stats"], {"accounts": 1, "guilds": 1, "emojis": 2})

    def test_discord_favourite_gifs_decode_and_dedupe_accounts(self):
        def varint(value):
            out = bytearray()
            while True:
                byte = value & 0x7F
                value >>= 7
                out.append(byte | (0x80 if value else 0))
                if not value:
                    return bytes(out)

        def field_varint(field, value):
            return varint(field << 3) + varint(value)

        def field_bytes(field, payload):
            return varint((field << 3) | 2) + varint(len(payload)) + payload

        def field_text(field, text):
            return field_bytes(field, text.encode())

        def favorite(fmt, src, width, height, order):
            return (
                field_varint(1, fmt)
                + field_text(2, src)
                + field_varint(3, width)
                + field_varint(4, height)
                + field_varint(5, order)
            )

        def entry(key, gif):
            return field_text(1, key) + field_bytes(2, gif)

        def settings(*entries):
            return field_bytes(2, b"".join(field_bytes(1, item) for item in entries))

        first = settings(
            entry("tenor.com/view/cirno-fumo-touhou-gif-23545101", favorite(2, "media.tenor.co/videos/abc/mp4", 640, 358, 2)),
            entry("klipy.com/gifs/dog-dance-12345", favorite(1, "media.klipy.com/ii/aa/dog.gif", 300, 200, 7)),
        )
        second = settings(
            entry("https://tenor.com/view/cirno-fumo-touhou-gif-23545101", favorite(2, "media.tenor.co/videos/abc/mp4", 640, 358, 2)),
            entry("discord.com/attachments/1/2/cat.gif", favorite(1, "cdn.discordapp.com/attachments/1/2/cat.gif?ex=abc", 120, 90, 9)),
        )

        class FakeConfig:
            def __init__(self, data):
                self.data = data

            def source(self, source_id):
                return self.data

            def setting(self, path, default=None):
                return default

        config = FakeConfig(
            {
                "accounts": [
                    {"name": "one", "user_token": "token-one"},
                    {"name": "two", "user_token": "token-two"},
                ]
            }
        )
        adapter = DiscordAdapter()

        def fake_get(path, config, params=None, *, account=None, **kwargs):
            self.assertEqual(path, "/users/@me/settings-proto/2")
            raw = first if account["_name"] == "one" else second
            return {"settings": base64.b64encode(raw).decode("ascii")}

        with patch.object(adapter, "_get", side_effect=fake_get):
            value = adapter.gifs(config)

        self.assertEqual(value["stats"], {"accounts": 2, "gifs": 3})
        by_url = {item["url"]: item for item in value["gifs"]}
        tenor = by_url["https://tenor.com/view/cirno-fumo-touhou-gif-23545101"]
        self.assertEqual(tenor["format"], "video")
        self.assertEqual(tenor["src"], "https://media.tenor.co/videos/abc/mp4")
        self.assertEqual(tenor["provider"], "Tenor")
        self.assertEqual(tenor["title"], "cirno fumo touhou")
        self.assertEqual((tenor["width"], tenor["height"], tenor["order"]), (640, 358, 2))
        self.assertIn("https://klipy.com/gifs/dog-dance-12345", by_url)
        self.assertEqual(by_url["https://klipy.com/gifs/dog-dance-12345"]["provider"], "Klipy")
        self.assertIn("https://discord.com/attachments/1/2/cat.gif", by_url)
        self.assertEqual(
            by_url["https://discord.com/attachments/1/2/cat.gif"]["src"],
            "https://cdn.discordapp.com/attachments/1/2/cat.gif?ex=abc",
        )
        self.assertEqual([item["order"] for item in value["gifs"]], [2, 7, 9])

    def test_discord_favourite_gif_payload_errors_do_not_raise(self):
        class FakeConfig:
            def source(self, source_id):
                return {"user_token": "token"}

            def setting(self, path, default=None):
                return default

        adapter = DiscordAdapter()
        with patch.object(adapter, "_get", return_value={"settings": "Z2FyYmFnZQ=="}):
            value = adapter.gifs(FakeConfig())
        self.assertEqual(value["gifs"], [])
        self.assertEqual(len(value["errors"]), 1)
        self.assertIn("decode", value["errors"][0]["message"])

    def test_favorite_gifs_parser_ignores_other_frecency_fields(self):
        raw = b"\x08\x01" + b"\x1a\x02\x08\x01"
        self.assertEqual(_favorite_gifs(raw), [])

    def test_discord_twitter_links_are_rewritten_for_embeds(self):
        self.assertEqual(
            _fix_twitter_links("see https://x.com/user/status/123?s=20 now"),
            "see https://vxtwitter.com/user/status/123?s=20 now",
        )
        self.assertEqual(
            _fix_twitter_links("https://twitter.com/user/status/456."),
            "https://vxtwitter.com/user/status/456.",
        )
        self.assertEqual(
            _fix_twitter_links("https://x.com/user"),
            "https://x.com/user",
        )

    def test_discord_fake_nitro_emoji_embed_is_not_a_media_card(self):
        adapter = DiscordAdapter()
        emoji_url = "https://cdn.discordapp.com/emojis/1551840651564425257.webp?size=48&name=catevilplan&lossless=true"
        message = {
            "content": f"[catevilplan]({emoji_url})",
            "embeds": [
                {
                    "type": "image",
                    "url": emoji_url,
                    "thumbnail": {"url": emoji_url + "&format=jpeg"},
                },
                {
                    "type": "link",
                    "url": "https://example.com/story",
                    "thumbnail": {"url": "https://example.com/thumb.png"},
                },
            ],
        }
        media = adapter._media(message)
        self.assertEqual([entry["kind"] for entry in media], ["link"])
        self.assertEqual(media[0]["url"], "https://example.com/story")

    def test_discord_video_embed_uses_the_playable_proxy(self):
        adapter = DiscordAdapter()
        page = "https://www.kkinstagram.com/reel/DfrsxRNI9OU/?exln=abc"
        proxy = "https://images-ext-1.discordapp.net/external/x/https/www.kkinstagram.com/reel/x/"
        media = adapter._media(
            {
                "embeds": [
                    {
                        "type": "video",
                        "url": page,
                        "video": {
                            "url": page,
                            "proxy_url": proxy,
                            "content_type": "video/mp4",
                            "width": 720,
                            "height": 1280,
                        },
                    }
                ]
            }
        )
        self.assertEqual(len(media), 1)
        self.assertEqual(media[0]["kind"], "video")
        self.assertEqual(media[0]["url"], proxy)
        self.assertEqual(media[0]["external_url"], page)
        self.assertEqual(media[0]["mime"], "video/mp4")

    def test_discord_audio_attachments_are_inline_playable(self):
        adapter = DiscordAdapter()
        media = adapter._media(
            {
                "attachments": [
                    {
                        "filename": "voice-message.ogg",
                        "url": "https://cdn.test/voice-message.ogg",
                        "size": 12345,
                        "duration_secs": 3.5,
                    },
                    {
                        "filename": "song.flac",
                        "content_type": "audio/flac",
                        "url": "https://cdn.test/song.flac",
                        "size": 23456,
                    },
                ]
            }
        )
        self.assertEqual([entry["kind"] for entry in media], ["audio", "audio"])
        self.assertEqual(media[0]["url"], "https://cdn.test/voice-message.ogg")
        self.assertEqual(media[0]["duration_ms"], 3500)
        self.assertEqual(media[1]["mime"], "audio/flac")

    def test_discord_service_emoji_embed_is_not_a_media_card(self):
        adapter = DiscordAdapter()
        message = {
            "embeds": [
                {
                    "type": "image",
                    "url": "https://media.discordapp.net/emojis/42.gif?size=48",
                }
            ]
        }
        self.assertEqual(adapter._media(message), [])

    def test_discord_fetch_is_serializable(self):
        import json

        class FakeConfig:
            def __init__(self, data):
                self.data = data

            def source(self, source_id):
                return self.data

            def setting(self, path, default=None):
                return default

        config = FakeConfig({"user_token": "token"})
        adapter = DiscordAdapter()
        messages = [
            {"id": "1", "type": 0, "timestamp": "2026-01-01T10:00:00Z", "author": {"id": "u1", "username": "a"}, "content": "first"},
            {"id": "2", "type": 0, "timestamp": "2026-01-01T10:01:00Z", "author": {"id": "u1", "username": "a"}, "content": "second"},
        ]
        with patch.object(adapter, "_messages", return_value=messages), patch.object(adapter, "_self_id", return_value=""):
            items = adapter.fetch({"id": "discord/default/dm_c1", "extra": {"account": "default", "channel_id": "c1"}}, config)
        json.dumps(items)
        self.assertEqual(items[0]["stats"]["comments"], 0)
        self.assertEqual(items[0]["body"], "first\nsecond")
        self.assertEqual(items[0]["body_segments"], ["first", "second"])

    def test_discord_feed_preview_uses_the_last_comments(self):
        class FakeConfig:
            def __init__(self):
                self.data = {"user_token": "token"}

            def source(self, source_id):
                return self.data

            def setting(self, path, default=None):
                return default

        config = FakeConfig()
        adapter = DiscordAdapter()
        messages = [
            {"id": "1", "type": 0, "timestamp": "2026-01-01T10:00:00Z", "author": {"id": "u1", "username": "a"}, "content": "first"},
            {"id": "2", "type": 0, "timestamp": "2026-01-01T10:01:00Z", "author": {"id": "u2", "username": "b"}, "content": "reply one"},
            {"id": "3", "type": 0, "timestamp": "2026-01-01T10:02:00Z", "author": {"id": "u1", "username": "a"}, "content": "reply two"},
            {"id": "4", "type": 0, "timestamp": "2026-01-01T10:03:00Z", "author": {"id": "u2", "username": "b"}, "content": "reply three"},
            {"id": "5", "type": 0, "timestamp": "2026-01-01T10:04:00Z", "author": {"id": "u1", "username": "a"}, "content": "reply four"},
        ]
        with patch.object(adapter, "_messages", return_value=messages), patch.object(adapter, "_self_id", return_value=""):
            items = adapter.fetch({"id": "discord/default/dm_c1", "extra": {"account": "default", "channel_id": "c1"}}, config)
        self.assertEqual(items[0]["comment_count"], 4)
        self.assertEqual(
            [comment["body"] for comment in items[0]["comments_preview"]],
            ["reply two", "reply three", "reply four"],
        )

    def test_discord_media_keeps_its_position_in_a_group(self):
        adapter = DiscordAdapter()
        messages = [
            {"id": "1", "type": 0, "timestamp": "2026-01-01T10:00:00Z", "author": {"id": "u1", "username": "a"}, "content": "root"},
            {
                "id": "2",
                "type": 0,
                "timestamp": "2026-01-01T10:01:00Z",
                "author": {"id": "u1", "username": "a"},
                "content": "",
                "attachments": [{"filename": "a.png", "content_type": "image/png", "url": "https://cdn.test/a.png", "proxy_url": "https://cdn.test/a.png"}],
            },
            {"id": "3", "type": 0, "timestamp": "2026-01-01T10:02:00Z", "author": {"id": "u1", "username": "a"}, "content": "after image"},
            {"id": "4", "type": 0, "timestamp": "2026-01-01T10:03:00Z", "author": {"id": "u1", "username": "a"}, "content": "more text"},
        ]
        groups = adapter._group(messages, "c1", {"id": "discord/channel_c1", "extra": {}}, 7200, None)
        self.assertEqual(len(groups), 1)
        root, comments = groups[0]
        self.assertEqual(root["body"], "root\nafter image\nmore text")
        self.assertEqual(root["body_segments"], ["root", "", "after image", "more text"])
        self.assertEqual([len(group) for group in (root.get("ref") or {}).get("segment_media") or []], [0, 1, 0, 0])
        self.assertEqual(len(comments), 0)
        self.assertEqual(model.message_count([root]), 4)

    def test_discord_grouped_comments_count_individual_messages(self):
        class FakeConfig:
            def __init__(self):
                self.data = {"user_token": "token"}

            def source(self, source_id):
                return self.data

            def setting(self, path, default=None):
                return default

        config = FakeConfig()
        adapter = DiscordAdapter()
        messages = [
            {"id": "1", "type": 0, "timestamp": "2026-01-01T10:00:00Z", "author": {"id": "u1", "username": "a"}, "content": "root"},
            {"id": "2", "type": 0, "timestamp": "2026-01-01T10:01:00Z", "author": {"id": "u2", "username": "b"}, "content": "group one"},
            {"id": "3", "type": 0, "timestamp": "2026-01-01T10:02:00Z", "author": {"id": "u2", "username": "b"}, "content": "group two"},
            {"id": "4", "type": 0, "timestamp": "2026-01-01T10:03:00Z", "author": {"id": "u3", "username": "c"}, "content": "reply"},
        ]
        with patch.object(adapter, "_messages", return_value=messages), patch.object(adapter, "_self_id", return_value=""):
            items = adapter.fetch({"id": "discord/default/dm_c1", "extra": {"account": "default", "channel_id": "c1"}}, config)
        self.assertEqual(items[0]["comment_count"], 3)
        self.assertEqual(len(items[0]["comments_preview"]), 2)

    def test_discord_comment_reactions_are_exposed(self):
        class FakeConfig:
            paths = None

            def source(self, source_id):
                return {}

            def setting(self, name, default=None):
                return default

        adapter = DiscordAdapter()
        root = model.item(
            "discord/c1/1",
            "discord",
            model.author("u1", "a", "A", "", ""),
            "root",
            "2026-01-01T10:00:00Z",
            ref={"channel_id": "c1"},
        )
        message = {
            "id": "2",
            "type": 0,
            "timestamp": "2026-01-01T10:01:00Z",
            "author": {"id": "u2", "username": "b"},
            "content": "reply",
            "reactions": [
                {"count": 2, "me": True, "emoji": {"id": None, "name": "👍"}},
                {"count": 3, "me": False, "emoji": {"id": "123", "name": "cat", "animated": False}},
            ],
        }
        value = adapter._comment(message, root, {"id": "discord/c1", "extra": {}}, False, FakeConfig())
        self.assertEqual(value["reactions"][0]["emoji"], "👍")
        self.assertEqual(value["reactions"][0]["count"], 2)
        self.assertTrue(value["reactions"][0]["me"])
        self.assertEqual(value["reactions"][1]["id"], "123")
        self.assertIn("cdn.discordapp.com/emojis/123", value["reactions"][1]["image"])

    def test_discord_dm_presence_is_available_when_cached(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paths = Paths(
                config=root / "config.toml",
                cache=root / "cache",
                state=root / "state",
                repo=Path("."),
            )
            live.write_marker(paths, "a", self_id="me", pid=os.getpid(), started_at=time.time())
            live.set_dm_recipients(paths, "a", {"c1": "u1"})
            live.set_presence(paths, "a", "u1", "idle")

            class FakeConfig:
                def source(self, source_id):
                    return {}

                def setting(self, name, default=None):
                    return default

            config = FakeConfig()
            config.paths = paths
            adapter = DiscordAdapter()
            self.assertEqual(adapter.presence_for("c1", "a", config), "idle")
            self.assertEqual(adapter.presence_for("c2", "a", config), "")

    def test_discord_emoji_links_are_split_out(self):
        one = "https://cdn.discordapp.com/emojis/123.png?size=64"
        two = "https://cdn.discordapp.com/emojis/456.webp?size=48&name=wave"
        text, links = _split_emoji_links(f"hello {one} world {two}")
        self.assertEqual(text, "hello world")
        self.assertEqual(links, [one, two])
        text, links = _split_emoji_links(f"{one}\n{two}")
        self.assertEqual(text, "")
        self.assertEqual(links, [one, two])
        # Ordinary images and links are not emoji.
        plain, links = _split_emoji_links("see https://example.com/pic.png")
        self.assertEqual(plain, "see https://example.com/pic.png")
        self.assertEqual(links, [])

    def test_x_browser_streams_are_default_and_read_only(self):
        class BrowserConfig:
            paths = None

            def source(self, source_id):
                return {"browser_cdp": "http://127.0.0.1:9223"} if source_id == "twitter" else {}

            def setting(self, path, default=None):
                return default

        adapter = TwitterAdapter()
        config = BrowserConfig()
        self.assertEqual(adapter.configured(config), (True, "browser session — read-only, no API credits"))
        streams = adapter.streams(config)
        home = [stream for stream in streams if stream["id"] == "twitter/home"][0]
        self.assertTrue(home["default_selected"])
        self.assertFalse(adapter.capabilities(config)["like"])

    def test_x_browser_self_reply_is_a_comment_not_a_post(self):
        values = [
            {
                "id": "2",
                "status": "https://x.com/me/status/2",
                "created": "2026-01-01T00:05:00Z",
                "name": "Me",
                "handle": "me",
                "text": "reply",
                "photos": [],
                "selfReply": True,
                "stats": {},
            },
            {
                "id": "1",
                "status": "https://x.com/me/status/1",
                "created": "2026-01-01T00:00:00Z",
                "name": "Me",
                "handle": "me",
                "text": "root",
                "photos": [],
                "stats": {"replies": 1},
            },
        ]
        items = x_browser._items(values, {"id": "twitter/home"}, None)
        self.assertEqual([item["id"] for item in items], ["twitter/1"])
        self.assertEqual(items[0]["kind"], "thread")
        self.assertEqual(items[0]["comments_preview"][0]["body"], "reply")
        self.assertEqual(items[0]["comment_count"], 1)

    def test_x_parent_tweet_becomes_a_root_item(self):
        info = {
            "parent_id": "9",
            "parent": {
                "id_str": "9",
                "created_at": "2026-01-01T08:00:00Z",
                "text": "the root",
                "favorite_count": 4,
                "reply_count": 2,
                "user": {"id_str": "u1", "screen_name": "me", "name": "Me"},
                "photos": [],
            },
        }
        item = x_browser._parent_item(info, {"id": "twitter/home"}, None)
        self.assertEqual(item["id"], "twitter/9")
        self.assertEqual(item["body"], "the root")
        self.assertEqual(item["url"], "https://x.com/me/status/9")
        self.assertEqual(item["stats"]["likes"], 4)

    def test_x_connector_groups_a_reply_without_reply_text(self):
        values = [
            {
                "id": "20",
                "status": "https://x.com/me/status/20",
                "created": "2026-01-01T10:00:00Z",
                "name": "Me",
                "handle": "me",
                "text": "second part",
                "photos": [],
                "threaded": True,
                "stats": {},
            },
            {
                "id": "10",
                "status": "https://x.com/me/status/10",
                "created": "2026-01-01T09:00:00Z",
                "name": "Me",
                "handle": "me",
                "text": "first part",
                "photos": [],
                "stats": {},
            },
        ]
        items = x_browser._items(values, {"id": "twitter/home"}, None)
        self.assertEqual([item["id"] for item in items], ["twitter/10"])
        self.assertEqual(items[0]["kind"], "thread")
        self.assertEqual(items[0]["comments_preview"][0]["body"], "second part")

    def test_x_connector_without_a_neighbour_stays_a_post(self):
        values = [
            {
                "id": "30",
                "status": "https://x.com/me/status/30",
                "created": "2026-01-01T10:00:00Z",
                "name": "Me",
                "handle": "me",
                "text": "reply elsewhere",
                "photos": [],
                "threaded": True,
                "stats": {},
            },
            {
                "id": "25",
                "status": "https://x.com/other/status/25",
                "created": "2026-01-01T09:30:00Z",
                "name": "Other",
                "handle": "other",
                "text": "someone else",
                "photos": [],
                "stats": {},
            },
        ]
        items = x_browser._items(values, {"id": "twitter/home"}, None)
        self.assertEqual([item["id"] for item in items], ["twitter/30", "twitter/25"])

    def test_x_own_commentary_attaches_to_the_post_it_answers(self):
        values = [
            {
                "id": "3",
                "status": "https://x.com/me/status/3",
                "created": "2026-01-01T01:00:00Z",
                "name": "Me",
                "handle": "me",
                "text": "commentary",
                "photos": [],
                "own": True,
                "replyTo": "other",
                "stats": {},
            },
            {
                "id": "2",
                "status": "https://x.com/other/status/2",
                "created": "2026-01-01T00:30:00Z",
                "name": "Other",
                "handle": "other",
                "text": "original",
                "photos": [],
                "stats": {"replies": 1},
            },
            {
                "id": "1",
                "status": "https://x.com/me/status/1",
                "created": "2026-01-01T00:00:00Z",
                "name": "Me",
                "handle": "me",
                "text": "mine",
                "photos": [],
                "stats": {},
            },
        ]
        items = x_browser._items(values, {"id": "twitter/home"}, None)
        self.assertEqual([item["id"] for item in items], ["twitter/2", "twitter/1", "twitter/3"])
        parent = next(item for item in items if item["id"] == "twitter/2")
        self.assertEqual(parent["kind"], "thread")
        self.assertEqual(parent["comments_preview"][0]["body"], "commentary")
        self.assertEqual(parent["comment_count"], 1)
        own = next(item for item in items if item["id"] == "twitter/3")
        self.assertTrue((own.get("extra") or {}).get("own"))

    def test_x_own_commentary_without_a_parent_is_still_a_post(self):
        values = [
            {
                "id": "9",
                "status": "https://x.com/me/status/9",
                "created": "2026-01-01T01:00:00Z",
                "name": "Me",
                "handle": "me",
                "text": "commentary with no parent on the page",
                "photos": [],
                "own": True,
                "replyTo": "gone",
                "stats": {},
            }
        ]
        items = x_browser._items(values, {"id": "twitter/home"}, None)
        self.assertEqual([item["id"] for item in items], ["twitter/9"])
        self.assertTrue((items[0].get("extra") or {}).get("own"))

    def test_discord_expired_attachment_urls_are_resigned(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paths = Paths(
                config=root / "config.toml",
                cache=root / "cache",
                state=root / "state",
                repo=Path("."),
            )
            now = time.time()
            slug, channel = "a", "c1"
            live.write_marker(paths, slug, self_id="me", pid=os.getpid(), started_at=now)
            expired = "https://media.discordapp.net/attachments/1/2/a.png?ex=00000001&is=00000001&hm=x"
            stale = {
                "id": "10",
                "timestamp": model.iso(model.utcnow()),
                "author": {"id": "u1", "username": "a"},
                "content": "old",
                "attachments": [{"url": expired, "proxy_url": expired}],
            }
            live.seed(paths, slug, channel, [stale])
            fresh = "https://media.discordapp.net/attachments/1/2/a.png?ex=ffffffff&is=ffffffff&hm=y"

            def fake_get(path, config, params=None, account=None):
                updated = dict(stale)
                updated["attachments"] = [{"url": fresh, "proxy_url": fresh}]
                return [updated]

            class FakeConfig:
                def __init__(self):
                    self.paths = paths

                def source(self, source_id):
                    return {"user_token": "t"}

                def setting(self, name, default=None):
                    return default

            adapter = DiscordAdapter()
            with patch.object(adapter, "_get", side_effect=fake_get):
                messages = adapter._messages(channel, FakeConfig(), 100, account={"_slug": slug})
            self.assertEqual(messages[-1]["attachments"][0]["url"], fresh)
            self.assertGreater(live.channel_record(paths, slug, channel).get("resigned_at") or 0, 0)

    def test_x_browser_values_become_normal_items(self):
        values = [
            {
                "id": "123",
                "status": "https://x.com/user/status/123",
                "created": "2026-11-14T12:00:00.000Z",
                "name": "User",
                "handle": "user",
                "avatar": "https://example.com/a.jpg",
                "text": "hello",
                "photos": [{"url": "https://example.com/p.jpg", "alt": "pic"}],
                "stats": {
                    "likes": {"value": "1.2", "suffix": "K"},
                    "replies": {"value": "3", "suffix": ""},
                    "reposts": {"value": "2", "suffix": ""},
                    "views": {"value": "4", "suffix": "M"},
                },
            }
        ]
        items = x_browser._items(values, {"id": "twitter/home"}, None)
        self.assertEqual(items[0]["id"], "twitter/123")
        self.assertEqual(items[0]["author"]["handle"], "user")
        self.assertEqual(items[0]["media"][0]["kind"], "image")
        self.assertEqual(items[0]["stats"]["likes"], 1200)
        self.assertEqual(items[0]["stats"]["score"], 4_000_000)
        self.assertTrue(items[0]["ref"]["browser"])

    def test_oauth_user_tokens_drive_x_and_youtube_requests(self):
        class OAuthConfig:
            paths = None

            def source(self, source_id):
                if source_id == "twitter":
                    return {"user_token": "x-access"}
                if source_id == "youtube":
                    return {"oauth_access_token": "yt-access"}
                return {}

            def setting(self, path, default=None):
                return default

        config = OAuthConfig()
        x = TwitterAdapter()
        self.assertTrue(x.configured(config)[0])
        self.assertEqual(x._bearer(config), "x-access")
        self.assertEqual(x._user_token(config), "x-access")

        yt = YouTubeAdapter()
        self.assertTrue(yt.configured(config)[0])
        self.assertTrue(yt._api_ready(config))
        with patch("lucid_social.adapters.youtube.http.get_json", return_value={}) as get:
            yt._api("videos", {"part": "snippet"}, config)
        headers = get.call_args.kwargs.get("headers") or {}
        self.assertEqual(headers.get("Authorization"), "Bearer yt-access")
        self.assertNotIn("key=", get.call_args.args[0])

    def test_discord_duplicate_split_emoji_comment_is_dropped(self):
        one = "https://cdn.discordapp.com/emojis/123.webp?size=48&name=wave&lossless=true"
        two = "https://cdn.discordapp.com/emojis/456.webp?size=48&name=cat&lossless=true"
        root = {"body": f"hello\n{one}\n{two}", "author": {"id": "u1"}}
        duplicate = {
            "body": "https://cdn.discordapp.com/emojis/123.png?size=64\nhttps://cdn.discordapp.com/emojis/456.png?size=64",
            "author": {"id": "u1"},
        }
        self.assertEqual(_drop_duplicate_emoji_comments(root, [duplicate]), [])
        extra = {"body": "https://cdn.discordapp.com/emojis/999.png?size=64", "author": {"id": "u1"}}
        self.assertEqual(_drop_duplicate_emoji_comments(root, [duplicate, extra]), [extra])
        # A root without the emoji keeps the split message so it is not lost.
        self.assertEqual(_drop_duplicate_emoji_comments({"body": "hello", "author": {"id": "u1"}}, [duplicate]), [duplicate])
        other_author = {"body": duplicate["body"], "author": {"id": "u2"}}
        self.assertEqual(_drop_duplicate_emoji_comments(root, [other_author]), [other_author])
        late = dict(duplicate, created_at="2026-11-13T21:30:00Z")
        timed_root = dict(root, created_at="2026-11-13T20:45:00Z")
        self.assertEqual(_drop_duplicate_emoji_comments(timed_root, [late]), [late])
        # Emoji that is part of a real message is not a duplicate.
        mixed = {"body": f"still here {one}", "author": {"id": "u1"}}
        self.assertEqual(_drop_duplicate_emoji_comments(root, [mixed]), [mixed])

    def test_discord_extension_does_not_recount_the_same_second(self):
        class FakeConfig:
            paths = None

            def source(self, source_id):
                return {}

            def setting(self, path, default=None):
                return default

        adapter = DiscordAdapter()
        previous = model.item(
            "discord/c1/1",
            "discord",
            model.author("u1", "a", "A", "", ""),
            "first",
            "2026-01-01T10:00:00Z",
            ref={"channel_id": "c1", "message_id": "1", "message_ids": ["1"]},
            extra={"latest": {"id": "discord/c1/2", "created_at": "2026-01-01T10:00:01Z", "author": {"id": "u2"}}},
        )
        previous["comment_count"] = 1
        messages = [
            {"id": "2", "type": 0, "timestamp": "2026-01-01T10:00:01.900000+00:00", "author": {"id": "u2", "username": "b"}, "content": "already seen"},
            {"id": "3", "type": 0, "timestamp": "2026-01-01T10:00:02.100000+00:00", "author": {"id": "u1", "username": "a"}, "content": "new"},
        ]
        groups = adapter._continue_groups(previous, messages, "c1", {"id": "discord/channel_c1", "extra": {}}, 7200, FakeConfig(), None, "", set())
        self.assertEqual(len(groups), 1)
        root, _ = groups[0]
        self.assertEqual(root["comment_count"], 2)

    def test_discord_continuation_extends_the_existing_root(self):
        class FakeConfig:
            paths = None

            def source(self, source_id):
                return {}

            def setting(self, path, default=None):
                return default

        adapter = DiscordAdapter()
        previous = model.item(
            "discord/c1/1",
            "discord",
            model.author("u1", "a", "A", "", ""),
            "first",
            "2026-01-01T10:00:00Z",
            ref={"channel_id": "c1", "message_id": "1", "message_ids": ["1"]},
            extra={"latest": {"created_at": "2026-01-01T10:00:00Z", "author": {"id": "u1"}}},
        )
        previous["comment_count"] = 0
        messages = [
            {"id": "2", "type": 0, "timestamp": "2026-01-01T10:01:00Z", "author": {"id": "u2", "username": "b"}, "content": "second"},
            {"id": "3", "type": 0, "timestamp": "2026-01-01T10:02:00Z", "author": {"id": "u1", "username": "a"}, "content": "third"},
        ]
        stream = {"id": "discord/channel_c1", "extra": {}}
        groups = adapter._continue_groups(previous, messages, "c1", stream, 7200, FakeConfig(), None, "", set())
        self.assertEqual(len(groups), 1)
        root, comments = groups[0]
        self.assertEqual(root["id"], "discord/c1/1")
        self.assertEqual(root["comment_count"], 2)
        self.assertEqual(root["extra"]["latest"]["created_at"], "2026-01-01T10:02:00Z")
        self.assertEqual([c["body"] for c in root["comments_preview"]], ["second", "third"])
        self.assertEqual(comments, [])

    def test_discord_continuation_after_window_starts_a_new_root(self):
        class FakeConfig:
            paths = None

            def source(self, source_id):
                return {}

            def setting(self, path, default=None):
                return default

        adapter = DiscordAdapter()
        previous = model.item(
            "discord/c1/1",
            "discord",
            model.author("u1", "a", "A", "", ""),
            "first",
            "2026-01-01T10:00:00Z",
            ref={"channel_id": "c1", "message_id": "1", "message_ids": ["1"]},
            extra={"latest": {"created_at": "2026-01-01T10:00:00Z", "author": {"id": "u1"}}},
        )
        messages = [
            {"id": "2", "type": 0, "timestamp": "2026-01-01T13:00:00Z", "author": {"id": "u2", "username": "b"}, "content": "later"},
        ]
        stream = {"id": "discord/channel_c1", "extra": {}}
        groups = adapter._continue_groups(previous, messages, "c1", stream, 7200, FakeConfig(), None, "", set())
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0][0]["id"], "discord/c1/2")

    def test_discord_multi_author_conversation_groups_together(self):
        adapter = DiscordAdapter()
        messages = [
            {"id": "1", "type": 0, "timestamp": "2026-01-01T10:00:00Z", "author": {"id": "u1", "username": "a"}, "content": "first"},
            {"id": "2", "type": 0, "timestamp": "2026-01-01T10:01:00Z", "author": {"id": "u2", "username": "b"}, "content": "reply"},
            {"id": "3", "type": 0, "timestamp": "2026-01-01T10:02:00Z", "author": {"id": "u1", "username": "a"}, "content": "again"},
        ]
        groups = adapter._group(messages, "c1", {"id": "discord/channel_c1", "extra": {}}, 420, None)
        self.assertEqual(len(groups), 1)
        root, comments = groups[0]
        self.assertEqual(root["body"], "first")
        self.assertEqual([c["body"] for c in comments], ["reply", "again"])

    def test_discord_own_messages_stay_in_comments(self):
        adapter = DiscordAdapter()
        messages = [
            {"id": "1", "type": 0, "timestamp": "2026-01-01T10:00:00Z", "author": {"id": "u1", "username": "a"}, "content": "other root"},
            {"id": "2", "type": 0, "timestamp": "2026-01-01T10:01:00Z", "author": {"id": "me", "username": "me"}, "content": "mine first"},
            {"id": "3", "type": 0, "timestamp": "2026-01-01T10:02:00Z", "author": {"id": "u1", "username": "a"}, "content": "other reply"},
        ]
        groups = adapter._group(messages, "c1", {"id": "discord/channel_c1", "extra": {}}, 420, None, self_id="me")
        self.assertEqual(len(groups), 1)
        root, comments = groups[0]
        self.assertEqual(root["body"], "other root")
        self.assertEqual([c["body"] for c in comments], ["mine first", "other reply"])

    def test_discord_own_message_after_a_gap_starts_a_root(self):
        adapter = DiscordAdapter()
        messages = [
            {"id": "1", "type": 0, "timestamp": "2026-01-01T10:00:00Z", "author": {"id": "u1", "username": "a"}, "content": "older root"},
            {"id": "2", "type": 0, "timestamp": "2026-01-01T13:00:00Z", "author": {"id": "me", "username": "me"}, "content": "my new block"},
        ]
        groups = adapter._group(messages, "c1", {"id": "discord/channel_c1", "extra": {}}, 7200, None, self_id="me")
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[1][0]["body"], "my new block")

    def test_discord_mentions_use_display_names(self):
        adapter = DiscordAdapter()
        message = {
            "content": "hi <@123> and <@!456>, <@&789> stays",
            "mentions": [
                {"id": "123", "username": "alice", "global_name": "Alice"},
                {"id": "456", "username": "bob"},
            ],
        }
        self.assertEqual(adapter._content(message), "hi @Alice and @bob, <@&789> stays")

    def test_discord_comment_replies_only_when_explicit(self):
        class FakeConfig:
            def __init__(self, data):
                self.data = data

            def source(self, source_id):
                return self.data

            def setting(self, path, default=None):
                return default

        adapter = DiscordAdapter()
        config = FakeConfig({"user_token": "token"})
        item = {"id": "discord/c/1", "ref": {"channel_id": "c", "message_id": "1", "account": "default"}}
        with patch("lucid_social.adapters.discord.http.post_json", return_value={"id": "2", "content": "hi", "author": {"id": "me"}}) as post:
            adapter.post_comment(item, "hi", config, reply_to="discord/c/999")
        payload = post.call_args.args[1]
        self.assertEqual(payload["message_reference"]["message_id"], "999")
        self.assertEqual(payload["message_reference"]["channel_id"], "c")

        with patch("lucid_social.adapters.discord.http.post_json", return_value={"id": "3", "content": "root reply", "author": {"id": "me"}}) as post:
            adapter.post_comment(item, "root reply", config)
        payload = post.call_args.args[1]
        self.assertNotIn("message_reference", payload)

    def test_discord_thread_messages_page_forward_to_latest(self):
        adapter = DiscordAdapter()
        messages = [{"id": "1", "timestamp": "2026-01-01T00:00:00Z", "content": "root"}]
        calls = []

        def fake_get(path, config, params=None, account=None):
            calls.append(dict(params or {}))
            if (params or {}).get("after") == "1":
                return [{"id": "2", "timestamp": "2026-01-01T00:10:00Z", "content": "newest"}]
            return []

        with patch.object(adapter, "_get", side_effect=fake_get):
            out = adapter._forward_to_latest("c1", messages, "2026-01-01T00:05:00Z", None, {})
        self.assertEqual([value["id"] for value in out], ["1", "2"])
        self.assertEqual(calls[0]["after"], "1")

    def test_discord_group_sorts_messages_before_grouping(self):
        adapter = DiscordAdapter()
        messages = [
            {"id": "2", "type": 0, "timestamp": "2026-01-01T10:00:02+00:00", "author": {"id": "u1", "username": "a"}, "content": "late"},
            {"id": "1", "type": 0, "timestamp": "2026-01-01T10:00:01+00:00", "author": {"id": "u1", "username": "a"}, "content": "early"},
        ]
        groups = adapter._group(messages, "c1", {"id": "discord/channel_c1", "extra": {}}, 420, None)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0][0]["body"], "early\nlate")
        self.assertEqual(groups[0][0]["body_segments"], ["early", "late"])

    def test_discord_group_segments_keep_each_message_id(self):
        adapter = DiscordAdapter()
        messages = [
            {"id": "1", "type": 0, "timestamp": "2026-01-01T10:00:01+00:00", "author": {"id": "u1", "username": "a"}, "content": "first"},
            {"id": "2", "type": 0, "timestamp": "2026-01-01T10:00:02+00:00", "author": {"id": "u2", "username": "b"}, "content": "answer", "message_reference": {"message_id": "1"}},
            {"id": "3", "type": 0, "timestamp": "2026-01-01T10:00:03+00:00", "author": {"id": "u1", "username": "a"}, "content": "next"},
            {
                "id": "4",
                "type": 0,
                "timestamp": "2026-01-01T10:00:04+00:00",
                "author": {"id": "u2", "username": "b"},
                "content": "",
                "attachments": [
                    {"id": "a1", "filename": "x.png", "url": "https://cdn.test/x.png", "content_type": "image/png", "size": 10}
                ],
            },
        ]
        groups = adapter._group(messages, "c1", {"id": "discord/channel_c1", "extra": {}}, 420, None)
        root, comments = groups[0]
        self.assertEqual(root["body_segments"], ["first"])
        self.assertEqual((root.get("ref") or {}).get("segment_ids"), ["1"])
        self.assertEqual(len(comments), 3)
        self.assertEqual((comments[0].get("ref") or {}).get("segment_ids"), ["2"])
        self.assertEqual((comments[1].get("ref") or {}).get("segment_ids"), ["3"])
        # A media-only message still owns a slot, so the thread expands it
        # instead of dropping it as an empty segment.
        self.assertEqual(comments[2]["body_segments"], [""])
        self.assertEqual((comments[2].get("ref") or {}).get("segment_ids"), ["4"])
        self.assertEqual(len(comments[2].get("media") or []), 1)

    def test_discord_nested_preview_rows_keep_the_outer_group(self):
        from lucid_social.adapters.discord import _drop_covered_rows

        rows = [
            {"id": "a", "ref": {"message_ids": ["1", "2", "3"]}, "body": "one\ntwo\nthree"},
            {"id": "b", "ref": {"message_ids": ["2", "3"]}, "body": "two\nthree"},
            {"id": "c", "ref": {"message_ids": ["3"]}, "body": "three"},
            {"id": "d", "ref": {"message_ids": ["4"]}, "body": "unrelated"},
        ]
        kept = [row["id"] for row in _drop_covered_rows(rows)]
        self.assertEqual(kept, ["a", "d"])

    def test_discord_split_emoji_messages_join_the_echo(self):
        class FakeConfig:
            def __init__(self, data):
                self.data = data

            def source(self, source_id):
                return self.data

            def setting(self, path, default=None):
                return default

        adapter = DiscordAdapter()
        config = FakeConfig({"user_token": "token"})
        item = {"id": "discord/c/1", "ref": {"channel_id": "c", "message_id": "1", "account": "default"}}
        emoji = "https://cdn.discordapp.com/emojis/123.webp?size=48"
        replies = [
            {"id": "100", "content": "hello", "author": {"id": "me"}},
            {"id": "101", "content": emoji, "author": {"id": "me"}},
        ]
        with patch("lucid_social.adapters.discord.http.post_json", side_effect=replies) as post:
            comment = adapter.post_comment(item, "hello " + emoji, config)
        self.assertEqual(post.call_count, 2)
        self.assertIn(emoji, comment["body"])
        self.assertEqual(comment["ref"]["message_ids"], ["100", "101"])

    def test_discord_marked_sent_message_becomes_a_root(self):
        class FakeConfig:
            def __init__(self, data):
                self.data = data

            def source(self, source_id):
                return self.data

            def setting(self, path, default=None):
                return default

        adapter = DiscordAdapter()
        config = FakeConfig({"user_token": "token"})
        messages = [
            {"id": "1", "type": 0, "timestamp": "2026-01-01T10:00:00Z", "author": {"id": "me", "username": "me"}, "content": "mine"},
            {"id": "2", "type": 0, "timestamp": "2026-01-01T10:01:00Z", "author": {"id": "u2", "username": "b"}, "content": "reply"},
        ]
        groups = adapter._group(messages, "c1", {"id": "discord/channel_c1", "extra": {}}, 7200, config, self_id="me", roots={"1"})
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0][0]["body"], "mine")
        self.assertEqual([c["body"] for c in groups[0][1]], ["reply"])

    def test_discord_delete_removes_every_message_in_a_group(self):
        class FakeConfig:
            def __init__(self, data):
                self.data = data

            def source(self, source_id):
                return self.data

            def setting(self, path, default=None):
                return default

        adapter = DiscordAdapter()
        config = FakeConfig({"user_token": "token"})
        item = {"id": "discord/c/1", "ref": {"channel_id": "c", "message_id": "1", "message_ids": ["1", "2"], "account": "default"}}
        with patch("lucid_social.adapters.discord.http.delete") as delete:
            adapter.delete(item, config)
        self.assertEqual(delete.call_count, 2)

    def test_discord_comment_uploads_attachments(self):
        class FakeConfig:
            def __init__(self, data):
                self.data = data

            def source(self, source_id):
                return self.data

            def setting(self, path, default=None):
                return default

        adapter = DiscordAdapter()
        config = FakeConfig({"user_token": "token"})
        item = {"id": "discord/c/1", "ref": {"channel_id": "c", "message_id": "1", "account": "default"}}
        handle = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        handle.write(b"PNGDATA")
        handle.close()
        self.addCleanup(Path(handle.name).unlink)
        with patch("lucid_social.adapters.discord.http.post_multipart", return_value={"id": "4", "content": "hi", "author": {"id": "me"}}) as post:
            adapter.post_comment(item, "hi", config, images=[handle.name])
        fields = post.call_args.args[1]
        files = post.call_args.args[2]
        self.assertIn("payload_json", fields)
        self.assertEqual(files[0][0], "files[0]")
        self.assertTrue(files[0][1].endswith(".png"))
        self.assertEqual(files[0][3], "image/png")

    def test_discord_opens_local_instance_at_message(self):
        class FakeConfig:
            def __init__(self, data):
                self.data = data

            def source(self, source_id):
                return self.data

            def setting(self, path, default=None):
                return default

        adapter = DiscordAdapter()
        config = FakeConfig({"user_token": "token", "local_data_dir": "~/.config/discord-alt1", "local_binary": "/bin/true"})
        item = {
            "id": "discord/c/1",
            "url": "https://discord.com/channels/g/c/1",
            "ref": {"channel_id": "c", "message_id": "1", "account": "default"},
        }
        with patch("lucid_social.adapters.discord.subprocess.Popen") as popen:
            self.assertTrue(adapter.open_item(item, config))
        command = popen.call_args.args[0]
        self.assertIn("discord://-/channels/g/c/1", command)
        self.assertNotIn("--multi-instance", command)
        self.assertEqual(popen.call_args.kwargs["env"]["DISCORD_USER_DATA_DIR"], str(Path.home() / ".config/discord-alt1"))

    def test_duration(self):
        self.assertEqual(_duration_ms("PT1H2M3S"), 3723000)
        self.assertEqual(_duration_ms("PT30S"), 30000)
        self.assertIsNone(_duration_ms(""))


if __name__ == "__main__":
    unittest.main()
