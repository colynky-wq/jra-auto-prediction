"""Regression checks for shared-ticket attribution, fixed counts and missing payouts."""
import unittest

import pandas as pd

from research_wide_return_attribution import analyze, analyze_available_settlements


def evidence():
    rows = []
    for day, rid in (("2026-01-01", "202606010101"), ("2026-01-02", "202606010201")):
        for model in ("market", "coherentV2"):
            picks = [(1, 2), (2, 3), (3, 4) if model == "market" else (1, 3)]
            for policy in ("pairRank", "maximumAnyHit"):
                for n, (a, b) in enumerate(picks, start=1):
                    payout = 400 if day == "2026-01-01" and (a,b) == (1,2) else 0
                    if day == "2026-01-02" and (a,b) == (1,3):
                        payout = 1600
                    rows.append(dict(date=day, raceID=rid, model=model, policy=policy, ticket=n,
                                     a=a, b=b, pairProbability=.1, probabilityAnyHit=.25,
                                     hit=payout>0, payout=payout))
    return pd.DataFrame(rows)


class ReturnAttributionTests(unittest.TestCase):
    def test_one_unique_hit_explains_entire_paired_difference(self):
        result = analyze(evidence())
        a = result["attribution"]
        self.assertEqual(a["payoutDifferenceYen"], 1600)
        self.assertEqual(a["aiOnly"], dict(tickets=2, hitTickets=1, payoutYen=1600))
        self.assertEqual(a["commonTickets"]["payoutYen"], 400)
        self.assertEqual(a["commonTicketCountByRace"], {"2":2})
        self.assertEqual((a["aiPaysMoreRaces"], a["equalPayoutRaces"]), (1,1))
        three = [r for r in result["fixedVariants"]
                 if r["model"] == "coherentV2" and r["policy"] == "pairRank" and r["ticketsPerRace"] == 3][0]
        self.assertEqual((three["stakeYen"], three["payoutYen"]), (600,2000))
        self.assertAlmostEqual(three["leaveOneDayOut"][1]["returnPct"], 400/300*100)

    def test_unsettled_or_conflicting_shared_payout_is_rejected(self):
        bad = evidence()
        bad.loc[0, "payout"] = float("nan")
        with self.assertRaises(ValueError):
            analyze(bad)
        bad = evidence()
        row = bad.index[(bad.model=="coherentV2") & (bad.a==1) & (bad.b==2)][0]
        bad.loc[row, "payout"] = 500
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            analyze(bad)

    def test_partial_payout_excludes_whole_race_for_every_candidate(self):
        data = evidence()
        data.loc[0, "payout"] = float("nan")
        before = data.copy(deep=True)
        result = analyze_available_settlements(data)
        pd.testing.assert_frame_equal(data, before)
        coverage = result["settlementCoverage"]
        self.assertEqual((coverage["inputRaces"], coverage["settledRaces"],
                          coverage["incompletePayoutRaces"], coverage["excludedTickets"]),
                         (2, 1, 1, 12))
        self.assertEqual(coverage["incompletePayoutRaceIDs"], ["202606010101"])
        self.assertEqual(coverage["missingPayoutTickets"], 1)
        self.assertEqual(result["attribution"]["payoutDifferenceYen"], 1600)
        self.assertTrue(all(v["races"] == 1 for v in result["fixedVariants"]))
        self.assertEqual(result["status"], "settled_subset")

    def test_all_payouts_pending_has_no_return_metrics(self):
        data = evidence()
        data["payout"] = float("nan")
        result = analyze_available_settlements(data)
        self.assertEqual(result["status"], "awaiting_complete_payout")
        self.assertEqual(result["settlementCoverage"]["incompletePayoutRaces"], 2)
        self.assertIsNone(result["attribution"])
        self.assertEqual(result["fixedVariants"], [])

    def test_incomplete_race_does_not_hide_invalid_known_evidence(self):
        for column, value in (("pairProbability", float("inf")),
                              ("payout", -100), ("ticket", 3)):
            with self.subTest(column=column):
                data = evidence()
                data.loc[0, "payout"] = float("nan")
                data.loc[1, column] = value
                with self.assertRaises(ValueError):
                    analyze_available_settlements(data)
        data = evidence()
        data.loc[0, "payout"] = float("nan")
        data = data.drop(index=1)
        with self.assertRaises(ValueError):
            analyze_available_settlements(data)

    def test_fully_settled_input_preserves_original_metrics(self):
        data = evidence()
        expected = analyze(data)
        actual = analyze_available_settlements(data)
        self.assertEqual(actual["settlementCoverage"]["incompletePayoutRaces"], 0)
        self.assertEqual({k: actual[k] for k in expected}, expected)

    def test_missing_comparator_race_and_duplicate_rank_are_rejected(self):
        bad = evidence()
        bad = bad.loc[~((bad.model=="coherentV2") & (bad.raceID=="202606010201"))]
        with self.assertRaisesRegex(ValueError, "identical races"):
            analyze(bad)
        bad = evidence()
        bad.loc[0, "ticket"] = 2
        with self.assertRaisesRegex(ValueError, "ticket rank"):
            analyze(bad)


if __name__ == "__main__":
    unittest.main()
