from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

from lucid_social import adapters, model
from lucid_social.adapters.demo import DemoAdapter
from lucid_social.config import Paths, load
from lucid_social.service import (
    SocialService,
    _dedupe_picture_media,
    _notification_text,
    _page_image,
    _poster_url,
)

REPO = Path(__file__).resolve().parents[1]


class ServiceTests(unittest.TestCase):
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
        # The demo adapter is a test fixture now, not a shipped source.
        adapters._ADAPTERS = {"demo": DemoAdapter()}
        self.service = SocialService(load(self.paths))
        # Tests must never post desktop notifications into the real session.
        self.service.notifications = False

    def tearDown(self):
        adapters._ADAPTERS = {}
        self.temp.cleanup()

    def test_streams_lists_fixture_and_selection_is_per_widget(self):
        sources = self.service.streams(refresh=True)
        self.assertEqual([s["id"] for s in sources["sources"]], ["demo"])
        self.assertEqual(len(sources["sources"][0]["streams"]), 4)
        only = self.service.feed(only_streams=["demo/slow"], limit=10)
        self.assertEqual([i["id"] for i in only["items"]], ["demo/slow"])
        excluded = self.service.feed(exclude_streams=["demo/slow"], limit=20)
        self.assertNotIn("demo/slow", [i["id"] for i in excluded["items"]])

    def test_contacts_returns_friends_and_dm_recipients(self):
        class FakeDiscord:
            id = "discord"

            def contacts(self, config, *, account="", guild_id=""):
                return {
                    "schema": "lucid.social/contacts",
                    "schema_version": model.SCHEMA_VERSION,
                    "source": "discord",
                    "people": [model.author("u1", "ame", "ame", "", "")],
                }

        with patch.dict(adapters._ADAPTERS, {"discord": FakeDiscord()}):
            value = self.service.contacts("discord")
        self.assertEqual(value["schema"], "lucid.social/contacts")
        self.assertEqual(value["people"][0]["id"], "u1")

    def test_presence_reads_the_gateway_map_without_network(self):
        from lucid_social import live

        class FakeDiscord:
            id = "discord"

            def _accounts(self, config):
                return [{"_slug": "cherry"}]

        with patch.dict(adapters._ADAPTERS, {"discord": FakeDiscord()}):
            live.set_presence(self.paths, "cherry", "u1", "idle")
            live.set_presence(self.paths, "cherry", "u2", "offline")
            live.set_dm_recipients(self.paths, "cherry", {"c1": "u1"})
            value = self.service.presence("discord")
        self.assertEqual(value["schema"], "lucid.social/presence")
        self.assertEqual(value["users"], {"u1": "idle", "u2": "offline"})
        self.assertEqual(value["dms"], {"c1": "u1"})

    def test_direct_video_falls_back_to_a_generated_poster(self):
        def fake_run(command, **kwargs):
            Path(command[-1]).write_bytes(b"jpeg")

        with patch("lucid_social.service.subprocess.run", side_effect=fake_run):
            poster = self.service._file_poster(
                "https://cdn.example.test/video.mp4",
                {"left": 1},
            )
        self.assertTrue(poster.startswith("file://"))
        self.assertTrue(poster.endswith(".jpg"))

    def test_sent_video_uses_the_local_paste_for_its_poster(self):
        item = {
            "media": [
                {
                    "kind": "video",
                    "url": "https://cdn.example.test/testvid.mp4",
                    "filename": "testvid.mp4",
                    "thumbnail_url": "",
                }
            ]
        }
        with patch.object(self.service, "_file_poster", return_value="file:///tmp/thumb.jpg"):
            self.service._attach_local_posters(item, ["/tmp/paste/testvid.mp4"])
        self.assertEqual(item["media"][0]["thumbnail_url"], "file:///tmp/thumb.jpg")

    def test_search_finds_indexed_posts_and_channels(self):
        self.service.feed(only_streams=["demo/for_you"], limit=20)
        found = self.service.search("valley", limit=10, include_streams=["demo/for_you"])
        self.assertEqual(found["schema"], "lucid.social/search")
        self.assertGreaterEqual(len(found["items"]), 1)
        self.assertEqual(found["items"][0]["id"], "demo/aurora")
        channels = self.service.search("For you", limit=10, include_streams=["demo/for_you"])["channels"]
        self.assertTrue(any(channel["title"] == "For you" for channel in channels))

    def test_search_pages_back_through_the_index(self):
        self.service.feed(only_streams=["demo/for_you"], limit=20)
        first = self.service.search("the", limit=2, include_streams=["demo/for_you"])
        self.assertEqual(first["mode"], "posts")
        self.assertTrue(first["items"])
        self.assertTrue(first["has_more"])
        self.assertTrue(first["next_before"])
        older = self.service.search(
            "the",
            limit=2,
            before=first["next_before"],
            before_id=first["next_before_id"],
            mode=first["mode"],
            include_streams=["demo/for_you"],
        )
        first_ids = {item["id"] for item in first["items"]}
        older_ids = {item["id"] for item in older["items"]}
        self.assertTrue(older_ids)
        self.assertFalse(first_ids & older_ids)
        self.assertLessEqual(
            max(item["created_at"] for item in older["items"]),
            first["next_before"],
        )

    def test_channel_search_keeps_a_channel_cursor(self):
        self.service.feed(only_streams=["demo/for_you"], limit=20)
        first = self.service.search("For you", limit=20, include_streams=["demo/for_you"])
        self.assertEqual(first["mode"], "channel")
        self.assertTrue(first["items"])
        self.assertTrue(first["has_more"])
        older = self.service.search(
            "For you",
            limit=20,
            before=first["next_before"],
            before_id=first["next_before_id"],
            mode=first["mode"],
            include_streams=["demo/for_you"],
        )
        first_ids = {item["id"] for item in first["items"]}
        older_ids = {item["id"] for item in older["items"]}
        self.assertFalse(first_ids & older_ids)
        self.assertGreaterEqual(first["next_before"], "2000-01-01")

    def test_merge_item_cache_drops_overlapping_discord_roots(self):
        older = {
            "id": "discord/c/2",
            "source": "discord",
            "created_at": "2026-01-01T00:02:00Z",
            "ref": {"message_ids": ["1", "2"]},
        }
        newer = {
            "id": "discord/c/1",
            "source": "discord",
            "created_at": "2026-01-01T00:01:00Z",
            "ref": {"message_ids": ["1", "2", "3"]},
        }
        self.service.store.merge_item_cache("discord/c", [older], 10, keep=10)
        self.service.store.merge_item_cache("discord/c", [newer], 10, keep=10)
        items = self.service.store.item_cache("discord/c")["items"]
        self.assertEqual([item["id"] for item in items], ["discord/c/1"])

    def test_a_comment_is_not_served_as_its_own_root(self):
        items = [
            {"id": "root", "comments_preview": [{"id": "child"}]},
            {"id": "child"},
            {"id": "other"},
        ]
        kept = [item["id"] for item in self.service._drop_promoted_comments(items)]
        self.assertEqual(kept, ["root", "other"])

    def test_playable_cache_rejects_expired_and_ipv6_urls(self):
        fresh = "https://cdn.example.test/v?ip=203.0.113.4&expire=9999999999"
        ipv6 = "https://cdn.example.test/v?ip=2001%3Adb8%3A%3A1&expire=9999999999"
        expired = "https://cdn.example.test/v?ip=203.0.113.4&expire=1"
        self.assertTrue(self.service._playable_fresh(fresh))
        self.assertFalse(self.service._playable_fresh(ipv6))
        self.assertFalse(self.service._playable_fresh(expired))

    def test_reply_to_own_comment_notifies(self):
        class FakeAdapter:
            id = "fake"

            def replies(self, comment, config, limit=20):
                return [
                    model.comment(
                        "fake/reply",
                        comment.get("post_id") or "",
                        model.author("other", "other", "Other", "", ""),
                        "a reply",
                        "2026-01-01T00:01:00Z",
                        parent_id=comment.get("id") or "",
                        ref={"mine": False},
                    )
                ]

        adapters._ADAPTERS = {"demo": DemoAdapter(), "fake": FakeAdapter()}
        self.service.notifications = True
        self.service.store.put_own_comment(
            {
                "id": "fake/own",
                "post_id": "fake/post",
                "source": "fake",
                "created_at": model.iso(),
                "ref": {"mine": True},
            }
        )
        state = self.service.store.notification_state()
        state["replies_initialized"] = True
        state["replies"] = {}
        state["reply_checked_at"] = 0
        self.service.store.save_notification_state(state)
        sent = []
        self.service._send_notification_text = lambda title, body, item_id: sent.append((title, body, item_id))
        self.service._notify_own_comment_replies()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][2], "fake/post")
        self.assertIn("a reply", sent[0][1])

    def test_item_never_previews_itself_as_a_comment(self):
        value = self.service._decorate(
            {
                "id": "demo/self",
                "source": "demo",
                "comments_preview": [{"id": "demo/self", "body": "same"}],
                "comment_count": 1,
                "stats": {"comments": 1},
            }
        )
        self.assertEqual(value["comments_preview"], [])
        self.assertEqual(value["comment_count"], 0)
        self.assertEqual(value["stats"]["comments"], 0)

    def test_cached_hn_items_show_score_as_likes(self):
        value = self.service._decorate(
            {"id": "hackernews/1", "source": "hackernews", "stats": {"likes": None, "score": 12}}
        )
        self.assertEqual(value["stats"]["likes"], 12)
        self.assertEqual(value["stats"]["score"], 12)

    def test_concurrent_sent_items_are_not_lost(self):
        def add(index):
            self.service.store.put_sent_item(
                model.normalize_item(
                    model.item(
                        f"discord/42/{index}",
                        "discord",
                        model.author("me", "me", "Me", "", ""),
                        f"hello {index}",
                        "2026-01-01T00:00:00Z",
                        ref={"mine": True, "account": "a", "channel_id": "42", "guild_id": "7"},
                    )
                )
            )

        threads = [threading.Thread(target=add, args=(index,)) for index in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        stored = (self.service.store.find_item("discord/42/11") or {}).get("id")
        self.assertEqual(stored, "discord/42/11")
        values = (json.loads(self.service.store.sent_path.read_text()) or {}).get("items") or []
        self.assertEqual(len(values), 12)

    def test_overlapping_discord_roots_are_coalesced(self):
        def root(message_id, start, latest, comments, ids=None, channel="1"):
            value = model.item(
                f"discord/{channel}/{message_id}",
                "discord",
                model.author("u", "u", "U", "", ""),
                f"message {message_id}",
                start,
                ref={
                    "channel_id": channel,
                    "message_id": message_id,
                    "message_ids": ids or [message_id],
                },
                extra={"latest": {"created_at": latest}},
            )
            value["comment_count"] = comments
            value["stats"]["comments"] = comments
            return model.normalize_item(value)

        stream_id = "discord/a/dm_1"
        self.service.store.set_item_cache_items(
            stream_id,
            [
                root("1", "2026-01-01T10:00:00Z", "2026-01-01T10:10:00Z", 5),
                # A sliding-window regroup of the same conversation: shares the
                # first message but carries one more.
                root("1", "2026-01-01T10:00:00Z", "2026-01-01T10:20:00Z", 7, ids=["1", "2"]),
                root("3", "2026-01-01T13:00:00Z", "2026-01-01T13:10:00Z", 2),
            ],
        )
        self.assertTrue(self.service._coalesce_discord_stream(stream_id, 7200))
        items = (self.service.store.item_cache(stream_id) or {}).get("items") or []
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["created_at"], "2026-01-01T13:00:00Z")
        self.assertEqual(items[1]["created_at"], "2026-01-01T10:00:00Z")
        self.assertEqual(items[1]["extra"]["latest"]["created_at"], "2026-01-01T10:20:00Z")
        self.assertEqual(items[1]["comment_count"], 7)
        self.assertEqual((items[1].get("ref") or {}).get("message_ids"), ["1", "2"])

    def test_disjoint_discord_threads_are_not_coalesced(self):
        def root(message_id, start, latest, channel="1"):
            value = model.item(
                f"discord/{channel}/{message_id}",
                "discord",
                model.author("u", "u", "U", "", ""),
                f"message {message_id}",
                start,
                ref={"channel_id": channel, "message_id": message_id, "message_ids": [message_id]},
                extra={"latest": {"created_at": latest}},
            )
            return model.normalize_item(value)

        stream_id = "discord/a/dm_2"
        self.service.store.set_item_cache_items(
            stream_id,
            [
                root("1", "2026-01-01T10:00:00Z", "2026-01-01T10:20:00Z"),
                root("2", "2026-01-01T10:05:00Z", "2026-01-01T10:15:00Z"),
            ],
        )
        self.assertFalse(self.service._coalesce_discord_stream(stream_id, 7200))
        items = (self.service.store.item_cache(stream_id) or {}).get("items") or []
        self.assertEqual(len(items), 2)

    def test_x_image_url_with_empty_name_is_repaired(self):
        from lucid_social.service import _fix_x_images
        media = [{"url": "https://pbs.twimg.com/media/abc?format=jpg&name=", "thumbnail_url": ""}]
        _fix_x_images(media)
        self.assertEqual(media[0]["url"], "https://pbs.twimg.com/media/abc?format=jpg&name=large")

    def test_media_provider_classification(self):
        self.assertEqual(self.service._provider_profile("https://music.youtube.com/watch?v=abc123")[:2],
                         ("video", "https://www.youtube.com/watch?v=abc123"))
        self.assertEqual(self.service._provider_profile("https://open.spotify.com/track/xyz")[:1], ("audio",))
        self.assertEqual(self.service._provider_profile("https://example.test/file.mp3")[:1], ("audio",))

    def test_twitter_links_are_enriched_for_viewing(self):
        data = {
            "user_name": "Someone",
            "text": "hello",
            "media_extended": [
                {
                    "type": "image",
                    "url": "https://pbs.twimg.com/media/a.png",
                    "thumbnail_url": "https://pbs.twimg.com/media/a-small.png",
                    "size": {"width": 800, "height": 400},
                    "altText": "alt",
                }
            ],
        }
        item = {
            "body": "https://x.com/user/status/123",
            "body_segments": ["https://x.com/user/status/123"],
            "title": "",
            "url": "https://x.com/user/status/123",
            "media": [],
        }
        with patch("lucid_social.service.http.get_json", return_value=data):
            self.service._enrich_twitter(item, {"left": 1})
        self.assertEqual(item["body"], "https://vxtwitter.com/user/status/123")
        self.assertEqual(item["body_segments"], ["https://vxtwitter.com/user/status/123"])
        self.assertEqual(item["url"], "https://vxtwitter.com/user/status/123")
        self.assertEqual(len(item["media"]), 1)
        self.assertEqual(item["media"][0]["kind"], "image")
        self.assertEqual(item["media"][0]["width"], 800)
        self.assertEqual(item["media"][0]["external_url"], "https://vxtwitter.com/user/status/123")

    def test_discord_duplicate_emoji_preview_is_dropped(self):
        emoji = "https://cdn.discordapp.com/emojis/123.webp?size=48&name=wave&lossless=true"
        stamp = "2026-11-13T20:45:06Z"
        item = {
            "id": "discord/c/1",
            "source": "discord",
            "author": {"id": "u1"},
            "body": f"hello\n{emoji}",
            "created_at": stamp,
            "comment_count": 1,
            "stats": {"comments": 1},
            "comments_preview": [
                {
                    "id": "discord/c/2",
                    "author": {"id": "u1"},
                    "body": emoji,
                    "created_at": stamp,
                    "ref": {"mine": True, "message_id": "2", "message_ids": ["2"]},
                }
            ],
        }
        value = self.service._decorate(item)
        self.assertEqual(value["comments_preview"], [])
        self.assertEqual(value["comment_count"], 0)

    def test_video_poster_urls_use_a_decodable_klipy_gif(self):
        webp = "https://static.klipy.com/ii/abc/def/thumb.webp"
        self.assertEqual(_poster_url(webp), "https://static.klipy.com/ii/abc/def/thumb.gif")
        proxied = "https://images-ext-1.discordapp.net/external/hash/https/static.klipy.com/ii/abc/def/thumb.webp"
        self.assertEqual(_poster_url(proxied), "https://static.klipy.com/ii/abc/def/thumb.gif")

    def test_page_image_reads_open_graph_and_relative_urls(self):
        page = "https://example.com/article"
        self.assertEqual(
            _page_image(page, '<meta property="og:image" content="https://cdn.example/a.jpg">'),
            "https://cdn.example/a.jpg",
        )
        self.assertEqual(
            _page_image(page, '<meta content="/images/b.jpg" name="twitter:image">'),
            "https://example.com/images/b.jpg",
        )

    def test_video_without_poster_gets_a_page_image(self):
        item = {
            "media": [
                {"kind": "video", "external_url": "https://example.com/watch", "thumbnail_url": ""}
            ]
        }
        with patch.object(self.service, "_page_poster", return_value="https://cdn.example/poster.jpg"):
            self.service._enrich_video_posters(item, {"left": 1})
        self.assertEqual(item["media"][0]["thumbnail_url"], "https://cdn.example/poster.jpg")

    def test_cached_discord_comments_are_grouped_before_return(self):
        def comment(message_id, when, body):
            return model.normalize_comment_value(
                model.comment(
                    f"discord/c1/{message_id}",
                    "discord/c1/1",
                    model.author("u1", "a", "A", "", ""),
                    body,
                    when,
                    parent_id="discord/c1/1",
                    ref={"channel_id": "c1", "message_id": message_id},
                )
            )

        grouped = self.service._group_discord_comments([
            comment("2", "2026-01-01T10:01:00Z", "one"),
            comment("3", "2026-01-01T10:02:00Z", "two"),
        ])
        self.assertEqual(len(grouped), 1)
        self.assertTrue(grouped[0]["grouped"])
        self.assertEqual(grouped[0]["body_segments"], ["one", "two"])
        self.assertEqual(grouped[0]["ref"]["message_ids"], ["2", "3"])

    def test_new_ungrouped_comment_joins_a_grouped_row(self):
        def comment(message_id, when, body):
            return model.normalize_comment_value(
                model.comment(
                    f"discord/c1/{message_id}",
                    "discord/c1/1",
                    model.author("u1", "a", "A", "", ""),
                    body,
                    when,
                    parent_id="discord/c1/1",
                    ref={"channel_id": "c1", "message_id": message_id},
                )
            )

        first = comment("2", "2026-01-01T10:01:00Z", "one")
        first["grouped"] = True
        grouped = self.service._group_discord_comments([
            first,
            comment("3", "2026-01-01T10:02:00Z", "two"),
        ])
        self.assertEqual(len(grouped), 1)
        self.assertEqual(grouped[0]["body_segments"], ["one", "two"])
        self.assertEqual(grouped[0]["ref"]["message_ids"], ["2", "3"])

    def test_discord_active_threads_are_bumped_by_their_latest_comment(self):
        def root(message_id, created, latest, comments=0):
            value = model.item(
                f"discord/1/{message_id}",
                "discord",
                model.author("u", "u", "U", "", ""),
                f"message {message_id}",
                created,
                ref={"channel_id": "1", "message_id": message_id, "message_ids": [message_id]},
                extra={"latest": {"id": f"discord/1/{message_id}", "created_at": latest}},
            )
            value["comment_count"] = comments
            value["stats"]["comments"] = comments
            return model.normalize_item(value)

        active = root("1", "2026-01-01T10:00:00Z", "2026-01-01T14:00:00Z", 6)
        newer = root("2", "2026-01-01T13:00:00Z", "2026-01-01T13:10:00Z")
        older = root("3", "2026-01-01T12:00:00Z", "2026-01-01T12:10:00Z")
        stream_id = "discord/a/dm_1"
        self.service.store.set_item_cache_items(stream_id, [older, newer, active])
        stream = {
            "id": stream_id,
            "source": "discord",
            "title": "DM",
            "configured": True,
            "default_selected": True,
            "extra": {},
        }
        sources = {"sources": [{"id": "discord", "streams": [stream]}]}
        with patch.object(self.service, "streams", return_value=sources):
            page = self.service.feed(only_streams=[stream_id], limit=10)
        self.assertEqual([item["id"] for item in page["items"]], [active["id"], newer["id"], older["id"]])
        # The cursor uses the bumped activity time, so the next page still
        # contains the roots that are older than the active conversation.
        with patch.object(self.service, "streams", return_value=sources):
            next_page = self.service.feed(
                only_streams=[stream_id],
                limit=10,
                before=self.service._item_latest(page["items"][0]),
                before_id=page["items"][0]["id"],
            )
        self.assertEqual([item["id"] for item in next_page["items"]], [newer["id"], older["id"]])

    def test_sent_discord_posts_join_the_selected_stream(self):
        self.service.store.put_sent_item(
            model.normalize_item(
                model.item(
                    "discord/42/99",
                    "discord",
                    model.author("me", "me", "Me", "", ""),
                    "hello",
                    "2026-01-01T00:00:00Z",
                    ref={
                        "mine": True,
                        "account": "a",
                        "channel_id": "42",
                        "guild_id": "7",
                        "message_id": "99",
                    },
                )
            )
        )
        stream = {
            "id": "discord/a/server_7",
            "source": "discord",
            "extra": {"account": "a", "guild_id": "7"},
        }
        values = self.service._sent_feed_items([stream])
        self.assertEqual([value["id"] for value in values], ["discord/42/99"])
        self.assertEqual(values[0]["stream_ids"], ["discord/a/server_7"])

        # A DM stream is matched by channel, and an unrelated stream drops it.
        dm = {"id": "discord/a/dm_42", "source": "discord", "extra": {"account": "a", "channel_id": "42"}}
        self.assertEqual(len(self.service._sent_feed_items([dm])), 1)
        other = {"id": "discord/a/dm_43", "source": "discord", "extra": {"account": "a", "channel_id": "43"}}
        self.assertEqual(self.service._sent_feed_items([other]), [])

    def test_feed_items_are_canonical_and_sorted(self):
        feed = self.service.feed(only_streams=["demo/for_you"], limit=20)
        self.assertEqual(feed["schema"], "lucid.social/feed")
        self.assertGreater(len(feed["items"]), 3)
        times = [i["created_at"] for i in feed["items"]]
        self.assertEqual(times, sorted(times, reverse=True))
        for item in feed["items"]:
            for key in ("id", "source", "author", "body", "media", "stats", "capabilities", "ref"):
                self.assertIn(key, item)

    def test_new_post_notifications_seed_then_notify_once(self):
        self.service.notifications = True
        sent = []
        self.service._send_notification = lambda item: sent.append(item["id"])

        # The first feed only seeds; the backlog is not announced.
        self.service.feed(only_streams=["demo/slow"], limit=10, widget_id="test")
        self.assertEqual(sent, [])

        cache = self.service.store.item_cache("demo/slow") or {}
        items = list(cache.get("items") or [])
        self.assertTrue(items)
        fresh = dict(items[0])
        fresh["id"] = "demo/notification-test"
        fresh["created_at"] = "2099-01-01T00:00:00Z"
        fresh["title"] = "Notification test"
        self.service.store.put_item_cache("demo/slow", [fresh] + items)

        self.service.feed(only_streams=["demo/slow"], limit=10, widget_id="test")
        self.assertEqual(sent, ["demo/notification-test"])

        # A later feed sees the same post and does not announce it again.
        self.service.feed(only_streams=["demo/slow"], limit=10, widget_id="test")
        self.assertEqual(sent, ["demo/notification-test"])

        # Backfilled history below the high-water mark is never announced.
        old = dict(items[0])
        old["id"] = "demo/old-backfill"
        old["created_at"] = "2020-01-01T00:00:00Z"
        old["title"] = "An old backfilled post"
        self.service.store.put_item_cache("demo/slow", [old] + self.service.store.item_cache("demo/slow")["items"])
        self.service.feed(only_streams=["demo/slow"], limit=10, widget_id="test")
        self.assertEqual(sent, ["demo/notification-test"])

    def test_discord_notification_uses_latest_thread_message(self):
        item = {
            "id": "discord/c/root",
            "source": "discord",
            "author": {"display_name": "Alice"},
            "body": "the main post",
            "created_at": "2026-11-08T10:00:00Z",
            "extra": {
                "latest": {
                    "id": "discord/c/latest",
                    "body": "the latest reply",
                    "author": {"display_name": "Bob"},
                    "created_at": "2026-11-08T10:05:00Z",
                }
            },
        }
        title, body = _notification_text(item)
        self.assertEqual(title, "the latest reply")
        self.assertIn("Bob", body)
        self.assertIn("Discord", body)
        self.assertNotIn("the main post", title)

    def test_cached_capabilities_follow_current_login(self):
        demo = adapters.get("demo")
        fresh = model.capabilities(like=True, comment=True, share=True, media=True)
        with patch.object(demo, "capabilities", return_value=fresh):
            item = self.service._decorate({
                "id": "demo/post",
                "source": "demo",
                "capabilities": model.capabilities(like=False, comment=False),
            })
            self.assertTrue(item["capabilities"]["like"])
            self.assertTrue(item["capabilities"]["comment"])

            comment = self.service._decorate_comment({
                "id": "demo/comment",
                "capabilities": model.capabilities(like=False, comment=False),
            })
            self.assertTrue(comment["capabilities"]["like"])
            # Comment-level reply permission is source-specific and stays put.
            self.assertFalse(comment["capabilities"]["comment"])

    def test_feed_paginates_back_in_time(self):
        first = self.service.feed(only_streams=["demo/for_you"], limit=3)
        self.assertEqual(len(first["items"]), 3)
        oldest = first["items"][-1]["created_at"]
        first_ids = {item["id"] for item in first["items"]}

        second = self.service.feed(only_streams=["demo/for_you"], limit=3, before=oldest)
        self.assertTrue(second["items"])
        second_ids = {item["id"] for item in second["items"]}
        self.assertFalse(first_ids & second_ids)
        self.assertTrue(all(item["created_at"] < oldest for item in second["items"]))

    def test_thread_contains_grouped_comments(self):
        self.service.feed(only_streams=["demo/for_you"], limit=20)
        thread = self.service.thread("demo/aurora")
        self.assertEqual(thread["item"]["id"], "demo/aurora")
        self.assertEqual(len(thread["comments"]), 3)
        self.assertTrue(any(c["depth"] == 1 for c in thread["comments"]))

    def test_thread_limit_grows_without_losing_cache(self):
        self.service.feed(only_streams=["demo/for_you"], limit=20)
        first = self.service.thread("demo/aurora", limit=1)
        self.assertEqual(len(first["comments"]), 1)
        more = self.service.thread("demo/aurora", limit=3)
        self.assertEqual(len(more["comments"]), 3)

    def test_demo_like_and_comment(self):
        self.service.feed(only_streams=["demo/for_you"], limit=20)
        liked = self.service.like("demo/aurora", True)
        self.assertTrue(liked["ok"])
        self.assertTrue(liked["liked"])
        self.assertEqual(self.service.feed(only_streams=["demo/for_you"], limit=20)["items"][0]["liked"], True)
        posted = self.service.comment("demo/aurora", "a test reply")
        self.assertTrue(posted["ok"])
        self.assertFalse(posted["pending"])
        thread = self.service.thread("demo/aurora")
        self.assertIn("a test reply", [c["body"] for c in thread["comments"]])
        liked_comment = self.service.like(thread["comments"][0]["id"], True)
        self.assertTrue(liked_comment["ok"])
        self.assertTrue(liked_comment["liked"])

    def test_relay_contract(self):
        relay = self.root / "relay.py"
        relay.write_text(
            textwrap.dedent(
                """\
                #!/usr/bin/python3
                import json, sys
                request = json.load(sys.stdin)
                print(json.dumps({
                  "id": "relay/comment-1",
                  "post_id": request["item"]["id"],
                  "parent_id": request["item"]["id"],
                  "depth": 0,
                  "author": {"id": "relay", "handle": "@relay", "display_name": "Relay", "avatar_url": "", "profile_url": ""},
                  "body": request["body"],
                  "body_format": "plain",
                  "created_at": "2026-01-01T00:00:00Z",
                  "url": "",
                  "media": [],
                  "stats": {"likes": None, "comments": None, "reposts": None, "score": None},
                  "liked": None,
                  "capabilities": {"like": False, "comment": False, "share": True, "media": False, "grouping": False},
                  "grouped": False,
                  "pending": False,
                  "ref": {}
                }))
                """
            )
        )
        relay.chmod(0o755)
        self.service.config.data["comments"]["relay_command"] = [sys.executable, str(relay)]
        self.service.feed(only_streams=["demo/for_you"], limit=20)
        value = self.service.comment("demo/aurora", "through the relay")
        self.assertTrue(value["ok"])
        self.assertTrue(value["delivered"])
        self.assertEqual(value["comment"]["id"], "relay/comment-1")

    def test_favourite_gif_preview_is_cached_on_disk(self):
        entry = {
            "id": "abc123",
            "image": "https://example.test/preview.gif",
            "animated": True,
        }
        raw = b"GIF89a" + b"\x00" * 20
        with patch("lucid_social.service.http.get_bytes", return_value=raw) as fetch:
            first = self.service._cache_gif(dict(entry))
            second = self.service._cache_gif(dict(entry))
        self.assertTrue(first.startswith("file://"))
        self.assertEqual(first, second)
        self.assertEqual(fetch.call_count, 1)
        path = Path(unquote(urlsplit(first).path))
        self.assertTrue(path.is_file())
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(path.name, "abc123.gif")

    def test_favourite_gif_uses_a_decodable_cdn_url(self):
        signed = "https://media.discordapp.net/attachments/1/2/togif.gif?format=webp&animated=true&ex=abc&is=def&hm=ghi&"
        self.assertEqual(
            SocialService._gif_image_candidate({"src": signed}),
            "https://media.discordapp.net/attachments/1/2/togif.gif?ex=abc&is=def&hm=ghi",
        )
        proxy = "https://images-ext-1.discordapp.net/external/x/%3Fsize%3D48/https/cdn.discordapp.com/emojis/1.gif?format=webp&animated=true"
        self.assertEqual(
            SocialService._gif_image_candidate(
                {
                    "src": proxy,
                    "url": "https://cdn.discordapp.com/emojis/1.gif?size=48&name=wave&lossless=true",
                }
            ),
            "https://cdn.discordapp.com/emojis/1.gif",
        )

    def test_favourite_gifs_are_cached_and_previews_resolved(self):
        class FakeAdapter:
            id = "demo"

            def __init__(self):
                self.calls = 0

            def gifs(self, config):
                self.calls += 1
                return {
                    "gifs": [
                        {
                            "id": "abc123",
                            "url": "https://tenor.com/view/cat-gif-12345",
                            "src": "https://media.tenor.co/videos/abc/mp4",
                            "format": "video",
                            "width": 640,
                            "height": 358,
                            "order": 3,
                            "provider": "Tenor",
                            "title": "cat",
                        }
                    ],
                    "errors": [],
                    "stats": {"accounts": 1, "gifs": 1},
                }

        adapter = FakeAdapter()
        adapters._ADAPTERS = {"demo": adapter}
        with patch.object(self.service, "_gif_preview", return_value="https://media.tenor.com/cat.gif") as preview:
            value = self.service.gifs()

        self.assertEqual(value["schema"], model.GIFS_SCHEMA)
        self.assertEqual(value["stats"], {"accounts": 1, "gifs": 1})
        self.assertEqual(value["gifs"][0]["image"], "https://media.tenor.com/cat.gif")
        self.assertTrue(value["gifs"][0]["animated"])
        self.assertEqual(adapter.calls, 1)
        self.assertEqual(preview.call_count, 1)
        self.assertTrue((self.paths.cache / "gifs.json").is_file())

        # A fresh cache copies out without walking the accounts or the pages.
        with patch.object(self.service, "_gif_preview") as preview:
            again = self.service.gifs()
        self.assertEqual(again["gifs"][0]["id"], "abc123")
        self.assertEqual(adapter.calls, 1)
        self.assertFalse(preview.called)

        with patch.object(self.service, "_gif_preview", return_value="https://media.tenor.com/cat.gif"):
            self.service.gifs(refresh=True)
        self.assertEqual(adapter.calls, 2)

    def test_schema_files_are_valid_json(self):
        for path in (REPO / "schema").glob("*.json"):
            with path.open() as handle:
                self.assertIsInstance(json.load(handle), dict, path.name)


