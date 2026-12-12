"""Outcome isolation and ledger tests for the fixed 100 yen transfer."""
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from research_longshot_second import RULES, decisions, pairs

BASE = Path(__file__).resolve().parents[1]/"research"


class SecondTest(unittest.TestCase):
    def test_ledger(self):
        folder = BASE/"longshot_second_20261212"
        old = pd.read_csv(BASE/"longshot_midband_20261212"/"disagreements.csv", index_col="id")
        d = pd.read_csv(folder/"decisions.csv", index_col="id")
        old = old.loc[old.day.le("2026-11-28")]
        self.assertEqual(set(old.index),set(d.index))
        self.assertEqual(len(d),819)
        for name, key in zip(["firstHorse","secondHorse","firstPay","secondPay"],
                             ["priorHorse","secondHorse","firstPay100","secondPay100"]):
            self.assertTrue(d[name].eq(old.loc[d.index,key]).all())
        for rule in ["conditional","noFav"]:
            self.assertTrue(d[rule].eq(d[rule+"P"].ge(d.marketP)).all())
        d["always"] = True
        d["solo"] = False
        rows = pd.read_csv(folder/"summary.csv")
        self.assertEqual(len(rows),11*len(RULES))
        for row in rows.itertuples():
            years = d.day.str[:4]
            mask = {"earlier":years.le("2021"), "recent":years.ge("2022"),
                    "allYears":years.ge("2019")}.get(row.period,years.eq(row.period))
            g = d[mask]
            amount = 100*g[row.rule].astype(int)
            payout = ((600-amount)*g.firstPay + amount*g.secondPay)//100
            self.assertEqual(len(g), row.races)
            self.assertEqual(amount.sum(), row.add*100)
            self.assertEqual(payout.gt(0).sum(), row.hits)
            self.assertEqual(payout.sum()-600*len(g), row.net)
            self.assertEqual(payout.sum()-6*g.firstPay.sum(), row.netChange)
            self.assertAlmostEqual(payout.mean()/6,row.roi,places=6)

    def test_test_year_labels_cannot_change_decision(self):
        gen = np.random.default_rng(87)
        sample = []
        for year in range(2016,2027):
            for i in range(20):
                sample.append(dict(id=str(year*100+i),day=pd.Timestamp(year,1,i+1),year=year,
                                   firstPay=1200*(i%2),secondPay=1100*(1-i%2),
                                   offset=.08,priorRatio=-.04,adjustedRatio=gen.normal(),
                                   bandRatio=gen.normal(),disagree=True,sizeBand=2,mass=.3,
                                   fav_vol=gen.random(),fav_bad=gen.random(),
                                   fav_coursePenalty=gen.normal(),fav_distPenalty=gen.normal()))
        f = pd.DataFrame(sample).set_index("id")
        before = decisions(f)
        f.loc[f.year.eq(2026), ["firstPay","secondPay"]] = 0
        after = decisions(f)
        keys = [*RULES, "conditionalP","noFavP"]
        pd.testing.assert_frame_equal(before[keys],after[keys])

    def test_band_second_excludes_longer_odds(self):
        d = pd.DataFrame(dict(id=["X"]*3, day=[pd.Timestamp("2019-02-02")]*3,year=2019,
                              number=[1,2,3], odds=[11.,12.,16.], win=0, yen=0,
                              market=[.07,.06,.05],prior=[.05,.07,.06],
                              adjusted=[.05,.07,.06],specialist=[.07,.06,np.nan]))
        pair = pairs(d).loc["X"]
        self.assertTrue(pair.disagree)
        self.assertEqual((pair.firstHorse,pair.secondHorse),(2,1))


if __name__ == "__main__":
    unittest.main()
