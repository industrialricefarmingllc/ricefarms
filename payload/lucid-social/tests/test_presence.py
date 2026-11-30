from __future__ import annotations

import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from lucid_social import adapters, live
from lucid_social.adapters.demo import DemoAdapter
from lucid_social.config import Paths, load
from lucid_social.discord_gateway import _record_presence_snapshot
from lucid_social.service import SocialService

REPO = Path(__file__).resolve().parents[1]


class PresenceTests(unittest.TestCase):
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

    def test_ready_snapshot_reads_friends_and_guild_presences(self):
        config = load(self.paths)
        _record_presence_snapshot(
            config,
            "a",
            {
                "presences": [{"user": {"id": "10"}, "status": "online"}],
                "merged_presences": {
                    "friends": [
                        {"user": {"id": "11"}, "status": "idle"},
                        {"user_id": "13", "status": "online"},
                    ],
                    "guilds": [[{"user": {"id": "12"}, "status": "dnd"}]],
                },
            },
        )
        users = live.presence(self.paths, "a").get("users") or {}
        self.assertEqual(users.get("10"), "online")
        self.assertEqual(users.get("11"), "idle")
        self.assertEqual(users.get("12"), "dnd")
        self.assertEqual(users.get("13"), "online")

    def test_reset_clears_stale_online_entries_and_marks_ready(self):
        live.set_presence(self.paths, "a", "10", "online")
        live.reset_presence(self.paths, "a")
        state = live.presence(self.paths, "a")
        self.assertEqual(state.get("users"), {})
        self.assertGreater(float(state.get("ready_at") or 0), 0)

    def test_presence_merges_accounts_without_offline_overwriting_online(self):
        class FakeDiscord:
            id = "discord"

            def _accounts(self, config):
                return [{"_slug": "a"}, {"_slug": "b"}]

        live.reset_presence(self.paths, "a")
        live.reset_presence(self.paths, "b")
        live.set_presence(self.paths, "a", "10", "online")
        live.set_presence(self.paths, "b", "10", "offline")
        live.set_presence(self.paths, "b", "20", "offline")
        with patch.dict(adapters._ADAPTERS, {"discord": FakeDiscord()}):
            value = self.service.presence("discord")
        self.assertTrue(value["live"])
        self.assertEqual(value["users"].get("10"), "online")
        self.assertEqual(value["users"].get("20"), "offline")


if __name__ == "__main__":
    unittest.main()
