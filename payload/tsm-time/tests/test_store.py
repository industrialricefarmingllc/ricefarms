from __future__ import annotations

import datetime as dt
import os
import tempfile
import unittest

from tsm_time.store import IntervalStore


def ts(day: int, hour: int, minute: int, second: int = 0) -> float:
    return dt.datetime(2026, 7, day, hour, minute, second).timestamp()


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "time.txt")
        self.store = IntervalStore(self.path, merge_gap_seconds=60, min_session_seconds=5)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_renders_requested_format(self) -> None:
        self.store.add_interval(ts(25, 5, 20), ts(25, 6, 41))
        self.store.add_interval(ts(25, 9, 44), ts(25, 12, 33))
        self.store.add_interval(ts(27, 18, 3), ts(27, 19, 22))
        self.store.save()
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(
                fh.read(),
                "25.07\n05:20-06:41\n09:44-12:33\n\n27.07\n18:03-19:22\n",
            )

    def test_progress_note_round_trip(self) -> None:
        self.store.add_interval(ts(25, 5, 20), ts(25, 6, 41))
        start, end = self.store.intervals_for(dt.date(2026, 7, 25))[0]
        self.store.add_note(dt.date(2026, 7, 25), start, end, "wrote parser")
        self.store.save()
        with open(self.path, encoding="utf-8") as fh:
            self.assertIn("05:20-06:41 wrote parser", fh.read())
        loaded = IntervalStore(self.path, merge_gap_seconds=60, min_session_seconds=5)
        loaded.add_interval(ts(25, 9, 0), ts(25, 9, 30))
        self.assertIn("05:20-06:41 wrote parser", loaded.render())

    def test_round_trip(self) -> None:
        self.store.add_interval(ts(25, 5, 20), ts(25, 6, 41))
        self.store.save()
        loaded = IntervalStore(self.path, merge_gap_seconds=60, min_session_seconds=5)
        self.assertEqual(loaded.total_seconds(dt.date(2026, 7, 25)), 81 * 60)

    def test_merges_short_gap_and_overlap(self) -> None:
        self.store.add_interval(ts(25, 5, 20), ts(25, 6, 0))
        self.store.add_interval(ts(25, 6, 1), ts(25, 6, 41))
        self.store.add_interval(ts(25, 6, 30), ts(25, 7, 0))
        ranges = self.store.intervals_for(dt.date(2026, 7, 25))
        self.assertEqual(len(ranges), 1)
        self.assertEqual(ranges[0][0].strftime("%H:%M"), "05:20")
        self.assertEqual(ranges[0][1].strftime("%H:%M"), "07:00")

    def test_crosses_midnight(self) -> None:
        self.store.add_interval(ts(25, 23, 50), ts(26, 0, 20))
        first = self.store.intervals_for(dt.date(2026, 7, 25))
        second = self.store.intervals_for(dt.date(2026, 7, 26))
        self.assertEqual(first[0][1].strftime("%H:%M"), "23:59")
        self.assertEqual(second[0][0].strftime("%H:%M"), "00:00")
        self.assertEqual(second[0][1].strftime("%H:%M"), "00:20")

    def test_short_session_rounds_to_one_minute(self) -> None:
        self.store.add_interval(ts(25, 5, 20, 5), ts(25, 5, 20, 25))
        ranges = self.store.intervals_for(dt.date(2026, 7, 25))
        self.assertEqual(len(ranges), 1)
        self.assertEqual((ranges[0][1] - ranges[0][0]).total_seconds(), 60)

    def test_rounding_does_not_drift_a_minute_for_sub_30s(self) -> None:
        self.store.add_interval(ts(25, 5, 20, 2), ts(25, 5, 21, 2))
        ranges = self.store.intervals_for(dt.date(2026, 7, 25))
        self.assertEqual(ranges[0][0].strftime("%H:%M"), "05:20")
        self.assertEqual(ranges[0][1].strftime("%H:%M"), "05:21")


if __name__ == "__main__":
    unittest.main()
