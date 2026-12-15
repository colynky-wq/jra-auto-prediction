import unittest
from trio_concentration_audit import coverage,quantiles,summarize
class Tests(unittest.TestCase):
    def test_coverage(self):
        t={(1,2,3):.4,(1,2,4):.3,(1,3,4):.2,(2,3,4):.1}
        p,hit,n=coverage(t,(1,2,4),2)
        self.assertAlmostEqual(p,.7)
        self.assertEqual((hit,n),(1,2))
    def test_coverage_cap(self):
        self.assertEqual(coverage({(1,2,3):1},(1,2,3),5),(1,1,1))
    def test_quantiles(self):
        self.assertEqual(quantiles([1,2,3,4,5]),[2,3,4])
    def test_empty(self):
        self.assertEqual(summarize([]),{"n":0})
if __name__=="__main__": unittest.main()
