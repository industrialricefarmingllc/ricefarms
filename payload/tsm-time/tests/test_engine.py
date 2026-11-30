from __future__ import annotations

import datetime as dt
import os
import tempfile
import unittest
from typing import Any

from tsm_time.engine import TrackerEngine
from tsm_time.model import Classification
from tsm_time.store import IntervalStore


class FakeStore:
    def __init__(self) -> None:
        self.intervals: list[tuple[float, float]] = []
        self.saved = 0

    def add_interval(self, start: float, end: float) -> None:
        self.intervals.append((start, end))

    def save(self) -> None:
        self.saved += 1

    def total_seconds(self, day: Any) -> int:
        return 0

    def preview_total(self, day: Any, start: float, end: float) -> int:
        return int(end - start)

    def render(self) -> str:
        return ""


def target(target_id: str = "a", label: str = "A", auto: bool = False) -> Classification:
    return Classification(kind="target", target_id=target_id, label=label, auto=auto, detail="")


def cancel() -> Classification:
    return Classification(kind="cancel", label="Other", detail="")


def neutral() -> Classification:
    return Classification(kind="neutral", label="Neutral", detail="")


class EngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = FakeStore()
        self.engine = TrackerEngine(
            {"grace_seconds": 300, "eligibility_seconds": 0, "cancel_timeout_seconds": 0, "state_file": ""},
            self.store,  # type: ignore[arg-type]
        )

    def test_starts_on_interaction_and_uses_grace(self) -> None:
        self.engine.tick(1000, target(), 1000, 1000, 1)
        self.assertIsNotNone(self.engine.session)
        self.engine.tick(1200, target())
        self.assertIsNotNone(self.engine.session)
        self.engine.tick(1301, target())
        self.assertIsNone(self.engine.session)
        self.assertEqual(self.store.intervals, [(1000, 1300)])

    def test_does_not_start_without_interaction(self) -> None:
        self.engine.tick(1000, target())
        self.assertIsNone(self.engine.session)

    def test_cancel_ends_at_switch(self) -> None:
        self.engine.tick(1000, target(), 1000, 1000, 1)
        self.engine.tick(1100, cancel())
        self.assertIsNone(self.engine.session)
        self.assertEqual(self.store.intervals, [(1000, 1100)])

    def test_cancel_after_grace_ends_at_deadline(self) -> None:
        self.engine.tick(1000, target(), 1000, 1000, 1)
        self.engine.tick(1500, cancel())
        self.assertEqual(self.store.intervals, [(1000, 1300)])

    def test_neutral_never_cancels(self) -> None:
        self.engine.tick(1000, target(), 1000, 1000, 1)
        self.engine.tick(1200, neutral())
        self.assertIsNotNone(self.engine.session)
        self.engine.tick(1301, neutral())
        self.assertIsNone(self.engine.session)
        self.assertEqual(self.store.intervals, [(1000, 1300)])

    def test_valid_source_switch_keeps_session(self) -> None:
        self.engine.tick(1000, target("a"), 1000, 1000, 1)
        self.engine.tick(1100, target("b"), 1100, 1100, 1)
        self.assertEqual(self.store.intervals, [])
        self.assertIsNotNone(self.engine.session)
        self.assertEqual(self.engine.session.target_id, "b")
        self.assertEqual(self.engine.session.start, 1000)

    def test_auto_counts_without_input(self) -> None:
        self.engine.tick(1000, target(auto=True))
        self.assertIsNotNone(self.engine.session)
        self.assertTrue(self.engine.session.auto)
        self.engine.tick(1100, target(auto=True))
        self.assertEqual(self.engine.session.last_interaction, 1100)

    def test_auto_gets_grace_after_opencode_stops(self) -> None:
        self.engine.tick(1000, target(auto=True))
        self.engine.tick(1100, target(auto=True))
        self.engine.tick(1200, target(auto=False))
        self.assertFalse(self.engine.session.auto)
        self.engine.tick(1500, target(auto=False))
        self.assertEqual(self.store.intervals, [(1000, 1400)])

    def test_status_has_live_seconds_and_no_sensitive_fields(self) -> None:
        self.engine.tick(1000, target(), 1000, 1000, 1)
        status = self.engine.status(1005)
        self.assertEqual(status["total_seconds"], 5)
        self.assertEqual(status["total"], "00:00:05")
        self.assertTrue(status["active"])
        for forbidden in ("window", "label", "target_id", "url", "title"):
            self.assertNotIn(forbidden, status)


class GateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = FakeStore()
        self.engine = TrackerEngine(
            {"grace_seconds": 300, "eligibility_seconds": 5, "cancel_timeout_seconds": 0, "state_file": ""},
            self.store,  # type: ignore[arg-type]
        )

    def test_single_interaction_is_not_eligible(self) -> None:
        self.engine.tick(1000, target(), 1000, 1000, 1)
        status = self.engine.status(1005)
        self.assertFalse(status["active"])
        self.assertEqual(status["total_seconds"], 0)
        self.engine.tick(1100, cancel())
        self.assertEqual(self.store.intervals, [])

    def test_interactions_spanning_five_seconds_are_included(self) -> None:
        self.engine.tick(1000, target(), 1000, 1000, 1)
        self.engine.tick(1003, target(), 1003, 1003, 1)
        self.assertFalse(self.engine.status(1003)["active"])
        self.engine.tick(1005, target(), 1005, 1005, 1)
        status = self.engine.status(1005)
        self.assertTrue(status["active"])
        self.assertEqual(status["total_seconds"], 5)
        self.engine.tick(1006, cancel())
        self.assertEqual(self.store.intervals, [(1000, 1006)])

    def test_pending_session_is_discarded_on_cancel(self) -> None:
        self.engine.tick(1000, target(), 1000, 1000, 1)
        self.engine.tick(1004, cancel())
        self.assertEqual(self.store.intervals, [])

    def test_auto_passes_after_five_seconds(self) -> None:
        self.engine.tick(1000, target(auto=True))
        self.engine.tick(1004, target(auto=True))
        self.assertFalse(self.engine.status(1004)["active"])
        self.engine.tick(1005, target(auto=True))
        status = self.engine.status(1005)
        self.assertTrue(status["active"])
        self.assertEqual(status["total_seconds"], 5)


class CancelTimeoutTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = FakeStore()
        self.engine = TrackerEngine(
            {
                "grace_seconds": 300,
                "eligibility_seconds": 0,
                "cancel_timeout_seconds": 5,
                "state_file": "",
            },
            self.store,  # type: ignore[arg-type]
        )

    def test_unrelated_window_stops_after_five_seconds(self) -> None:
        self.engine.tick(1000, target(), 1000, 1000, 1)
        self.engine.tick(1100, cancel())
        self.assertIsNotNone(self.engine.session)
        self.engine.tick(1104, cancel())
        self.assertIsNotNone(self.engine.session)
        self.engine.tick(1105, cancel())
        self.assertIsNone(self.engine.session)
        self.assertEqual(self.store.intervals, [(1000, 1100)])

    def test_cancel_timeout_freezes_and_removes_the_five_seconds(self) -> None:
        self.engine.tick(1000, target(), 1000, 1000, 1)
        self.engine.tick(1100, cancel())
        status = self.engine.status(1102)
        self.assertTrue(status["active"])
        self.assertTrue(status["cancel_pending"])
        self.assertEqual(status["total_seconds"], 100)
        self.engine.tick(1105, cancel())
        self.assertEqual(self.store.intervals, [(1000, 1100)])

    def test_returning_to_valid_window_clears_timeout(self) -> None:
        self.engine.tick(1000, target(), 1000, 1000, 1)
        self.engine.tick(1100, cancel())
        self.engine.tick(1102, target("b"), 1102, 1102, 1)
        self.assertIsNotNone(self.engine.session)
        self.assertEqual(self.engine.session.start, 1000)
        self.assertIsNone(self.engine._cancel_deadline)

    def test_valid_source_switch_carries_gate(self) -> None:
        self.engine = TrackerEngine(
            {
                "grace_seconds": 300,
                "eligibility_seconds": 5,
                "cancel_timeout_seconds": 5,
                "state_file": "",
            },
            self.store,  # type: ignore[arg-type]
        )
        self.engine.tick(1000, target("a"), 1000, 1000, 1)
        self.engine.tick(1003, target("b"), 1003, 1003, 1)
        self.assertFalse(self.engine.status(1003)["active"])
        self.engine.tick(1005, target("b"), 1005, 1005, 1)
        self.assertTrue(self.engine.status(1005)["active"])
        self.assertEqual(self.engine.session.start, 1000)


class BackgroundTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = FakeStore()
        self.engine = TrackerEngine(
            {
                "grace_seconds": 300,
                "eligibility_seconds": 5,
                "cancel_timeout_seconds": 5,
                "state_file": "",
            },
            self.store,  # type: ignore[arg-type]
        )

    def test_background_opencode_keeps_counting_across_focus(self) -> None:
        self.engine.tick(1000, cancel(), background=True)
        self.engine.tick(1005, cancel(), background=True)
        status = self.engine.status(1005)
        self.assertTrue(status["active"])
        self.assertEqual(status["total_seconds"], 5)

        self.engine.tick(1006, target("b"), 1006, 1006, 1, background=True)
        self.assertEqual(self.engine.session.target_id, "b")

        self.engine.tick(1010, cancel(), background=False)
        self.assertIsNotNone(self.engine.session)
        self.assertEqual(self.engine._cancel_deadline, 1015)
        self.engine.tick(1015, cancel(), background=False)
        self.assertIsNone(self.engine.session)
        self.assertEqual(self.store.intervals, [(1000, 1010)])


class SourceLogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.log_path = os.path.join(self.tmp.name, "sources.log")
        self.store = FakeStore()
        self.engine = TrackerEngine(
            {
                "grace_seconds": 300,
                "eligibility_seconds": 0,
                "cancel_timeout_seconds": 0,
                "source_log_file": self.log_path,
                "state_file": "",
            },
            self.store,  # type: ignore[arg-type]
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def records(self) -> list[list[str]]:
        try:
            with open(self.log_path, encoding="utf-8") as fh:
                return [line.rstrip("\n").split("\t") for line in fh if line.strip()]
        except OSError:
            return []

    def test_logs_each_valid_source_without_changing_time(self) -> None:
        self.engine.tick(1000, target("a", "Alpha"), 1000, 1000, 1)
        self.engine.tick(1005, target("b", "Beta"), 1005, 1005, 1)
        self.engine.tick(1010, cancel())
        records = self.records()
        self.assertEqual([(r[4], r[5]) for r in records], [("a", "Alpha"), ("b", "Beta")])
        self.assertEqual(self.store.intervals, [(1000, 1010)])

    def test_background_and_foreground_can_overlap(self) -> None:
        self.engine.tick(1000, target("a", "Alpha"), 1000, 1000, 1)
        self.engine.tick(1001, target("a", "Alpha"), background=True)
        self.engine.tick(1006, cancel(), background=False)
        records = self.records()
        kinds = sorted(r[3] for r in records)
        self.assertEqual(kinds, ["background", "foreground"])
        self.assertEqual(self.store.intervals, [(1000, 1006)])

    def test_background_only_does_not_log_a_fake_foreground(self) -> None:
        self.engine.tick(1000, cancel(), background=True)
        self.engine.tick(1006, cancel(), background=False)
        records = self.records()
        self.assertEqual([r[3] for r in records], ["background"])
        self.assertEqual(records[0][4], "background-opencode")


class SessionRangeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        path = os.path.join(self.tmp.name, "time.txt")
        store = IntervalStore(path, merge_gap_seconds=60, min_session_seconds=0)
        store.add_interval(
            dt.datetime(2026, 7, 27, 23, 0).timestamp(),
            dt.datetime(2026, 7, 27, 23, 10).timestamp(),
        )
        store.add_interval(
            dt.datetime(2026, 7, 28, 0, 10).timestamp(),
            dt.datetime(2026, 7, 28, 0, 20).timestamp(),
        )
        self.engine = TrackerEngine(
            {"grace_seconds": 300, "eligibility_seconds": 0, "cancel_timeout_seconds": 0, "state_file": ""},
            store,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def status_at_noon(self, boot: dt.date) -> dict[str, Any]:
        self.engine._boot_date = boot
        return self.engine.status(dt.datetime(2026, 7, 28, 12, 0).timestamp())

    def test_boot_before_midnight_sums_both_days(self) -> None:
        status = self.status_at_noon(dt.date(2026, 7, 27))
        self.assertEqual(status["range_start"], "27.07")
        self.assertEqual(status["total_seconds"], 1200)
        self.assertEqual(status["today_seconds"], 600)

    def test_boot_today_only_sums_today(self) -> None:
        status = self.status_at_noon(dt.date(2026, 7, 28))
        self.assertEqual(status["range_start"], "28.07")
        self.assertEqual(status["total_seconds"], 600)
        self.assertEqual(status["today_seconds"], 600)


if __name__ == "__main__":
    unittest.main()
