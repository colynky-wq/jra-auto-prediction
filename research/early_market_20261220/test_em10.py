import unittest,sys,json
from pathlib import Path
import numpy as np
from em10 import decide,top5
from em10_allocation import allocate,run

class Lists(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=json.loads(Path('em10_result.json').read_bytes())
        cls.supp=json.loads(Path('em10_allocation.json').read_bytes())
    def pick(self,p,hr,cat):
        return decide(np.array(p,dtype=float),np.array(hr),np.array(cat),np.arange(len(p))+1)
    def test_unique(self):
        result=self.pick([8,7,6,5,4,3,2,1],[9,9,9,9,9,3,1,2],['unknown']*5+['horse']*3)
        self.assertEqual((result['added'],result['removed']),(6,4))
        self.assertEqual(sum(result['test']),5)
        self.assertEqual(sum(result['six_test']),6)
    def test_tie(self):
        result=self.pick([9,8,7,6,4,4,2],[9]*6+[1],['both']*6+['horse'])
        self.assertEqual(result['reason'],'fifth_tie')
        np.testing.assert_allclose(result['test'],[1,1,1,1,.5,.5,0])
    def test_order(self):
        r=self.pick([9,8,7,6,4,3,3],[9]*5+[1,1],['unknown']*5+['horse']*2)
        self.assertEqual(r['added'],5)
    def test_none(self):
        r=self.pick([9,8,7,6,5,4],[2]*6,['both']*6)
        np.testing.assert_array_equal(r['test'],r['base'])
        np.testing.assert_array_equal(r['six_test'],r['six'])
    def test_small(self):
        for n in (2,3,4,5,6,7,8,18):
            self.assertAlmostEqual(sum(top5(np.ones(n))),min(5,n))
    def test_budget(self):
        pool={'a':np.array([.5,.25,.15,.04,.03,.02,.01]),'b':np.ones(10)/10,'c':np.ones(4)/4}
        self.assertEqual(allocate(pool),{'a':3,'b':7,'c':4})
    def test_counts(self):
        for key in ['evening','matched_am','other_am']:
            a=self.data[key]
            self.assertEqual(sum(a['counts'].values()),a['n'])
            self.assertEqual(a['test']['win']-a['base']['win'],a['five']['gained']-a['five']['lost'])
            self.assertEqual(a['six_test']['win']-a['six']['win'],a['six_diff']['gained']-a['six_diff']['lost'])
            self.assertEqual(a['swap_sums']['added_win'],a['five']['gained'])
            self.assertEqual(a['swap_sums']['removed_win'],a['five']['lost'])
    def test_reference(self):
        old=json.loads(Path('em06_depth.json').read_bytes())
        for k,ref in [('evening','evening'),('matched_am','am_matched')]:
            self.assertAlmostEqual(self.data[k]['base']['win'],old[ref]['avg']['winner5']*79)
        self.assertEqual(sum(self.data[k]['n'] for k in ['matched_am','other_am']),299)
        self.assertEqual(sum(self.data[k]['base']['win'] for k in ['matched_am','other_am']),self.supp['am']['full']['totals']['before'])
    def test_full_replay(self):
        self.assertEqual(run(),self.supp)
    def test_equal(self):
        for slot in ['prior','am']:
            for d in self.supp[slot]['restricted']['daily'].values():
                self.assertEqual(d['actual_slots'],d['baseline_slots'])
if __name__=='__main__':unittest.main(argv=[sys.argv[0]])
