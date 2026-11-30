from __future__ import annotations

import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

from lucid_social import credentials, oauth
from lucid_social.config import Config, Paths

REPO = Path(__file__).resolve().parents[1]


class OAuthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.paths = Paths(
            config=self.root / "config.toml",
            cache=self.root / "cache",
            state=self.root / "state",
            repo=REPO,
        )
        self.paths.ensure()

    def tearDown(self):
        self.temp.cleanup()

    def config(self, **overrides):
        data = {
            "oauth": {
                "x": {
                    "client_id": "client-x",
                    "redirect_uri": "http://127.0.0.1:17654/callback",
                },
                "youtube": {
                    "client_id": "client-google",
                    "redirect_uri": "http://127.0.0.1:17655/callback",
                },
            },
            "sources": {"twitter": {}, "youtube": {}},
        }
        data["oauth"].update(overrides)
        return Config(data=data, paths=self.paths)

    def test_authorize_url_contains_pkce_state_and_scopes(self):
        url = oauth.authorize_url("x", self.config(), "state-1", "challenge-1")
        parsed = urlsplit(url)
        query = parse_qs(parsed.query)
        self.assertEqual(parsed.netloc, "twitter.com")
        self.assertEqual(query["client_id"], ["client-x"])
        self.assertEqual(query["state"], ["state-1"])
        self.assertEqual(query["code_challenge"], ["challenge-1"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertIn("tweet.read", query["scope"][0])

    def test_client_id_can_come_from_the_source_sheet_fields(self):
        config = Config(
            data={
                "oauth": {"x": {}},
                "sources": {"twitter": {"client_id": "source-client"}},
            },
            paths=self.paths,
        )
        url = oauth.authorize_url("x", config, "state", "challenge")
        self.assertEqual(parse_qs(urlsplit(url).query)["client_id"], ["source-client"])

    def test_missing_client_id_is_reported(self):
        with self.assertRaises(oauth.OAuthError):
            oauth.authorize_url("x", self.config(x={"client_id": ""}), "s", "c")

    def test_tokens_are_stored_and_reused_until_expiry(self):
        oauth.store_tokens(
            self.paths,
            "x",
            {"access_token": "access-1", "refresh_token": "refresh-1", "expires_in": 3600},
        )
        stored = credentials.read(self.paths)["sources"]["twitter"]
        self.assertEqual(stored["user_token"], "access-1")
        self.assertEqual(stored["user_refresh_token"], "refresh-1")
        config = Config(
            data={"oauth": self.config().data["oauth"], "sources": {"twitter": stored}},
            paths=self.paths,
        )
        self.assertTrue(oauth.has_token("x", config))
        self.assertEqual(oauth.access_token("x", config), "access-1")

    def test_expired_token_is_refreshed_and_saved(self):
        oauth.store_tokens(
            self.paths,
            "x",
            {"access_token": "old", "refresh_token": "refresh-1", "expires_in": 1},
        )
        # Force the stored expiry into the past.
        credentials.save(self.paths, "twitter", "user_token_expires_at", str(int(time.time()) - 10))
        stored = credentials.read(self.paths)["sources"]["twitter"]
        config = Config(
            data={"oauth": self.config().data["oauth"], "sources": {"twitter": stored}},
            paths=self.paths,
        )
        with patch(
            "lucid_social.oauth.refresh",
            return_value={"access_token": "new", "refresh_token": "refresh-2", "expires_in": 3600},
        ) as refresh:
            self.assertEqual(oauth.access_token("x", config), "new")
        refresh.assert_called_once()
        refreshed = credentials.read(self.paths)["sources"]["twitter"]
        self.assertEqual(refreshed["user_token"], "new")
        self.assertEqual(refreshed["user_refresh_token"], "refresh-2")

    def test_local_browser_callback_completes_the_flow(self):
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        config = self.config(
            x={
                "client_id": "client-x",
                "redirect_uri": f"http://127.0.0.1:{port}/callback",
            }
        )
        received = {}

        def exchange(provider, config, fields):
            received.update(fields)
            return {"access_token": "access", "refresh_token": "refresh", "expires_in": 3600}

        def run():
            with patch("lucid_social.oauth.secrets.token_urlsafe", return_value="state-test"), \
                    patch("lucid_social.oauth.open_browser", return_value=True), \
                    patch("lucid_social.oauth._exchange", side_effect=exchange):
                received["result"] = oauth.login("x", config, timeout=5)

        thread = threading.Thread(target=run)
        thread.start()
        deadline = time.time() + 4
        while time.time() < deadline:
            try:
                with urlopen(f"http://127.0.0.1:{port}/callback?code=abc&state=state-test", timeout=1) as response:
                    self.assertEqual(response.status, 200)
                break
            except URLError:
                time.sleep(0.05)
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(received.get("code"), "abc")
        self.assertTrue(received.get("code_verifier"))
        self.assertEqual(received["result"]["access_token"], "access")

    def test_provider_for_source(self):
        self.assertEqual(oauth.provider_for_source("twitter"), "x")
        self.assertEqual(oauth.provider_for_source("youtube"), "youtube")
        self.assertEqual(oauth.provider_for_source("discord"), "")


if __name__ == "__main__":
    unittest.main()
