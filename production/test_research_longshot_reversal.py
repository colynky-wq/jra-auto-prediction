"""Reference checks for the win forecast inversion."""
import unittest

import numpy as np
import pandas as pd

from research_longshot_reversal import ROOT, END, classify, corrected

HERE = ROOT/"longshot_reversal_20261213"


class ReversalTest(unittest.TestCase):
    def test_thresholds(self):
        values = np.array([.99999999,1.,1.05,1.06])
        self.assertEqual(classify(values).tolist(),["below","border","border","buffer"])

    def test_outcome_isolation(self):
        t = pd.DataFrame(dict(day=pd.date_range("2019-01-01",periods=8),ai1=.08,ai2=.07,
             aiRest=.85,category="below",firstPay=[1000]+[0]*7,secondPay=0))
        forecast = t.iloc[-2:]
        train = t.iloc[:-2]
        p = corrected(train,forecast)
        q = corrected(train,forecast.drop(columns=["firstPay","secondPay"]))
        np.testing.assert_allclose(p,q)
        np.testing.assert_allclose(p.sum(axis=1),1)
        with self.assertRaises(ValueError):
            corrected(t,forecast)

    def test_balances(self):
        d = pd.read_csv(HERE/"decisions.csv",parse_dates=["day"])
        d = d[d.day.le(END)]
        ref = pd.read_csv(HERE/"adjustment.csv")
        self.assertEqual(len(d),480)
        for col,key in [("ai5","annual"),("newEV","corrected"),("fixedEV","fixed")]:
            for period,g in [("recent",d),*[(str(y),s) for y,s in d.groupby(d.day.dt.year)]]:
                row, = ref[(ref.period==period)&(ref.model==key)&(ref.policy=="enter")].itertuples()
                mask = g[col].ge(1)
                paid = (5*g.firstPay+g.secondPay)[mask]
                self.assertEqual((len(paid),paid.gt(0).sum(),paid.sum()-600*len(paid)),
                                 (row.entered,row.hits,row.net))
        self.assertTrue(d.newEV.ge(1).eq(d.category.ne("border")).all())

    def test_archive(self):
        t = pd.read_csv(HERE/"timing.csv")
        self.assertTrue(t.id.is_unique)
        self.assertEqual((len(t),t.early_selected.sum(),t.final_selected.sum()),(141,19,5))
        self.assertEqual((t.early_selected&t.final_selected).sum(),1)
        for key in ["early","final"]:
            selected = t[key+"_selected"]
            self.assertTrue(t[key+"_adjusted"].notna().eq(selected).all())
            self.assertTrue(t[key+"_paid"].notna().eq(selected).all())


if __name__=="__main__":
    unittest.main()
