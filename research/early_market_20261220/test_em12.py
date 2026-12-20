"""Run as python test_em12.py from the research directory."""
import em12 as r,em12_agreement as ag,em12_payout as p,em11 as e
import numpy as np,json,unittest
from pathlib import Path
from itertools import combinations
def read(s):return json.loads(Path(s+'.json').read_text())
class Checks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.x=r.load();cls.m=read('em12_result');cls.t=read('em12_payout')
    def test_baseline(self):
        old=read('em11_supplement')['move']['scores']
        for k,l in [('prior','evening'),('matched','morning')]:
            a=self.m['fixed'][k]['base']
            self.assertEqual(a['hits'],old[l]['hits'])
            self.assertAlmostEqual(a['loss'],old[l]['loss'])
            self.assertAlmostEqual(a['brier'],old[l]['brier'])
    def test_inputs(self):
        for (_,rid),g in self.x.groupby(['slot','rid']):
            z=r.design(g[['share','horse_score']])
            np.testing.assert_allclose(np.exp(z).sum(axis=0),1.)
            q=g.share.to_numpy()**.8*np.exp(g.horse_score.to_numpy()*.2)
            np.testing.assert_allclose(r.softmax(z@[.8,.2]),q/q.sum())
    def test_dates(self):
        t=self.x[self.x.slot=='am']
        for day,w in self.m['weights'].items():
            cutoff=(r.date.fromisoformat(day)-r.timedelta(days=2)).isoformat()
            train=t[t.dt<=cutoff]
            self.assertEqual(train.rid.nunique(),w['n'])
            self.assertEqual(w['last'],train.dt.max())
            self.assertGreaterEqual(train.dt.nunique(),2)
            self.assertTrue(not set(train.rid)&set(t.rid[t.dt==day]))
    def test_changes(self):
        for s in ('fixed','rolling'):
            for g in self.m[s].values():
                for b,a,d in zip(g['base']['hits'],g['adjusted']['hits'],g['change']):
                    self.assertEqual(a-b,d['gain']-d['lost'])
                self.assertEqual(g['n'],sum(i[0] for i in g['daily'].values()))
    def test_matches(self):
        y=ag.favorites(self.x[self.x.slot=='prior'])
        u,v=ag.pairs(y[y.agree==1],y[y.agree==0])
        y[['won','pod']]=0
        u2,v2=ag.pairs(y[y.agree==1],y[y.agree==0])
        self.assertEqual((list(u.rid),list(v.rid)),(list(u2.rid),list(v2.rid)))
        self.assertEqual(len(u),25)
    def test_cost(self):
        for k in range(3,8):
            a=list(range(7,0,-1))
            d=p.ticket(a,k)
            self.assertEqual(len(set(d['wide4'][0])),4)
            self.assertEqual(set(d['wide4'][0])-set(d['wide'][0]),{(4,7) if k==3 else (5,7)})
            self.assertEqual([e.settle(d[n],({},{}))[0] for n in ['wide','trio','mix','wide4']],[300,100,400,400])
    def test_returns(self):
        old=read('em11_supplement')['check']
        for slot,y in self.t.items():
            if slot in ['am','prior','20night','20morning']:
                j=old[slot] if not slot.startswith('20') else old[slot[2:]]['comparison']
                for k in ['n','net','black','hit','trigami','drawdown']:
                    self.assertEqual(y['mix'][k],j['adaptive'][k])
            for mode,add in [('wide4','extra_wide'),('mix','trio')]:
                self.assertEqual(y[mode]['net'],y['wide']['net']+y[add]['net'])
                self.assertEqual(y[mode]['hit'],y[mode]['black']+y[mode]['trigami']+y[mode]['even'])
            self.assertEqual(y['mix']['hit'],y['wide']['hit'])
    def test_dec19(self):
        x,pay,ex=p.december(19,'night')
        self.assertEqual((len(pay),len(ex)),(33,2))
        docs=read('em12_public')
        gross=np.zeros(4,dtype=int)
        for rid,g in x.groupby('rid'):
            ranks=e.order(g);k=int(g.size_adapt.iloc[0])
            chosen={ranks[0],ranks[1],ranks[k-1]}
            remaining=next(n for n in ranks if n not in chosen)
            paid=docs[rid]['money']
            def lookup(key):return paid.get('-'.join(map(str,sorted(key))),0)
            wide=sum(lookup(pair) for pair in combinations(chosen,2))
            trio=lookup(chosen)
            gross+=[wide,trio,wide+trio,wide+lookup([ranks[0],remaining])]
        self.assertEqual(gross.tolist(),[self.t['19night'][k]['gross'] for k in ['wide','trio','mix','wide4']])
if __name__=='__main__':unittest.main()
