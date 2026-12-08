"""Offline tests for the fixed-time daily report decision."""
import unittest
from datetime import datetime, time

from scanner.daily_report import decide

SIX, ELEVEN = time(18, 0), time(23, 0)


class SendTime(unittest.TestCase):
    def test_early_run_waits_until_six(self):
        action, secs = decide(datetime(2026, 12, 7, 14, 35), SIX, ELEVEN)  # job got here at 2:35pm
        self.assertEqual(action, "wait")
        self.assertEqual(secs, 3 * 3600 + 25 * 60)

    def test_late_evening_run_sends_right_away(self):
        self.assertEqual(decide(datetime(2026, 12, 7, 19, 10), SIX, ELEVEN), ("send", 0.0))
        self.assertEqual(decide(datetime(2026, 12, 7, 18, 0), SIX, ELEVEN), ("send", 0.0))

    def test_very_late_run_skips_instead_of_odd_hours(self):
        self.assertEqual(decide(datetime(2026, 12, 7, 23, 30), SIX, ELEVEN), ("skip", 0.0))

    def test_run_delayed_past_midnight_skips(self):
        # 5am is "before 6pm" but that's tomorrow's report - skip, don't hold the job 13 hours
        self.assertEqual(decide(datetime(2026, 12, 8, 5, 0), SIX, ELEVEN), ("skip", 0.0))


if __name__ == "__main__":
    unittest.main()
