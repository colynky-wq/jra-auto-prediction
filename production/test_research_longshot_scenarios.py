"""Check timing, roster identity, probability constraints and complete payout ledgers."""
import ast
from pathlib import Path
import unittest

import numpy as np
import pandas as pd
from scipy.special import softmax

from research_longshot_scenarios import (by_race, context, signals, styles, PACE_INPUT,
    combinations_for_field, sample_ci)
from test_research_longshot_pace import example

ROOT = Path(__file__).resolve().parents[1]/"research"
HERE = ROOT/"longshot_scenarios_20261212"


class Scenarios(unittest.TestCase):
    def test_current_race_labels_cannot_change_pace_condition(self):
        h = example()
        h["馬番"] = 1+h["馬キー"]
        h["人気"] = h["馬番"]
        h["単勝オッズ"] = 2
        h["n"] = 3
        h["着順"] = h["馬番"]
        before = context(styles(h))
        h.loc[2:3,["初角","着順","上がり3F"]] = [[2,2,45],[1,1,26]]
        after = context(styles(h))
        columns = PACE_INPUT+["usePace","duel"]
        pd.testing.assert_frame_equal(before.iloc[:2][columns],after.iloc[:2][columns])
        self.assertFalse(set(PACE_INPUT)&{"seconds","fast","won","placed","yen"})

    def test_scratched_runners_are_excluded_from_pressure(self):
        w = pd.DataFrame(dict(id="A",日付=pd.Timestamp("2026-01-01"),単勝オッズ=[3,5,6,7,np.nan],
             人気=[1,2,3,4,np.nan],number=[1,2,3,4,5],lead=.2,front=.3,kick=.6,fav=True,straight=False))
        pool = by_race(w)
        self.assertTrue(np.allclose(pool["A"][1],by_race(w.iloc[:4])["A"][1]))
        with self.assertRaises(ValueError):
            signals(pool,"A",[1,2,4,3])
        matrix = signals(pool,"A",[1,2,3,4])
        weights = softmax(matrix@np.ones(4))
        _,_,edges = combinations_for_field(4)
        marginals = np.bincount(edges.ravel(),weights=np.repeat(weights,3))
        self.assertAlmostEqual(marginals.sum(),3.)
        self.assertTrue((marginals<=1).all())

    def test_switch_reference(self):
        f = pd.read_csv(HERE/"switch.csv").query("period=='all' and method=='Two'").set_index("model")
        prior = pd.read_csv(ROOT/"longshot_pace_20261212"/"pace_ledger.csv")
        for key in ["prior","pace"]:
            self.assertEqual(len(prior),f.loc[key,"races"])
            self.assertEqual(prior[key+"Two"].sum()-600*len(prior),f.loc[key,"net"])
            self.assertEqual(prior[key+"Two"].gt(0).sum(),f.loc[key,"hits"])

    def test_wide_reconciliation(self):
        t = pd.read_csv(HERE/"tickets.csv")
        self.assertFalse(t.duplicated(["raceID","model"]).any())
        self.assertEqual(t.raceID.nunique(),415)
        for row in pd.read_csv(HERE/"wide.csv").itertuples():
            if row.group=="history":
                continue
            part = t[t.group.eq(row.group)]
            for name,tag in [("baseline","base"),("pace","pace")]:
                paid = part.loc[part.model.eq(name),"paid"+str(row.count)]
                self.assertEqual(len(paid),row.races)
                self.assertEqual(paid.gt(0).sum(),getattr(row,tag+"Hits"))
                self.assertEqual(paid.sum()-100*row.count*len(paid),getattr(row,tag+"Net"))
        old = pd.read_csv(ROOT/"wide_pair_support_20261212"/"races.csv").set_index("raceID")
        old = old[old.panel.ne("history")]
        saved = t[t.group.eq("saved") & t.model.eq("baseline")].set_index("raceID")
        shared = old.index.intersection(saved.index)
        self.assertEqual(len(shared),77)
        for rid in shared:
            self.assertEqual(ast.literal_eval(saved.loc[rid,"tickets"])[:2],ast.literal_eval(old.loc[rid,"tickets"]))
            self.assertEqual(saved.loc[rid,"paid2"],old.loc[rid,"paid"])

    def test_wide_against_coherent_baseline(self):
        frame = pd.read_csv(HERE/"wide.csv")
        all3 = frame[(frame.group=="history") & (frame["count"]==3)].iloc[0]
        self.assertEqual((all3.races,all3.baseHits),(2829,686))
        self.assertAlmostEqual(all3.baseBrier,.018270827,places=8)
        self.assertTrue(np.isnan(all3.baseROI))


if __name__=="__main__":
    unittest.main()
