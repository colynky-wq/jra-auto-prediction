import unittest, json, sys
from pathlib import Path
import em05 as m

class Check(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.early=m.early()
        cls.hist=m.historical()
        cls.roi=m.previous()
    def test_coverage(self):
        self.assertEqual([x['cumulative'] for x in self.early.values()],[[20,29,35],[22,28,35]])
        for a in self.early.values():
            recs=a['primary']['records']
            self.assertEqual(len(set(x[0] for x in recs)),35)
            self.assertEqual(a['primary']['counts']['within30_at_09'],0)
            self.assertEqual([r[4] for r in recs],[r[4] for r in a['first']['records']])
    def test_cutoff(self):
        d=self.early['2026-12-19']
        self.assertEqual(d['late']['counts']['records'],16)
        self.assertNotIn(17278966472,{r[1] for r in d['primary']['records']})
        self.assertNotIn('wins',self.early['2026-12-20']['primary']['counts'])
    def test_result(self):
        a=self.early['2026-12-19']['primary']['counts']
        self.assertEqual([a[k] for k in ['usable','wins','podiums','winner_in_first3','final_first']],[33,12,22,21,19])
        self.assertEqual(self.early['2026-12-19']['night_morning']['n'],15)
    def test_ties(self):
        self.assertEqual(m.leaders({3:2.4,1:2.4,2:8}),[1,3])
        a=self.hist['over30']
        self.assertEqual([a[k]['n'] for k in ('all','same','changed')]+[a['ties']],[111,92,14,5])
        self.assertEqual(self.hist['earlier'],111)
    def test_pair(self):
        a=self.hist['all']['all']
        self.assertEqual([a[k]['placepay'] for k in ('old','new')],[9680,9675])
        self.assertAlmostEqual(a['new']['brier']-a['old']['brier'],-.00073020264)
    def test_bootstrap(self):
        p=self.roi
        self.assertEqual(p['reference']['by_group']['1']['gross'],10310)
        self.assertEqual(p['bands']['days'],11)
        self.assertLess(p['omitted_day'][:,1].max(),100)
        lo,hi=p['bands']['difference_1_minus_0']
        self.assertLess(lo,0);self.assertGreater(hi,0)
if __name__=='__main__':unittest.main(argv=[sys.argv[0]])
