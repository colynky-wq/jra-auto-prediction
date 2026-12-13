import ast
import json
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from pathlib import Path

import numpy as np
import pandas as pd

import research_longshot_forward as wf
from research_wide_residual import revised
from research_longshot_wide_coherent import combinations_for_field


class Forward(unittest.TestCase):
    def test_never_fit_same_day(self):
        f = pd.DataFrame(dict(id=["r"]*3,odds=[2.,4.,9.],popularity=[1,2,3],
                           final=[1.8,4.5,12.],day=pd.Timestamp("2026-12-06")))
        model = wf.fit_price(f)
        with self.assertRaises(ValueError):
            wf.closing(f,model)
        f["day"] = pd.Timestamp("2026-12-12")
        q = wf.closing(f.drop(columns="final"),model)
        np.testing.assert_allclose(q,wf.closing(f.assign(final=99),model))
        self.assertAlmostEqual((1/q).sum(),(1/f.odds).sum())

    def test_quote_window(self):
        race = dict(raceDate="2026-12-13",startTime="10:00",capturedAtJST="2026-12-13T09:50:00+09:00",
                    winOddsFreshness=dict(sourceUpdatedAtJST="2026-12-13T09:49:00+09:00"))
        spec = wf.read(wf.MODEL)
        wf.check_time(race,wf.stamp("2026-12-13T09:51"),spec)
        for now in ["09:49","10:00","10:03"]:
            with self.assertRaises(ValueError):
                wf.check_time(race,wf.stamp("2026-12-13T"+now),spec)
        race["winOddsFreshness"]["sourceUpdatedAtJST"]="2026-12-13T09:21:00+09:00"
        with self.assertRaises(ValueError):
            wf.check_time(race,wf.stamp("2026-12-13T09:52"),spec)

    def test_capture_and_settlement(self):
        now = wf.stamp("2026-12-13T09:51")
        deadline = wf.stamp("2026-12-13T10:00")
        r = dict(day="2026-12-13",id="test",researchOnly=True,roster={"1":"A","2":"B"},
                 created=now.isoformat(),deadline=deadline.isoformat(),
                 candidates=[dict(rule="pair",numbers=[1,2],yen=[500,100])],
                 decisions=dict(pair=dict(quoteEV=False,closingEV=True)))
        r["fingerprint"]=wf.digest(r)
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"capture.json"
            self.assertTrue(wf.write_first(path,r,deadline,lambda:now))
            with self.assertRaises(ValueError):
                wf.write_first(path,dict(r,id="overwritten"),deadline,lambda:now)
            self.assertFalse(wf.write_first(path.with_suffix(".late"),r,deadline,lambda:deadline))
            evidence=wf.read(path)
        result=dict(raceID="test",raceDate="2026-12-13",resultUpdatedAtJST="2026-12-13T10:20",
                    horses=[dict(number=1,name="A",finishPosition=2),dict(number=2,name="B",finishPosition=1)])
        amount=dict(raceID="test",winner=2,yen=1300)
        out=wf.reconcile(evidence,result,amount)
        self.assertEqual([row["returned"] for row in out["rows"]],[0,1300])
        with self.assertRaises(ValueError):
            wf.reconcile(evidence,result,dict(amount,winner=1))
        evidence["candidates"][0]["yen"]=[100,500]
        with self.assertRaises(ValueError):
            wf.reconcile(evidence,result,amount)

    def test_wide_probabilities(self):
        pairs,_,edges=combinations_for_field(5)
        field=SimpleNamespace(pair_count=len(pairs),edges=edges,candidate_edges=np.arange(len(pairs)))
        initial=np.full(len(edges),1/len(edges))
        with patch("research_wide_residual.bins",return_value=(initial,None,["below"]*4+["buffer"]*6)):
            _,p = revised(field,{},dict(below=1.1,buffer=.9))
        self.assertAlmostEqual(p.sum(),1)
        self.assertTrue(np.all(p>0))

    def test_equivalent_previous_choices(self):
        old = pd.read_csv(wf.ROOT/"longshot_pace_20261212"/"replay.csv",index_col="id")
        d = pd.read_csv(wf.FOLDER/"win_ledger.csv")
        singles=d[d.rule.eq("single")].set_index("id")
        self.assertEqual(len(singles),67)
        for rid,g in singles.iterrows():
            self.assertEqual(ast.literal_eval(g.numbers),[old.loc[rid,"priorHorse"]])
            self.assertEqual(g.paid,old.loc[rid,"priorPay"])
        pair,=d[d.rule.eq("pair")].itertuples()
        ref=pd.read_csv(wf.ROOT/"longshot_reversal_20261213"/"decisions.csv",index_col="id")
        self.assertAlmostEqual(pair.quoteEV,ref.loc[pair.id,"newEV"],places=8)

    def test_wide_data(self):
        d=pd.read_csv(wf.FOLDER/"wide_cards.csv")
        old=pd.read_csv(wf.ROOT/"longshot_scenarios_20261212"/"tickets.csv")
        cols=["tickets","paid2","paid3"]
        def baseline(table):
            return table[table.model.eq("baseline")].set_index("raceID").sort_index()[cols]
        pd.testing.assert_frame_equal(baseline(d),baseline(old))
        for g in pd.read_csv(wf.FOLDER/"wide.csv").itertuples():
            if g.group=="all":
                self.assertTrue(np.isnan(g.adjustedROI))
                continue
            part=d[d.group.eq(g.group)&d.model.eq("adjusted")]
            paid=part["paid"+str(g.count)]
            self.assertEqual(paid.gt(0).sum(),g.adjustedHits)
            self.assertAlmostEqual(paid.mean()/g.count,g.adjustedROI)


if __name__=="__main__":
    unittest.main()
