import tempfile
import unittest
from pathlib import Path

from lucid_social import live
from lucid_social.config import Paths
from lucid_social.store import read_json


class LiveSignalTests(unittest.TestCase):
    def test_signal_keeps_a_short_event_list(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            paths = Paths(home=root, cache=root / "cache", state=root / "state")
            live.signal(paths, "rice", "111", "222")
            live.signal(paths, "cherry", "333", "444")

            value = read_json(live.events_path(paths), {})
            self.assertEqual(value["slug"], "cherry")
            self.assertEqual(value["channel_id"], "333")
            self.assertEqual(len(value["events"]), 2)
            self.assertEqual(value["events"][0]["channel_id"], "111")
            self.assertEqual(value["events"][1]["channel_id"], "333")

    def test_signal_caps_the_list(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            paths = Paths(home=root, cache=root / "cache", state=root / "state")
            for index in range(105):
                live.signal(paths, "rice", str(index), str(index))

            value = read_json(live.events_path(paths), {})
            self.assertEqual(len(value["events"]), 100)
            self.assertEqual(value["events"][-1]["channel_id"], "104")


if __name__ == "__main__":
    unittest.main()
