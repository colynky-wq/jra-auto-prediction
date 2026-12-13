import ast
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from research_longshot_value import ROOT, calibrate, END, read
from research_wide_value_snapshot import write_snapshot

HERE = ROOT/"longshot_value_20261213"


class TestValue(unittest.TestCase):
    def test_probabilities_are_future_blind(self):
        f = pd.DataFrame(dict(day=pd.date_range("2020-01-01",periods=80),
               firstPay=[1200,0,0,0,0,0,0,0]*10,secondPay=[0,1300,0,0,0,0,0,0]*10,
               firstmarket=.065,secondmarket=.061,firstprior=.071,secondprior=.060,
               mass=.25,sizeBand=2,disagree=[True,False]*40))
        train,test = f.iloc[:60],f.iloc[60:]
        for ai in [True,False]:
            p = calibrate(train,test,ai)
            self.assertTrue(np.allclose(p.sum(1),1) and (p>0).all())
            self.assertTrue(np.array_equal(p,calibrate(train,test.drop(columns=["firstPay","secondPay"]),ai)))
            with self.assertRaises(ValueError):
                calibrate(test,train,ai)

    def test_win_totals(self):
        ledger = pd.read_csv(HERE/"ledger.csv",parse_dates=["day"],index_col="id")
        h = ledger[ledger.day.le(END)]
        self.assertEqual(len(h),819)
        self.assertTrue(h.disagree.all() and h.index.is_unique)
        prior = pd.read_csv(ROOT/"longshot_pace_20261212"/"pace_ledger.csv",index_col="id")
        self.assertTrue((5*h.firstPay+h.secondPay).eq(prior.loc[h.index,"priorTwo"]).all())
        returns = pd.read_csv(HERE/"returns.csv")
        for units in [5,6]:
            p = (h.ai1*h.firstodds*units+h.ai2*h.secondodds*(6-units))/6
            self.assertTrue(np.allclose(p,h["ai"+str(units)]))
            for shock in [1,.95]:
                ref = returns[(returns.period=="selected") & (returns.rule=="ai") &
                              (returns.firstYen==100*units) & (returns.shock==shock)].iloc[0]
                t = h[p*shock>=1]
                pay = units*t.firstPay+(6-units)*t.secondPay
                self.assertEqual((len(t),pay.gt(0).sum(),pay.sum()-600*len(t)),(ref.entered,ref.hits,ref.net))

    def test_decomposition(self):
        parts = pd.read_csv(HERE/"decomposition.csv")
        years = pd.read_csv(HERE/"years.csv")
        for model,g in parts.groupby("model"):
            data = years[years.model.eq(model)].set_index("year")
            gap = data.loc[2026,"roi"]-data.loc[2025,"roi"]
            self.assertAlmostEqual(g.frequencyPP.sum()+g.oddsPP.sum(),gap)
            self.assertTrue(np.allclose(data.roiPart1+data.roiPart2,data.roi))

    def test_prices_and_settlements(self):
        cards = pd.read_csv(HERE/"wide_ledger.csv",dtype={"id":str})
        self.assertEqual(len(cards),38)
        self.assertFalse(cards.duplicated(["id","count"]).any())
        self.assertTrue(cards.ageSec.between(0,1800).all())
        receipts = {r["raceID"]:{(a,b):v for a,b,v in r["pairs"]}
                    for r in read(ROOT/"wide_pair_support_20261212"/"payments.json")}
        for t in cards.itertuples():
            tickets = ast.literal_eval(t.tickets)
            self.assertEqual(t.count,len(set(tickets)))
            self.assertEqual(t.paid,sum(receipts[t.id].get(p,0) for p in tickets))
            self.assertEqual(t.keep,t.forecast>=100)
            self.assertEqual(t.robust,.95*t.forecast>=100)

    def test_read_only_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp, patch("research_wide_value_snapshot.quote_ledger",
                                                       return_value=[{"id":"test"}]):
            path = Path(tmp)/"sample.csv"
            write_snapshot([], "2026-12-12",path)
            with self.assertRaises(FileExistsError):
                write_snapshot([], "2026-12-12",path)


if __name__=="__main__":
    unittest.main()
