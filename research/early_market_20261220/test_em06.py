import json,unittest
from pathlib import Path
import em06 as s,em06_depth as depth,em06_pay as pay
class EarlyMarket(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=s.main()
        cls.depth=depth.run()
        cls.paid=pay.settle()
    def test_archived(self):
        r=self.data['19']['versus_final']
        self.assertEqual([r['n'],r['early']['wins'],r['early']['cover'],r['early']['podium'],r['stable']],[33,12,21,22,19])
    def test_membership(self):
        prices={1:2,2:2,3:4,4:5,5:5,6:5}
        self.assertEqual(depth.member(prices,1,2),.5)
        self.assertEqual(depth.member(prices,5,4),2/3)
        self.assertEqual(depth.member(prices,6,4),1)
    def test_predeclared(self):
        a=self.data['20']
        self.assertEqual(a['ties'],1)
        self.assertEqual(a['versus_final']['n']+a['ties']+sum(a['exclusions'].values()),35)
        self.assertEqual(a['all_with_split_ties']['cover'],self.depth['night20']['avg']['winner3']*self.depth['night20']['n'])
    def test_matched(self):
        for label in ['live','no_current','live_market_vs_no_current']:
            a=self.data[label]
            self.assertEqual(a['n'],a['early']['n'])
            self.assertEqual(a['n'],a['late']['n'])
            self.assertEqual(a['stable']+a['different_early']['n'],a['n'])
    def test_morning(self):
        a=self.data
        self.assertEqual([a[t]['available'] for t in ('0838','0907','morning')],[20,18,34])
        self.assertEqual(a['morning']['fresh_at_090743'],17)
    def test_audit_79(self):
        self.assertEqual(self.depth['prior_am']['n'],79)
        self.assertEqual(self.depth['am']['n'],299)
        self.assertAlmostEqual(self.depth['prior_am']['avg']['first3'],50/79)
        self.assertAlmostEqual(self.depth['prior_am']['avg']['updated3'],50.5/79)
    def test_truncation(self):
        for name in ['prior_am','night_am','night_live']:
            a=self.depth[name]['avg']
            self.assertLessEqual(a['narrow_to3'],a['first5'])
    def test_proof(self):
        for x in self.paid['paired'].values():self.assertEqual(x['differences_to_approx'],0)
        self.assertEqual(len(set(x['n'] for x in self.paid['paired'].values())),1)
    def test_concentration(self):
        for name,rows in self.depth['concentration'].items():
            low,high=rows['below_half'],rows['at_least_half']
            self.assertEqual(low['n']+high['n'],self.depth[name]['n'])
            self.assertAlmostEqual(low['cover3']+high['cover3'],self.depth[name]['avg']['winner3']*self.depth[name]['n'])
            self.assertLess(low['avg_mass'],.5)
            self.assertGreaterEqual(high['avg_mass'],.5)
    def test_replay(self):
        for name,actual in [('result',self.data),('depth',self.depth),('paid',self.paid)]:
            self.assertEqual(json.loads(Path('em06_'+name+'.json').read_bytes()),actual)
if __name__=='__main__':unittest.main()
