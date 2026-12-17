import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from frozen_market_daily import main, summary
import frozen_market_diagnostic as study
from market_shrink_shadow import record_best_effort
from test_evaluate_market_shrink_shadow import audit_for
from test_market_shrink_shadow import fixture


def horse(n):
    return dict(number=n, probabilitiesPct={
        e: {m: 25 * k for m in study.review.SERIES}
        for k, e in enumerate(("win", "top2", "top3"), 1)})


def primary_quote():
    evidence = study.validate_win_odds_freshness(
        {"data": {"official_datetime": "2026-12-19T11:48:00+09:00"}},
        study.stamp("2026-12-19T11:49:00+09:00"))
    evidence["publicationFreshnessStatus"] = "verified_within_30m"
    return dict(fixture(), raceDate="2026-12-19", capturedAtJST="2026-12-19T11:50:00+09:00",
                winOddsFreshness=evidence)


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.shadow = dict(horses=[horse(n) for n in (4, 3, 2, 1)])
        self.row = dict(day="2026-12-13", models=study.forecast(self.shadow),
                        finish=(1, 2, 3), receipt={"01": 450})

    def test_tie_uses_only_number(self):
        self.shadow["actualFinish"] = {"4": 1}
        self.assertEqual(study.forecast(self.shadow)["existingAI"][0], 1)

    def test_invalid_probability(self):
        self.shadow["horses"][0]["probabilitiesPct"]["win"]["existingAI"] = float("nan")
        with self.assertRaises(ValueError):
            study.forecast(self.shadow)

    def test_duplicate(self):
        self.shadow["horses"].append(horse(1))
        with self.assertRaises(ValueError):
            study.forecast(self.shadow)

    def test_missing_receipt_not_loss(self):
        r = study.summarize([dict(self.row, receipt=None)], "existingAI")
        self.assertIsNone(r["roiPct"])
        self.assertEqual(r["hits"], 1)
        self.assertEqual(r["stakeYen"], 0)

    def test_equal_stakes_and_day_sensitivity(self):
        loss = dict(self.row, day="2026-12-12", finish=(2, 1, 3), receipt={"02": 700})
        rows = [self.row, loss]
        r = study.summarize(rows, "marketOnly")
        self.assertEqual(r["roiPct"], 225)
        self.assertEqual(r["roiPctOmittingDay"][loss["day"]], 450)
        self.assertEqual(r["events"]["win"]["brier"], 0.1875)
        self.assertIsNone(study.paired(rows)["win"]["existingAI"]["pairedDayBootstrap95"])

    def test_follow_up_excludes_checkpoint(self):
        self.assertEqual(study.follow_up([self.row])["models"], {})
        new = dict(self.row, day="2026-12-14", receipt=None)
        later = study.follow_up([self.row, new])
        self.assertEqual(later["races"], 1)
        self.assertIsNone(later["models"]["existingAI"]["roiPct"])

    def test_output_cannot_target_repository(self):
        with self.assertRaises(ValueError):
            main(study.ROOT / "reports", "sample")

    def test_daily_report_missing_settlement(self):
        later = study.follow_up([dict(self.row, day="2026-12-14", receipt=None)])
        report = dict(later, followUp=study.follow_up([]), commit="sample", auditAt="test",
                      upstream=dict(frozenSnapshots=2, pairedAuditedRaces=2,
                                    notAuditedOrNotSettled=0, resultExcluded=0),
                      exclusions={"netkeibaOutsideJraCohort": 1}, auditIssues=0)
        text = summary(report)
        self.assertIn("対象データ待ち", text)
        self.assertIn("|未精算|", text)
        self.assertIn("netkeiba取得分 1件", text)
        self.assertNotIn("0.00%", text)

    def test_primary_feed_outside_jra_cohort_is_counted_without_settlement(self):
        race = primary_quote()
        audit = audit_for(race)
        audit["generatedAtJST"] = "2026-12-19T19:00:00+09:00"
        bundle = dict(fingerprint="frozen-bundle", prediction=race)
        with TemporaryDirectory() as folder, patch.object(
                study.review.capture, "load", return_value=bundle):
            record_best_effort(folder, race, first_formal_capture=True,
                               clock=lambda: study.stamp(race["capturedAtJST"]))
            report = study.evaluate(Path(folder), audit)
        for group in (report, report["followUp"]):
            self.assertEqual(group["exclusions"], {"netkeibaOutsideJraCohort": 1})
            self.assertEqual(group["races"], 0)
            self.assertEqual(group["models"], {})

    def test_unknown_or_future_source_stops_comparison(self):
        for key, value in (("sourceProvider", "other"),
                           ("sourceUpdatedAtJST", "2026-12-19T11:51:00+09:00")):
            race = primary_quote()
            race["winOddsFreshness"][key] = value
            with self.subTest(field=key), self.assertRaises(ValueError):
                study.exclusion_reason(race)

    def test_late_shadow(self):
        p = dict(raceDate="2026-12-13", startTime="10:00", capturedAtJST="2026-12-13T09:50:00+09:00")
        with self.assertRaises(ValueError):
            study.review.expected_window(p, dict(p, recordedAtJST="2026-12-13T09:52:01+09:00"))


if __name__ == "__main__":
    unittest.main()
