from __future__ import annotations

import unittest
from unittest.mock import patch

from lucid_social.adapters import twitter, x_browser
from lucid_social.adapters.twitter import TwitterAdapter


class TwitterThreadRefreshTests(unittest.TestCase):
    def test_browser_thread_receives_the_refresh_flag(self):
        adapter = TwitterAdapter()
        item = {"id": "twitter/1", "ref": {"tweet_id": "1"}}
        config = object()
        with patch.object(adapter, "_browser", return_value=True), \
                patch.object(x_browser, "thread", return_value=[]) as browser_thread:
            adapter.thread(item, config, 25, refresh=True)
        browser_thread.assert_called_once_with(config, item, 25, refresh=True)


if __name__ == "__main__":
    unittest.main()
