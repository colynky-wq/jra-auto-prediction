import unittest
import csv
from types import SimpleNamespace
from pathlib import Path

import numpy as np
from study import fit, Race, matched, forecast
from decision_v2 import challenger
from forward import audit
import json
from tempfile import TemporaryDirectory
from itertools import combinations


def read(name):
    with Path(__file__).with_name(name+".csv").open(encoding="utf8") as f:
        return list(csv.DictReader(f))


class StudyTest(unittest.TestCase):
    def test_forward(self):
        with TemporaryDirectory() as directory:
            root=Path(directory)
            self.assertEqual(audit(root)["comparable"],0)
            d=root/"20261226"
            (d/"decision_v2").mkdir(parents=True)
            rid="202600000001"
            label=dict(raceID=rid,raceDate="2026-12-26")
            post="2026-12-26T10:25:00+09:00"
            now="2026-12-26T10:00:00+09:00"
            plan=dict(label,scheduledPostJST=post)
            def dump(name,value):
                (d/name).write_text(json.dumps(value))
            dump("PaceRecordingSchedule.json",dict(races=[plan]))
            self.assertEqual(audit(root)["coverage"]["no_record"],1)
            evidence=dict(sourceProvider="jra_official_web",sourceRaceID=rid,
                          sourceRaceDateJST=d.name,receivedAtJST=now,sourceUpdatedAtJST=now)
            hs=[dict(number=i,odds=i+1,aiProbability=1/(i+1)) for i in range(1,9)]
            pairs=[dict(number1=i,number2=j,oddsLow=14,oddsHigh=16)
                   for i,j in combinations(range(1,9),2)]
            w=dict(plan,status="verified_interim",freshnessEvidence=evidence,pairs=pairs)
            f=forecast(hs,pairs)
            record=dict(f,day=d.name,version=2,raceID=rid,action="hold",researchOnly=True,
                        status="verified",scheduledPost=post,recordedAt=now,win=evidence,
                        horses=hs,officialWide=w,half=challenger(f["ai"],pairs))
            dump("decision_v2/"+rid+".json",record)
            self.assertEqual(audit(root)["coverage"]["pending"],1)
            dump("ResultData.json",[dict(label,horses=[dict(number=n,finishPosition=n)
                                                       for n in range(1,9)])])
            winners=[dict(number1=i,number2=j,hit=True,payoutPer100Yen=500)
                     for i,j in combinations(range(1,4),2)]
            dump("WideValidation.json",dict(races=[dict(label,pairs=winners)]))
            out=audit(root)
            self.assertEqual(out["comparable"],1)
            self.assertEqual(out["same"]["paid"]+out["new"]["paid"],out["scores"]["half"]["payout"])
            json.dumps(out,default=lambda v:v.item(),allow_nan=False)
            record["half"]["virtualWide"].append("9900")
            dump("decision_v2/"+rid+".json",record)
            self.assertEqual(audit(root)["coverage"]["unresolved"],1)

    def test_no_leak(self):
        for fold in read("folds"):
            if fold["beta"]:
                self.assertLess(fold["lastDay"],fold["day"])
        with self.assertRaises(ValueError):
            fit([SimpleNamespace(day="20261212")],"20261212")

    def test_non_independent(self):
        r=SimpleNamespace(links=np.array([[0,1,2],[0,3,4],[1,3,5],[2,4,5]]))
        np.testing.assert_allclose(Race.pmf(r,np.ones(4)/4,[0,1,2]),[0,.75,0,.25])

    def test_one_to_one(self):
        r=SimpleNamespace(ai=np.array([.1,.2,.101,.198,.9]),keys=range(5),picks=[0,1])
        self.assertEqual(matched(r),([0,1],[2,3]))

    def test_bridge(self):
        data=read("bridge")
        self.assertEqual(len(data),len({(r["raceID"],r["ticket"]) for r in data}))
        for cohort in ("old","mixed","sync"):
            items=[r for r in data if r["cohort"]==cohort]
            for name,flag in (("ai","original"),("half","half")):
                score=next(r for r in read("models") if r["cohort"]==cohort and r["model"]==name)
                chosen=[r for r in items if int(r[flag])]
                self.assertEqual(len(chosen),int(score["tickets"]))
                self.assertEqual(sum(int(r["paid"]) for r in chosen),int(score["payout"]))
            if cohort=="sync":
                self.assertTrue(all(int(r["halfCount"])<=int(r["originalCount"]) for r in items))
                added=[r for r in items if r["original"]=="0"]
                self.assertEqual([(r["raceID"],r["ticket"],r["paid"]) for r in added],
                                 [("202607040406","0305","1730")])

    def test_cost_and_fixed_picks(self):
        for cohort in ("old","mixed","sync","syncSamePost","syncLater"):
            budget=[r for r in read("budget") if r["cohort"]==cohort]
            self.assertEqual(len(set((r["races"],r["cost"]) for r in budget)),1)
            self.assertEqual(len(budget),5)
            groups={r["group"]:r for r in read("selection") if r["cohort"]==cohort}
            self.assertEqual(groups["matched"]["n"],groups["control"]["n"])
            self.assertEqual(float(groups["all"]["ai"]),float(groups["all"]["hit"]))


if __name__=="__main__":
    unittest.main()
