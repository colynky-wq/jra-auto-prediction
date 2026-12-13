"""Causality, replay and payout checks for the pace study."""
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from research_longshot_pace import CHANGE, PACE, features

RESEARCH = Path(__file__).resolve().parents[1]/"research"
HERE = RESEARCH/"longshot_pace_20261212"


def example():
    rows = []
    for i, date in enumerate(["2026-03-01","2026-10-03","2026-12-05","2026-12-12"]):
        for j in [0,1]:
            rows.append(dict(日付=pd.Timestamp(date),レースID="2026%02d010101"%(i+1),馬キー=j,
                             障害=False,距離=[1600,1200,1600,1600][i],芝ダ="芝", 初角=j+1,
                             上がり3F=35+j, front=.2,distPenalty=.1,coursePenalty=.1,form=.6))
    return pd.DataFrame(rows)


class CheckPace(unittest.TestCase):
    def test_result_not_used_in_own_race(self):
        h = example()
        before = features(h)
        h.loc[2:3,["初角","上がり3F"]] = [[2,39],[1,32]]
        after = features(h)
        cols = CHANGE+PACE
        pd.testing.assert_frame_equal(before.loc[:3,cols],after.loc[:3,cols])
        self.assertNotEqual(before.loc[4,"kick"],after.loc[4,"kick"])
        self.assertEqual(before.loc[2,"shorten"],1.)
        self.assertEqual(before.loc[4,"extend"],1.)

    def test_frozen_dates_do_not_feed_one_another(self):
        h = example()
        before = features(h)
        h.loc[4:5,["初角","上がり3F","距離","芝ダ"]] = [2,40,2200,"ダ"]
        after = features(h)
        pd.testing.assert_frame_equal(before.loc[6:,CHANGE+PACE],after.loc[6:,CHANGE+PACE])
        self.assertTrue(np.isfinite(after[CHANGE+PACE].to_numpy()).all())

    def test_ledger(self):
        ledger = pd.read_csv(HERE/"pace_ledger.csv",index_col="id")
        old = pd.read_csv(RESEARCH/"longshot_midband_20261212"/"disagreements.csv",index_col="id")
        old = old.loc[old.day.le("2026-11-28")]
        self.assertTrue(ledger.index.is_unique and ledger.index.equals(old.index))
        self.assertTrue(ledger.priorBand.eq(old.priorHorse).all())
        self.assertTrue(ledger.priorSecond.eq(old.secondHorse).all())
        self.assertTrue(ledger.priorTwo.eq(5*old.firstPay100+old.secondPay100).all())
        swaps = ledger[ledger.kind.eq("swapped")]
        self.assertTrue(swaps.paceTwo.eq((old.firstPay100+5*old.secondPay100).loc[swaps.index]).all())
        self.assertTrue(ledger["diff"].eq(ledger.paceTwo-ledger.priorTwo).all())
        self.assertTrue(ledger.loc[ledger.kind.eq("same"),"diff"].eq(0).all())
        for row in pd.read_csv(HERE/"fixed.csv").itertuples():
            if row.model!="pace" or row.method!="Two" or not row.period.isdigit():
                continue
            g = ledger[ledger.day.str.startswith(row.period)]
            self.assertEqual(len(g),row.races)
            self.assertEqual(g.paceTwo.gt(0).sum(),row.hits)
            self.assertEqual(g.paceTwo.sum()-600*len(g),row.net)

    def test_selected_cohorts_reconcile(self):
        frame = pd.read_csv(HERE/"selection.csv")
        for _, g in frame.groupby(["period","method"]):
            def values(model, group):
                return g.loc[g.model.eq(model)&g.group.eq(group),["races","hits","net"]].sum()
            for model in ["change","pace","both"]:
                self.assertTrue(values(model,"own").eq(values(model,"shared")+values(model,"added")).all())
                self.assertTrue(values("prior","own").eq(values(model,"sharedPrior")+values(model,"removed")).all())


if __name__ == "__main__":
    unittest.main()
