from __future__ import annotations

import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from lucid_social import adapters
from lucid_social.adapters.demo import DemoAdapter
from lucid_social.config import Paths, load
from lucid_social.service import SocialService

REPO = Path(__file__).resolve().parents[1]
USER_ID = "697754910275534848"


class ProfileScopeTests(unittest.TestCase):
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

    def test_discord_profile_resolves_the_account_from_a_dm_stream(self):
        class FakeDiscord:
            id = "discord"

            def __init__(self):
                self.calls = []

            def profile(self, user_id, config, *, account="", guild_id="", channel_id="", refresh=False):
                self.calls.append(account)
                return {
                    "id": user_id,
                    "handle": "chrysalis_157",
                    "display_name": "Victini",
                    "account": account,
                    "channel_id": "1534224042217705516",
                }

        fake = FakeDiscord()
        streams = {
            "sources": [
                {
                    "id": "discord",
                    "streams": [
                        {
                            "id": "discord/rice/dm_1534224042217705516",
                            "source": "discord",
                            "default_selected": False,
                            "extra": {
                                "account": "rice",
                                "channel_id": "1534224042217705516",
                                "user_id": USER_ID,
                            },
                        }
                    ],
                }
            ]
        }
        with patch.dict(adapters._ADAPTERS, {"discord": fake}):
            with patch.object(self.service, "streams", return_value=streams):
                value = self.service.profile(
                    "discord", user_id=USER_ID, display_name="Victini"
                )
        profile = value["profile"]
        self.assertEqual(fake.calls, ["rice"])
        self.assertEqual(profile["account"], "rice")
        self.assertEqual(profile["channel_id"], "1534224042217705516")
        self.assertEqual(
            profile["tabs"][0]["query"],
            f"dchannel/rice/{USER_ID}/1534224042217705516",
        )


if __name__ == "__main__":
    unittest.main()
