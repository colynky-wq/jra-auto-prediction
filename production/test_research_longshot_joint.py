import unittest
import numpy as np
import pandas as pd

from research_longshot_joint import (add_third,price_decision,allocation,joint_prob,infer,
    log_scores,reprice,scores,REPORT)
from record_longshot_joint import choose


class Joint(unittest.TestCase):
    def test_third(self):
        self.assertFalse(add_third(.24,.25,1,2))
        self.assertFalse(add_third(.24,.35,1,.9))
        self.assertTrue(add_third(.24,.35,1,1))

    def test_hit_does_not_require_profit(self):
        mask=np.array([[1,0,0],[0,1,0],[1,1,0],[0,0,1]],bool)
        p=np.array([.3,.3,.1,.3])
        v=price_decision(p@mask,np.array([2.,1.9,2.1]),mask,p)
        self.assertEqual(v['priceCount'],2)
        self.assertAlmostEqual(v['projectedHit'],.7)
        self.assertAlmostEqual(v['projectedProfit'],.1)
        self.assertFalse(v['priceEntry'])

    def test_group_probabilities(self):
        p=joint_prob(np.log([2.,5.,1.,3.]),np.array([0,1,0,1]))
        np.testing.assert_allclose(p,[.5,5/9,.25,3/9])
        d=pd.DataFrame(dict(id=['a','b','a','b'],win=[0,0,0,1],p=p))
        self.assertAlmostEqual(log_scores(d,'p')[0,1],np.log(4))
        self.assertAlmostEqual(log_scores(d,'p')[1,1],np.log(3))

    def test_equal_prices(self):
        d=pd.DataFrame(dict(id=['a']*3,market=[.08,.06,.04],prior=[.09,.07,.03],
                            odds=[10.,13.,20.],estimate=[10.,13.,20.]))
        np.testing.assert_allclose(reprice(d,'prior'),d.prior)
        d.loc[0,'estimate']=20.
        self.assertLess(reprice(d,'prior')[0],d.prior[0])

    def test_no_leakage(self):
        with self.assertRaises(ValueError):
            infer(pd.DataFrame(dict(day=[pd.Timestamp('2026-01-01')])),dict(through='2026-01-01'))

    def test_budget(self):
        f=pd.DataFrame(dict(ev1=[.99,1.,1.1,.9],ev2=[1.01,.9,1.,.95],firstPaid=[0,1000,1200,0],
                            secondPaid=[1800,0,0,0]))
        v=allocation(f)['select']
        np.testing.assert_allclose(v,[10800,6000,3600,np.nan])
        s=scores('a','b',range(4),v)
        self.assertEqual((s['entered'],s['net']),(3,18600))
        with self.assertRaises(ValueError):
            scores('a','b',range(4),v,[1,2,3,4])

    def test_record_selection(self):
        d=pd.DataFrame(dict(number=[1,2,3],odds=[10.,18.,100.],p=[.09,.07,.04]))
        row=choose(d,'p','odds','test')
        self.assertEqual((row['numbers'],row['yen']),([2],[600]))
        d.loc[0,'p']=.11
        self.assertEqual(choose(d,'p','odds','test')['yen'],[300,300])
        d['p']*=.25
        self.assertFalse(choose(d,'p','odds','test')['eligible'])

    def test_saved_ledgers(self):
        x=pd.concat([pd.read_csv(p) for p in REPORT.glob('win_20*.csv')])
        self.assertEqual(x.id.nunique(),955)
        n=x.ev1.ge(1).astype(int)+x.ev2.ge(1).astype(int)
        self.assertTrue(n.eq(x['count']).all())
        ret=(x.ev1.ge(1)*x.firstPaid+x.ev2.ge(1)*x.secondPaid)*6/n
        self.assertTrue(ret.eq(x.returnYen).all())
        self.assertEqual((int(ret.sum()-600*len(x)),int(ret.gt(600).sum())),(59310,82))


if __name__=='__main__':
    unittest.main()
