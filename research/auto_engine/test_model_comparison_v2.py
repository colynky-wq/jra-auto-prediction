import math
import unittest
from model_comparison_v2 import distributions, validate_tables, targets, metrics, model_tables, summarize, race_metrics

class ComparisonTests(unittest.TestCase):
    def test_mass_and_coverage(self):
        d=distributions({1:4,2:3,3:2,4:1})
        validate_tables(d,[1,2,3,4])
        self.assertEqual(len(d["trio"]),4)
        self.assertEqual(len(d["wide"]),6)
        self.assertAlmostEqual(sum(d["wide"].values()),3)
        self.assertAlmostEqual(sum(d["trio"].values()),1)

    def test_three_horses(self):
        d=distributions({1:3,2:2,3:1})
        validate_tables(d,[1,2,3])
        self.assertAlmostEqual(d["trio"][(1,2,3)],1)
        self.assertAlmostEqual(d["wide"][(1,2)],1)

    def test_joint_corruption(self):
        d=distributions({1:4,2:3,3:2,4:1})
        d["wide"][(1,2)]+=.01
        d["wide"][(1,3)]-=.01
        with self.assertRaises(ValueError): validate_tables(d,[1,2,3,4])

    def test_tie_rejected(self):
        with self.assertRaises(ValueError): targets({"1":1,"2":2,"3":2},[1,2,3])

    def test_nonfinisher(self):
        t=targets({"1":1,"2":2,"3":3,"4":None},[1,2,3,4])
        self.assertEqual(len(t["wide"]),3)

    def test_probability_metrics(self):
        v=metrics({(1,):.9,(2,):.1},{(1,)})
        self.assertAlmostEqual(v["brier"],.01)
        self.assertEqual(v["top1Hit"],1)
        self.assertTrue(math.isfinite(v["binaryLogLoss"]))

    def test_equal_cohort(self):
        p={"horses":[{"number":n,"aiProbability":a,"marketProbability":b} for n,a,b in [(1,60,40),(2,20,30),(3,10,20),(4,10,10)]]}
        d=model_tables(p)
        t=targets({"1":1,"2":2,"3":3,"4":4},[1,2,3,4])
        row={"date":"2026-12-13","metrics":race_metrics(d,t)}
        s=summarize([row],tuple(d))
        self.assertEqual(len(s),3)
        self.assertTrue(all(v["races"]==1 for m in s.values() for v in m.values()))
        self.assertAlmostEqual(s["win"]["market"]["meanBrierDeltaVsMarket"],0)

if __name__=="__main__": unittest.main()
