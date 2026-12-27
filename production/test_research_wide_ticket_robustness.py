import unittest
import pandas as pd

from research_wide_ticket_robustness import analyze, summary, validate


def evidence(days=(1,2), models=('market','coherentV2')):
    rows=[]
    for day in days:
        for model in models:
            for rank, pair in enumerate(((1,2),(1,3),(2,3)),1):
                payout = 500 if day == 1 and rank == 1 else 0
                if day == 2 and rank == 3:
                    payout=200
                rows.append(dict(date=f'2026-01-{day:02}',raceID=f'20260601{day:02}01',
                                 model=model,policy='pairRank',ticket=rank,a=pair[0],b=pair[1],
                                 pairProbability=.4-rank*.05,hit=payout>0,payout=payout))
    return pd.DataFrame(rows)


class RobustnessTests(unittest.TestCase):
    def test_stress_preserves_original_stake_and_incremental_cost(self):
        r=summary(evidence().query("model == 'coherentV2'"))
        three=r['variants'][2]
        self.assertEqual((three['stakeYen'],three['payoutYen'],three['hitRaces']),(600,700,2))
        stress=three['zeroTopReturnSensitivity'][0]
        self.assertEqual(stress['originalStakeYen'],600)
        self.assertAlmostEqual(stress['returnPct'],100*200/600)
        self.assertEqual(r['increments'][1]['incrementalProfitYen'],0)
        self.assertEqual(r['increments'][1]['additionalHitRaces'],1)
        self.assertEqual(three['torigamiRaces'],1)

    def test_overlap_is_excluded_by_race_identity(self):
        r=analyze(evidence(),evidence((2,3),('coherentV2',)))
        self.assertEqual(r['overlapRaces'],1)
        c=r['cohorts']['historicalFinalOddsExcludingT10']
        self.assertEqual(c['races'],1)
        self.assertEqual(c['raceIDs'],['202606010301'])
        self.assertTrue(all(x['returnPct'] is None for x in c['models']['coherentV2']['variants'][0]['leaveOneDayOut']))
        self.assertEqual(r['pairedMarketComparisonT10'][1]['equalRaces'],2)

    def test_missing_or_unsettled_evidence_rejected(self):
        for col,value in [('payout',float('nan')),('pairProbability',float('inf')),('hit','False')]:
            f=evidence(); f[col]=f[col].astype(object); f.loc[0,col]=value
            with self.assertRaises((ValueError,TypeError)):
                validate(f)

    def test_missing_comparator_rejected(self):
        f=evidence(); f=f[~((f.model=='market')&(f.date=='2026-01-02'))]
        with self.assertRaisesRegex(ValueError,'support'):
            validate(f)

    def test_reordered_rank_rejected(self):
        f=evidence(); f.loc[0,'pairProbability']=0
        with self.assertRaisesRegex(ValueError,'descending'):
            validate(f)

    def test_duplicate_rank_rejected(self):
        f=evidence(); f.loc[0,'ticket']=2
        with self.assertRaisesRegex(ValueError,'distinct ranks'):
            validate(f)

    def test_cross_timing_result_conflict_rejected(self):
        f=evidence((2,3),('coherentV2',)); f.loc[f.hit,'payout']=300
        with self.assertRaisesRegex(ValueError,'cross-timing outcome'):
            analyze(evidence(),f)

    def test_noninteger_and_reversed_pairs_rejected(self):
        for col,value in [('a',1.5),('a',3)]:
            f=evidence(); f[col]=f[col].astype(float); f.loc[0,col]=value
            with self.assertRaises(ValueError):
                validate(f)


if __name__=='__main__':
    unittest.main()
