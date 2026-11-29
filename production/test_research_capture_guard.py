import unittest
from datetime import datetime, timezone

from research_capture_guard import JST, allowed


class GuardTests(unittest.TestCase):
    def test_boundaries(self):
        for hour, minute, expected in [(7, 29, True), (7, 30, False),
                                       (12, 0, False), (17, 34, False),
                                       (17, 35, True), (23, 59, True)]:
            with self.subTest(hour=hour, minute=minute):
                self.assertEqual(allowed(datetime(2026, 11, 29, hour, minute, tzinfo=JST)), expected)

    def test_utc_conversion(self):
        self.assertFalse(allowed(datetime(2026, 11, 28, 23, 0, tzinfo=timezone.utc)))
        self.assertTrue(allowed(datetime(2026, 11, 29, 8, 35, tzinfo=timezone.utc)))

    def test_no_weekday_assumption(self):
        self.assertFalse(allowed(datetime(2026, 12, 1, 12, tzinfo=JST)))

    def test_naive_time_rejected(self):
        with self.assertRaises(ValueError):
            allowed(datetime(2026, 11, 29, 12))


if __name__ == "__main__":
    unittest.main()
