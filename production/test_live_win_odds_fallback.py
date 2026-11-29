from datetime import timedelta
import os
from pathlib import Path
import tempfile
import unittest
from contextlib import ExitStack
from unittest.mock import patch

import pandas as pd

import live_monitor_topk as live
from jra_win_odds_source import ACCESS_O
from test_jra_win_odds_source import DATE, RACE, RECEIVED, TOKEN, html
from win_odds_freshness import WinOddsFreshnessError


ENTRY_URL = "https://www.jra.go.jp/JRADB/accessD.html?CNAME=observed"


class LiveWinOddsFallbackTest(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.restriction = root / "reports" / DATE / "JRAWinOddsFallbackAccessRestricted.json"
        self.now = RECEIVED
        self.capture = {"race_id": RACE, "start_time": "10:32", "_prediction_timing": "live_10min"}
        self.odds = pd.DataFrame({"馬番": [1, 2, 3], "単勝オッズ": [3.5, 17.2, 42.8]})
        self.entries = pd.DataFrame({"馬番": [1, 2, 3]})
        self.entries.attrs["jraWinOddsNavigation"] = ENTRY_URL, TOKEN
        stack.enter_context(patch.object(live, "HERE", root / "production"))
        stack.enter_context(patch.object(live, "_JRA_FALLBACK_ATTEMPTED", set()))
        stack.enter_context(patch.object(live, "_JRA_FALLBACK_RESTRICTED", set()))
        stack.enter_context(patch.object(live.base, "MODE", "live"))
        stack.enter_context(patch.object(live.base, "TARGET_DATE8", DATE))
        stack.enter_context(patch.object(live.base, "now_jst", lambda: self.now))
        stack.enter_context(patch.dict(os.environ, {
            "KEIBAAI_ENABLE_JRA_WIN_ODDS_FALLBACK": "1",
            "KEIBAAI_ODDS_SOURCE": "netkeiba_api",
            "KEIBAAI_PUBLISH_RACEDATA": "true",
        }))
        self.primary = stack.enter_context(patch.object(live.base, "fetch_win_odds"))
        self.primary.return_value = self.primary_at(RECEIVED - timedelta(minutes=31))
        self.entry = stack.enter_context(patch.object(
            live.base, "fetch_jra_entry_table", return_value=(self.entries, RECEIVED, ENTRY_URL),
        ))
        session_class = stack.enter_context(patch("live_monitor_topk.requests.Session"))
        self.session = session_class.return_value.__enter__.return_value
        self.session.get.side_effect = AssertionError("existing race navigation must be reused")
        self.session.post.return_value.status_code = 200
        self.session.post.return_value.content = html().encode("cp932")

    def primary_at(self, updated_at):
        return self.odds, {"data": {"official_datetime": updated_at.isoformat()}}

    def test_fresh_primary_does_not_run_the_fallback(self):
        self.primary.return_value = self.primary_at(RECEIVED - timedelta(minutes=10))
        odds, entry = live._select_live_win_odds(self.capture)
        self.assertEqual(odds[2]["sourceProvider"], "netkeiba_api")
        self.assertIsNone(entry)
        self.entry.assert_not_called()
        self.session.post.assert_not_called()

    def test_stale_primary_uses_one_official_request_and_reuses_entries(self):
        odds, entry = live._select_live_win_odds(self.capture)
        self.assertEqual(odds[2]["sourceProvider"], "jra_official_web")
        self.assertEqual(odds[2]["sourceAgeSecondsAtReceipt"], 120)
        self.assertIs(entry[0], self.entries)
        self.session.post.assert_called_once_with(
            ACCESS_O, data={"cname": TOKEN}, headers={"Referer": ENTRY_URL},
            timeout=8, allow_redirects=False,
        )
        with self.assertRaisesRegex(WinOddsFreshnessError, "stale_over_30m"):
            live._select_live_win_odds(self.capture)
        self.entry.assert_called_once()

    def test_both_stale_keeps_the_original_failure(self):
        self.session.post.return_value.content = html(clock="09時30分現在オッズ").encode("cp932")
        with self.assertRaisesRegex(WinOddsFreshnessError, "stale_over_30m"):
            live._select_live_win_odds(self.capture)

    def test_jra_refusal_persists_across_worker_restart_and_primary_can_recover(self):
        self.session.post.return_value.status_code = 403
        with self.assertRaisesRegex(WinOddsFreshnessError, "stale_over_30m"):
            live._select_live_win_odds(self.capture)
        self.assertTrue(self.restriction.exists())
        live._JRA_FALLBACK_ATTEMPTED.clear()
        live._JRA_FALLBACK_RESTRICTED.clear()
        with self.assertRaisesRegex(WinOddsFreshnessError, "stale_over_30m"):
            live._select_live_win_odds(dict(self.capture, race_id=RACE[:-2] + "03"))
        self.session.post.assert_called_once()
        self.primary.return_value = self.primary_at(RECEIVED - timedelta(minutes=1))
        self.assertEqual(live._select_live_win_odds(self.capture)[0][2]["sourceProvider"],
                         "netkeiba_api")

    def test_no_jra_request_when_entry_finishes_too_close_to_deadline(self):
        def slow_entry(*args, **kwargs):
            self.now = RECEIVED + timedelta(minutes=1, seconds=50)
            return self.entries, self.now, ENTRY_URL
        self.entry.side_effect = slow_entry
        with self.assertRaisesRegex(WinOddsFreshnessError, "stale_over_30m"):
            live._select_live_win_odds(self.capture)
        self.session.post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
