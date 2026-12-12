import unittest
import numpy as np
import pandas as pd
from scipy.optimize import check_grad
from research_longshot_wide_coherent import Race, combinations_for_field, market_triples, outcome_probabilities, pair_marginals
from research_wide_direct_objective import PairObjective, evaluate, select, settle


def fixture():
    pairs,triples,edges=combinations_for_field(8)
    market=market_triples(np.geomspace(1,.05,8),triples)
    rng=np.random.default_rng(123)
    features=np.column_stack([np.log(market),rng.normal(size=(len(triples),8))])
    return Race(pd.Timestamp('2025-04-01'),features,edges,3,np.arange(len(pairs)),np.arange(len(pairs)),len(pairs))


class DirectObjectiveTests(unittest.TestCase):
    def test_analytic_gradient_matches_finite_difference_for_both_losses(self):
        for name in ('pairLogloss','marketWeightedPairLogloss'):
            o=PairObjective([fixture()],name)
            error=check_grad(lambda b:o.loss(b,.001)[0],lambda b:o.loss(b,.001)[1],np.arange(6)*.01)
            self.assertLess(error,1e-6)

    def test_coherent_model_remains_normalized(self):
        r=fixture();o=PairObjective([r],'pairLogloss');m=o.fit(.01,'pairLogloss')
        p=outcome_probabilities(r,m)
        self.assertAlmostEqual(p.sum(),1)
        self.assertAlmostEqual(pair_marginals(r,p).sum(),3)
        self.assertGreater(p[r.observed],np.exp(r.features[r.observed,0]))

    def test_future_training_rejected(self):
        r=fixture();r.day=pd.Timestamp('2026-01-01')
        with self.assertRaisesRegex(ValueError,'2025'):
            PairObjective([r],'pairLogloss')

    def test_selection_requires_probability_quality_guard(self):
        b={'name':'baseline','equalRaceBrier':.1,'equalRaceLogloss':.2,'racesHit':{'3':20}}
        worse={'name':'more_hits_but_bad_probability','equalRaceBrier':.11,'equalRaceLogloss':.21,'racesHit':{'3':30}}
        good={'name':'good','equalRaceBrier':.09,'equalRaceLogloss':.19,'racesHit':{'3':21}}
        self.assertEqual(select([b,worse])['name'],'baseline')
        self.assertEqual(select([b,worse,good])['name'],'good')

    def test_evaluation_uses_true_pair_labels(self):
        r=fixture();pairs,_,_=combinations_for_field(8)
        f=pd.DataFrame({'raceID':'202606010101','a':pairs[:,0]+1,'b':pairs[:,1]+1,
                        'hit':np.isin(np.arange(len(pairs)),r.edges[r.observed])})
        score,rows=evaluate([r],f,{'spec':'market'})
        self.assertEqual(score['races'],1)
        self.assertTrue(0<=score['equalRaceBrier']<=1)
        self.assertEqual(len(rows.iloc[0].pairs3),3)

    def test_missing_payout_excludes_race_from_all_models(self):
        r=pd.DataFrame([{'raceID':'a','date':'2026-01-01','pairs3':[[1,2],[1,3],[1,4]],'hit1':1,'hit2':1,'hit3':1},
                        {'raceID':'b','date':'2026-01-02','pairs3':[[1,2],[1,3],[1,4]],'hit1':1,'hit2':1,'hit3':1}])
        payouts=pd.DataFrame([{'raceID':rid,'a':1,'b':b,'payout':400 if b==2 else 0}
                             for rid in ('a','b') for b in (2,3,4) if not(rid=='b' and b==4)])
        result,rows=settle({'baseline':r,'challenger':r},payouts)
        self.assertEqual(result['baseline']['3']['races'],1)
        self.assertEqual(result['challenger']['3']['returnPct'],400/3)


if __name__=='__main__':
    unittest.main()
