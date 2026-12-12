import itertools
import unittest
import numpy as np
from research_longshot_wide_coherent import combinations_for_field
from wide_hit_return_challenger import optimize


class HitReturnTests(unittest.TestCase):
    def test_matches_exhaustive_outcome_union_and_return(self):
        rng=np.random.default_rng(20261211)
        for runners in (4,5,7,9):
            pairs,_,edges=combinations_for_field(runners)
            for count in (2,3):
                p=rng.dirichlet(np.ones(len(edges)))
                q=np.bincount(edges.ravel(),weights=np.repeat(p,3),minlength=len(pairs))
                odds=np.maximum(count,1.2/q*rng.uniform(1,2,len(q)))
                r=optimize(edges,p,pairs+1,np.arange(len(pairs)),odds,count=count)
                base=r['baseline'];got=r['challenger'];best=-1
                for card in itertools.combinations(range(len(pairs)),count):
                    hit=float(p[np.isin(edges,card).any(axis=1)].sum())
                    ret=float((q[list(card)]*odds[list(card)]).sum()*100)
                    if hit>=base['probabilityAnyHit']-1e-12 and ret>=base['expectedLowerPayoutYen']-1e-10:
                        best=max(best,ret)
                self.assertAlmostEqual(got['expectedLowerPayoutYen'],best,places=8)
                exact=p[np.isin(edges,got['pairIndices']).any(axis=1)].sum()
                self.assertAlmostEqual(got['probabilityAnyHit'],exact,places=12)
                self.assertGreaterEqual(got['probabilityAnyHit'],base['probabilityAnyHit'])

    def test_price_and_probability_validation(self):
        pairs,_,edges=combinations_for_field(4);p=np.ones(4)/4
        for odds in (np.full(6,np.nan),np.ones(5),np.zeros(6)):
            with self.assertRaises(ValueError):
                optimize(edges,p,pairs+1,np.arange(6),odds)
        with self.assertRaises(ValueError):
            optimize(edges,p*2,pairs+1,np.arange(6),np.ones(6)*5)

    def test_skip_is_explicit_and_not_a_loss(self):
        pairs,_,edges=combinations_for_field(4)
        r=optimize(edges,np.ones(4)/4,pairs+1,np.arange(6),np.ones(6))
        self.assertEqual(r['state'],'skip')
        self.assertNotIn('payout',r)

    def test_deterministic_ties(self):
        pairs,_,edges=combinations_for_field(4)
        args=(edges,np.ones(4)/4,pairs+1,np.arange(6),np.ones(6)*3)
        self.assertEqual(optimize(*args),optimize(*args))


if __name__=='__main__':
    unittest.main()
