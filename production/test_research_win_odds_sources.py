from datetime import timedelta
from threading import local
import unittest

import pandas as pd

from jra_win_odds_source import JRAAccessRestricted, parse_jra_win_odds
from research_win_odds_sources import compare
from test_jra_win_odds_source import DATE, RACE, RECEIVED, html


class SourceComparisonTests(unittest.TestCase):
    def setUp(self):
        self.clock_state = local()
        self.post = RECEIVED + timedelta(minutes=10)
        self.field = {1, 2, 3}

    def clock(self):
        return getattr(self.clock_state, "at", RECEIVED)

    def netkeiba(self, age_seconds, numbers=(1, 2, 3)):
        def fetch(receive):
            receive()
            rows = pd.DataFrame({"馬番": numbers, "単勝オッズ": [3.5] * len(numbers)})
            origin = RECEIVED - timedelta(seconds=age_seconds)
            return rows, {"data": {"official_datetime": origin.isoformat()}}
        return fetch

    def official(self, delay):
        def fetch(receive):
            self.clock_state.at = RECEIVED + timedelta(seconds=delay)
            return parse_jra_win_odds(html(), RACE, DATE, receive())
        return fetch

    def run_pair(self, netkeiba, jra):
        return compare(RACE, self.post, self.field,
                       {"netkeiba_api": netkeiba, "jra_official_web": jra},
                       clock=self.clock)

    def test_both_prices_are_checked_at_the_later_receipt(self):
        report = self.run_pair(self.netkeiba(120), self.official(10))
        self.assertTrue(report["pairedAttempt"])
        for source in report["sources"].values():
            self.assertEqual(source["status"], "verified_at_comparison")
            self.assertEqual(source["ageSecondsAtComparison"], 130)

    def test_fresh_at_receipt_can_expire_before_shared_comparison(self):
        report = self.run_pair(self.netkeiba(1795), self.official(10))
        self.assertEqual(report["sources"]["netkeiba_api"]["status"],
                         "freshness_rejected_at_comparison")

    def test_stale_and_missing_horse_remain_distinct(self):
        for age, numbers, status in (
            (1801, (1, 2, 3), "freshness_rejected"),
            (30, (1, 3), "field_mismatch"),
        ):
            with self.subTest(status=status):
                report = self.run_pair(self.netkeiba(age, numbers), self.official(10))
                self.assertEqual(report["sources"]["netkeiba_api"]["status"], status)

    def test_access_denial_keeps_netkeiba_observation_but_no_pair(self):
        def denied(receive):
            raise JRAAccessRestricted("jra_entry_access_restricted_http_403")
        report = self.run_pair(self.netkeiba(2), denied)
        self.assertIsNone(report["comparisonAtJST"])
        self.assertEqual(report["sources"]["jra_official_web"]["status"], "access_restricted")
        self.assertEqual(report["sources"]["netkeiba_api"]["status"], "verified_at_receipt")

    def test_large_receipt_gap_is_not_same_time_evidence(self):
        report = self.run_pair(self.netkeiba(2), self.official(31))
        self.assertEqual(report["receiptSeparationSeconds"], 31)
        self.assertIsNone(report["comparisonAtJST"])

    def test_calls_are_refused_after_formal_window(self):
        def unexpected(receive):
            self.fail("out-of-window study must not fetch")
        self.post = RECEIVED + timedelta(minutes=7)
        with self.assertRaisesRegex(ValueError, "8 to 12 minutes"):
            self.run_pair(unexpected, unexpected)


if __name__ == "__main__":
    unittest.main()
