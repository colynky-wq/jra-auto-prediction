import unittest
from datetime import timedelta
from pathlib import Path
from independent_ticket_review import RULES, plans, read, review, stamp, summary
from official_capture_clock import capture_schedule


class IndependentTicketsTest(unittest.TestCase):
    def test_stability_and_floor_are_strict(self):
        horses = [dict(number=i,odds=v,aiProbability=10-i) for i,v in enumerate([2,3,6,8,12,16],1)]
        old = {f"{h['number']:02d}":{"low":h["odds"]} for h in horses}
        plans1 = plans(horses,old)
        self.assertEqual(plans1[RULES[0]][0],["03"])
        self.assertEqual(plans1[RULES[1]][0],["03"])
        self.assertEqual(len(plans1[RULES[2]][0]),3)
        old["03"]["low"]=5
        self.assertEqual(plans(horses,old)[RULES[0]], ([],[]))
        old["01"]["low"]=10
        self.assertEqual(plans(horses,old)[RULES[2]], ([],[]))

    def test_audit_gate_and_cutoff(self):
        audit = {"projectionState":"verified","aligned":{"countsAreCurrent":True},
                 "generatedAtJST":"2026-12-14T12:00:00+09:00",
                 "races":[dict(raceID="x",raceDate="2026-12-13")]}
        self.assertEqual(review(Path("."),audit)["observed"],0)
        self.assertIsNone(summary([])["roi"])
        audit["cohortLockRecoveryRequired"]=True
        with self.assertRaises(ValueError):
            review(Path("."),audit)

    def test_official_post_change(self):
        race={"race_id":"202609050401","start_time":"10:00"}
        source=dict(raceID=race["race_id"],raceDate="2026-12-13",
                    scheduledPostJST="2026-12-13T10:01:00+09:00",
                    capturedAtJST="2026-12-13T09:48:16+09:00")
        early=stamp("2026-12-13T09:48:34+09:00")
        with self.assertRaisesRegex(ValueError,"outside_capture_window"):
            capture_schedule(race,source,source["raceDate"],early,True)
        later=early+timedelta(minutes=1)
        updated=capture_schedule(race,dict(source,capturedAtJST=later.isoformat()),source["raceDate"],later,True)
        self.assertEqual(updated["start_time"],"10:01")
        self.assertEqual(race["start_time"],"10:00")
        with self.assertRaisesRegex(ValueError,"does not bind"):
            capture_schedule(race,dict(source,raceID="other"),source["raceDate"],later,True)

    def test_observed_replay(self):
        root=Path(__file__).resolve().parents[1]
        audit=read(root/"AlignedPortfolioReview.json")
        selected=[r for r in audit["races"] if "2026-11-30"<=r["raceDate"]<="2026-12-13"]
        if len(selected)!=115:
            self.skipTest("historical regression cohort unavailable")
        r=review(root,{**audit,"races":selected},"2026-11-30")
        self.assertEqual(r["evaluated"],111)
        expected=[(74,7400,11430,9490),(104,19300,23220,22240),(57,17100,33630,17730)]
        for rule,values in zip(RULES,expected):
            self.assertEqual(tuple(r["totals"][rule][k] for k in ("entries","stake","pay","marketPay")),values)


if __name__=="__main__":
    unittest.main()
