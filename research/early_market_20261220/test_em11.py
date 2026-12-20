"""Run directly without CLI args, after rebuilding the local frame."""
import unittest,json,math
from pathlib import Path
from itertools import combinations
import em11 as e
import em11_public as p
import em11_check as ck
import pandas as pd

def read(s):return json.loads(Path(s+'.json').read_text())

class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.x=e.load()
        cls.a=cls.x[cls.x.slot=='am']
        cls.pay,cls.ex=e.payouts(cls.x)
        cls.original=set(cls.pay)
        cls.res=read('em11_supplement')
        p.supplement(cls.a,cls.pay,cls.ex,'em11')
    def test_identity(self):
        self.assertEqual((len(self.original),len(self.pay)),(242,299))
        self.assertEqual(set(self.pay)-self.original,set(read('em11_public'))-{'202609050601','202606050607'})
        self.assertTrue(set(self.x[self.x.slot=='prior'].rid)<=set(self.pay))
        self.assertEqual(len(self.a.dt.unique()),11)
    def test_costs(self):
        for k in range(3,8):
            ids=list(range(k,0,-1))
            self.assertEqual([len(u) for u in e.tickets(ids,'mix')],[math.comb(k,2),math.comb(k,3)])
            self.assertEqual(e.tickets(ids,'budget400')[1],[(1,k-1,k)])
        with self.assertRaises(AssertionError):e.tickets([1,1,2],'mix')
    def test_decision_blind(self):
        for _,g in self.a.groupby('rid'):
            self.assertEqual(e.choices(g),e.choices(g[['num','hr','share','rank_market','category','size_adapt']].iloc[::-1]))
        other=self.x.copy()
        other['odds']=1
        self.assertEqual(e.forecast(other)['candidate']['plus'],e.forecast(self.x)['candidate']['plus'])
    def test_allocations(self):
        for slot in ['prior','am']:
            old=read('em10_allocation')[slot]['full']['totals']
            base=self.res[slot]
            self.assertEqual(old['actual_slots'],int(self.x[self.x.slot==slot].groupby('rid').size_adapt.first().sum()))
            for prev,current in [('before','base'),('after','adaptive')]:
                self.assertEqual(old[prev],base['high'][current]+base['low'][current])
    def test_money(self):
        for slot in ['am','prior','move']:
            t=self.res[slot]
            for strategy in set(t['mix'])-{'vs_ref'}:
                for field in ['stake','gross','net']:
                    self.assertEqual(t['mix'][strategy][field],sum(t[m][strategy][field] for m in ['wide','trio']))
                self.assertEqual(t['budget400'][strategy]['stake'],400*t['verified'])
                for key in ['wide','trio','mix','budget400']:
                    a=t[key][strategy]
                    self.assertEqual(a['black']+a['even']+a['trigami'],a['hit'])
                    self.assertEqual(sum(b-a for a,b in a['daily'].values()),a['net'])
    def test_independent_settlement(self):
        for label in ['fixed5','adaptive']:
            old=read('em11_check')['primary'][label]
            more=self.res['check']['added'][label]
            total=self.res['am']['budget400'][label]
            for f in ['n','stake','gross','net','hit','black','trigami']:
                self.assertEqual(total[f],old[f]+more[f])
                self.assertEqual(total[f],self.res['check']['am'][label][f])
    def test_tie(self):
        rid='202606050607'
        doc=read('em11_public')[rid]
        g=pd.DataFrame([dict(num=n,nm=nm,pos=o,pod=1,rid=rid) for o,n,nm in doc['ranks']])
        pay=p.verify(rid,g,doc,{})
        self.assertEqual(e.settle(e.tickets([14,5,4],'budget400'),pay),(400,0))
        self.assertEqual(e.settle(e.tickets([10,11,5],'budget400'),pay),(400,1630))
        doc['money']['4-5']=300
        with self.assertRaises(AssertionError):p.verify(rid,g,doc,{})
    def test_december(self):
        actual=ck.december(p.supplement)
        for slot,n in [('morning',33),('night',34)]:
            self.assertEqual(actual[slot],self.res['check'][slot])
            self.assertEqual(actual[slot]['comparison']['adaptive']['n'],n)
    def test_paired(self):
        t=self.res['paired']
        self.assertEqual(t['stable']['n']+t['switched']['n'],79)
        for i,k in enumerate(['1','3','5']):
            for s,f in [('morning','gain'),('evening','loss')]:
                self.assertEqual(t[k]['both']+t[k][f],self.res['move']['scores'][s]['hits'][i])
if __name__=='__main__':unittest.main()
