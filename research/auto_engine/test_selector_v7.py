import unittest
from selector_v7 import proposals,missingness,NEXT_TASK
class Test(unittest.TestCase):
    def fixture(self):
        return {"matchedRaces":2,"horseRows":6,"qualityIssues":1,
                "horseFieldPresence":{"bodyWeight":5,"bodyWeightChange":4},
                "raceFieldPresence":{"winOddsFreshness":1}}
    def test_incomplete(self):
        p=proposals(self.fixture())
        self.assertEqual(p[0]["id"],NEXT_TASK);self.assertEqual(p[0]["status"],"ready")
        self.assertEqual(p[0]["evidence"]["bodyWeight"]["missing"],1)
        self.assertEqual(sum(x["status"]=="ready" for x in p),1)
    def test_complete(self):
        i=self.fixture();i["horseFieldPresence"]={"bodyWeight":6,"bodyWeightChange":6};i["raceFieldPresence"]={"winOddsFreshness":2}
        self.assertFalse(any(x["status"]=="ready" for x in proposals(i)))
    def test_invalid(self):
        i=self.fixture();i["horseFieldPresence"]["bodyWeight"]=7
        with self.assertRaises(ValueError):proposals(i)
    def test_counts(self):
        p={"horses":[{"bodyWeight":400,"bodyWeightChange":0},{"bodyWeight":None},{"bodyWeight":420}],"winOddsFreshness":None}
        r=missingness([("2026-01-01",p),("2026-01-02",p)])
        self.assertEqual(r["total"],{"races":2,"horseRows":6,"missingBodyWeight":2,"missingBodyWeightChange":4,"missingWinOddsFreshness":2})
        self.assertEqual(len(r["byDate"]),2)
if __name__=="__main__":unittest.main()
