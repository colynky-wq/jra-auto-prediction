import copy
import unittest
from auto_research_engine import analyze, PROTOCOL, calibration

def fixture():
    t={"betType":"wide","probabilityPct":20,"unitYen":100,"payoutYen":200,"hit":True}
    r={"raceDate":"2026-12-13","raceID":"1","resultState":"matched","settled":True,
       "totalStakeYen":100,"returnYen":200,"hitAny":True,"legs":[t],
       "planType":"wide_focus","referenceSettled":True,"commonWideReference":[t]}
    a={"projectionState":"verified","protocolVersion":PROTOCOL,"generatedAtJST":"2026-12-13T16:37:06+09:00",
       "formalRecommendationsEnabled":False,"autoBetEnabled":False,"races":[r],
       "aligned":{"countsAreCurrent":True,"racesObserved":1,"matchedResultRaces":1,
                  "overall":{"settledSelectedRaces":1,"stakeYen":100,"returnYen":200,"hitAnyRaces":1}},
       "quality":{"issues":[{"code":"capture_missing_after_window"}],"status":"attention_required"},
       "betaDecision":{"eligibleForResearchBeta":False}}
    d={"source":{"generatedAtJST":a["generatedAtJST"]},"researchOnly":True,
       "automaticBettingEnabled":False,"diagnosticsCurrent":False,"status":"blocked_quality"}
    return a,d

class Tests(unittest.TestCase):
    def test_blocked_but_descriptive(self):
        a,d=fixture()
        x=analyze(a,d)
        self.assertEqual(x["status"],"blocked_for_confirmation")
        self.assertEqual(x["portfolio"]["roi"],2)
        self.assertEqual(x["portfolio"]["roiWithoutLargestPayout"],0)
        self.assertEqual(x["wideReferenceCalibration"]["observedHits"],1)
        self.assertFalse(x["promotionApproved"])
        self.assertFalse(x["autoBetEnabled"])

    def test_stale(self):
        a,d=fixture()
        d["source"]["generatedAtJST"]="wrong"
        with self.assertRaises(ValueError): analyze(a,d)

    def test_duplicate(self):
        a,d=fixture()
        a["races"].append(copy.deepcopy(a["races"][0]))
        with self.assertRaises(ValueError): analyze(a,d)

    def test_bad_total(self):
        a,d=fixture()
        a["aligned"]["overall"]["returnYen"]=300
        with self.assertRaises(ValueError): analyze(a,d)

    def test_bad_leg(self):
        a,d=fixture()
        a["races"][0]["returnYen"]=300
        with self.assertRaises(ValueError): analyze(a,d)

    def test_unverified(self):
        a,d=fixture()
        a["projectionState"]="stale"
        with self.assertRaises(ValueError): analyze(a,d)

    def test_empty(self):
        self.assertEqual(calibration([])["tickets"],0)
        self.assertIsNone(calibration([])["bins"][0]["observedRate"])

if __name__=="__main__": unittest.main()
