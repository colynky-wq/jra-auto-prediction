"""Regression checks for shared-ticket attribution, fixed counts and missing payouts."""
import unittest

import pandas as pd

from research_wide_return_attribution import analyze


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
