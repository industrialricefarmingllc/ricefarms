from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path

from lucid_social import credentials
from lucid_social.config import Paths, load


class CredentialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.paths = Paths(
            config=root / "config.toml",
            cache=root / "cache",
            state=root / "state",
            repo=Path(__file__).resolve().parents[1],
        )
        self.paths.config.write_text("[sources.nexusmods]\nenabled = true\n")

    def tearDown(self):
        self.temp.cleanup()

    def test_widget_credential_overrides_config_and_is_private(self):
        credentials.save(self.paths, "nexusmods", "api_key", "secret-value")
        mode = stat.S_IMODE(os.stat(self.paths.credentials).st_mode)
        self.assertEqual(mode, 0o600)
        config = load(self.paths)
        self.assertEqual(config.source("nexusmods")["api_key"], "secret-value")
        self.assertEqual(config.credentials_from, self.paths.credentials)

        credentials.clear(self.paths, "nexusmods", "api_key")
        config = load(self.paths)
        self.assertEqual(config.source("nexusmods").get("api_key", ""), "")

    def test_nested_widget_accounts(self):
        credentials.save_account(self.paths, "discord", "personal", {"name": "Personal", "user_token": "one"})
        credentials.save_account(self.paths, "discord", "alt", {"name": "Alt", "user_token": "two"})
        config = load(self.paths)
        accounts = config.source("discord")["widget_accounts"]
        self.assertEqual(accounts["personal"]["user_token"], "one")
        self.assertEqual(accounts["alt"]["name"], "Alt")
        credentials.remove_account(self.paths, "discord", "alt")
        config = load(self.paths)
        self.assertNotIn("alt", config.source("discord")["widget_accounts"])

    def test_credentials_merge_into_existing_tables(self):
        credentials.save(self.paths, "bluesky", "handle", "me.bsky.social")
        credentials.save(self.paths, "bluesky", "app_password", "abcd-efgh")
        config = load(self.paths)
        self.assertEqual(config.source("bluesky")["handle"], "me.bsky.social")
        self.assertEqual(config.source("bluesky")["app_password"], "abcd-efgh")


if __name__ == "__main__":
    unittest.main()