class PictureMediaTests(unittest.TestCase):
    def test_resized_cdn_copy_is_the_same_picture(self):
        media = [
            {"kind": "image", "url": "https://static.example.com/a/F260126CG109.jpg",
             "width": 2048, "height": 1365, "title": "Story"},
            {"kind": "image", "url": "https://static.example.com/a/F260126CG109-1200x802.jpg",
             "width": 1200, "height": 802},
        ]
        kept = _dedupe_picture_media(media)
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["url"], "https://static.example.com/a/F260126CG109.jpg")

    def test_x_query_renditions_are_the_same_picture(self):
        media = [
            {"kind": "image", "url": "https://pbs.twimg.com/media/HYJX1LDXwAAslux?format=jpg&name=small"},
            {"kind": "image", "url": "https://pbs.twimg.com/media/HYJX1LDXwAAslux.jpg"},
        ]
        self.assertEqual(len(_dedupe_picture_media(media)), 1)

    def test_size_query_is_a_rendition_but_ids_are_not(self):
        sized = [
            {"kind": "image", "url": "https://cdn.example.com/a/photo.jpg?w=400"},
            {"kind": "image", "url": "https://cdn.example.com/a/photo.jpg?w=1600"},
        ]
        self.assertEqual(len(_dedupe_picture_media(sized)), 1)
        distinct = [
            {"kind": "image", "url": "https://cdn.example.com/proxy?id=1"},
            {"kind": "image", "url": "https://cdn.example.com/proxy?id=2"},
        ]
        self.assertEqual(len(_dedupe_picture_media(distinct)), 2)

    def test_distinct_pictures_and_non_images_stay(self):
        media = [
            {"kind": "image", "url": "https://cdn.example.com/one.png"},
            {"kind": "image", "url": "https://cdn.example.com/two.png"},
            {"kind": "link", "url": "https://cdn.example.com/one.png"},
        ]
        self.assertEqual(len(_dedupe_picture_media(media)), 3)


