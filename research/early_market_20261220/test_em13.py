"""Run directly from the research directory after the EM-13 analyses."""
import em13_rank as r,em13_trio as t,em13_check as c
import numpy as np,unittest,json
from pathlib import Path
def read(name):return json.loads(Path(name+'.json').read_text())
class Check(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.q=read('em13_trio');cls.r=read('em13_rank');cls.x=r.samples(r.em12.load())
    def test_previous(self):
        old=read('em12_agreement')
        for n,s in [('prior','prior'),('matched_am','matched_am'),('other_am','other')]:
            for k in ['n','pod']:
                self.assertEqual(self.r[n]['favorite'][k],old[s]['agree'][k])
        self.assertEqual(len(self.r['prior']['misses']),4)
    def test_pair_blind(self):
        g=r.ranked(self.x['prior']);g=g[g.mr>1]
        for k in ['high','exact']:
            old=r.compare(g,k);new=r.compare(g.assign(pod=0,won=0),k)
            for key in ['paired_yes','paired_no']:
                self.assertEqual(old[key]['avg_share'],new[key]['avg_share'])
                self.assertEqual(old[key]['n'],new[key]['n'])
    def test_pair_totals(self):
        for group in self.r.values():
            for key in ['high','exact','high_known','exact_known','high_all_history','exact_all_history']:
                a=group[key]
                self.assertEqual(a['paired_yes']['pod']-a['paired_no']['pod'],a['only_yes']-a['only_no'])
                for k in ['yes','no','paired_yes','paired_no']:
                    self.assertEqual(a[k]['n'],sum(z[k]['n'] for z in a['by_rank'].values()))
    def test_uniform(self):
        for n in [3,6,13,18]:
            mass,pod=t.distribution(np.full(n,1/n))
            np.testing.assert_allclose(mass,1/len(mass))
            np.testing.assert_allclose(pod,3/n)
    def test_unordered(self):
        p=np.array([.18,.32,.27,.12,.11])
        mass,pod=t.distribution(p)
        combos,_=t.indices(len(p))
        np.testing.assert_allclose(mass,[c.true_prob(p,seq) for seq in combos])
        np.testing.assert_allclose(pod,[sum(w for w,comb in zip(mass,combos) if i in comb) for i in range(len(p))])
    def test_asof(self):
        hist={};t.hist.history(hist)
        g=next(iter(self.x['prior'].groupby('rid')))[1].sort_values('num')
        raw=hist[g.rid.iloc[0]]['prior'][0]
        a=t.predict(g,raw);b=t.predict(g.assign(won=0,pos=0,pod=0,odds=-1),raw)
        for k in a[0]:
            np.testing.assert_array_equal(a[0][k][0],b[0][k][0])
        with self.assertRaises(AssertionError):t.predict(g.assign(nm='bad'),raw)
    def test_ties(self):
        for key,n in [('19night',33),('20night',33),('20morning',32)]:
            self.assertEqual(self.q[key]['n'],n)
            self.assertEqual(self.q[key]['excluded'],[] if key=='19night' else ['202606050607'])
            self.assertNotIn('blend',self.q[key]['ticket'])
    def test_settle(self):
        old=read('em12_payout')
        for k in ['prior','am','19night','20night','20morning']:
            a=self.q[k]['ticket']['adaptive'];b=old[k]['trio']
            self.assertEqual(a['hit'],b['hit'])
            self.assertEqual(a['gross'],b['gross'])
        for k,v in self.q.items():
            for row in v['ticket'].values():
                self.assertEqual(row['stake'],v['n']*100)
                self.assertEqual(row['hit'],v['ticket']['market']['hit']+row['gained']-row['lost'])
    def test_overlaps(self):
        for k,v in read('em13_check').items():
            for label in ['blend','adaptive']:
                a=self.q[k]['ticket'][label]
                self.assertEqual(v['both']+v[label]['only'],a['hit'])
                self.assertEqual(v['common_gross']+v[label]['only_gross'],a['gross'])
    def test_partitions(self):
        for k in ['trio_loss','brier','second_fifth']:
            for name,row in self.q['am'][k].items():
                self.assertAlmostEqual(row['mean']*299,sum(self.q[j][k][name]['mean']*self.q[j]['n'] for j in ['matched_am','other_am']))
if __name__=='__main__':unittest.main()
