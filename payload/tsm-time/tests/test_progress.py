from __future__ import annotations

import datetime as dt
import os
import tempfile
import unittest

from tsm_time.progress import ProgressStore
from tsm_time.store import IntervalStore


class ProgressStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.time_path = os.path.join(self.tmp.name, "time.txt")
        self.progress_path = os.path.join(self.tmp.name, "progress.json")
        self.store = IntervalStore(self.time_path, merge_gap_seconds=60, min_session_seconds=0)
        self.progress = ProgressStore({"progress_file": self.progress_path})

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def add_range(self, day: int) -> None:
        self.store.add_interval(
            dt.datetime(2026, 7, day, 5, 20).timestamp(),
            dt.datetime(2026, 7, day, 6, 41).timestamp(),
        )

    def test_pending_note_attaches_to_latest_range(self) -> None:
        day = dt.date(2026, 7, 25)
        entry = self.progress.add(day, "wrote parser")
        self.assertIsNotNone(entry)
        self.assertFalse(self.progress.attach_pending(self.store))
        self.add_range(25)
        self.assertTrue(self.progress.attach_pending(self.store))
        self.store.save()
        with open(self.time_path, encoding="utf-8") as fh:
            self.assertIn("05:20-06:41 wrote parser", fh.read())
        reloaded = ProgressStore({"progress_file": self.progress_path})
        self.assertTrue(reloaded.for_day(day)[0]["applied"])

    def test_skip_live_day_leaves_note_pending(self) -> None:
        day = dt.date(2026, 7, 25)
        self.add_range(25)
        self.progress.add(day, "still working")
        self.assertFalse(self.progress.attach_pending(self.store, skip_dates={day}))
        self.assertFalse(self.progress.for_day(day)[0]["applied"])
        self.assertTrue(self.progress.attach_pending(self.store))
        self.assertTrue(self.progress.for_day(day)[0]["applied"])


if __name__ == "__main__":
    unittest.main()