class DiscordRootDedupTests(unittest.TestCase):
    @staticmethod
    def item(item_id, message_ids, *, previews=()):
        return {
            "id": item_id,
            "source": "discord",
            "ref": {"message_id": message_ids[0], "message_ids": list(message_ids)},
            "comments_preview": [
                {"id": f"discord/1/{mid}", "ref": {"message_id": mid}}
                for mid in previews
            ],
        }

    def test_sent_copy_covered_by_its_group_is_dropped(self):
        parent = self.item("discord/1/100", ["100", "101"])
        sent = self.item("discord/1/101", ["101"])
        kept = SocialService._drop_covered_discord_roots([parent, sent])
        self.assertEqual([item["id"] for item in kept], ["discord/1/100"])

    def test_root_with_a_message_of_its_own_stays(self):
        first = self.item("discord/1/100", ["100", "101"])
        second = self.item("discord/1/101", ["101", "102"])
        kept = SocialService._drop_covered_discord_roots([first, second])
        self.assertEqual(len(kept), 2)

    def test_comment_preview_covers_its_standalone_card(self):
        parent = self.item("discord/1/100", ["100"], previews=["102"])
        sent = self.item("discord/1/102", ["102"])
        kept = SocialService._drop_covered_discord_roots([parent, sent])
        self.assertEqual([item["id"] for item in kept], ["discord/1/100"])


if __name__ == "__main__":
    unittest.main()
