import unittest,sys,json
from pathlib import Path
import pandas as pd
import numpy as np
import em09 as e
import em09_check as check

class HorseRider(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a=json.loads(Path('em09_result.json').read_text())
        cls.b=json.loads(Path('em09_check.json').read_text())
        cls.df=pd.DataFrame(dict(rid=['x']*6,num=np.arange(1,7),dt=pd.to_datetime(['2026-01-01']*6),
            n=[6]*6,horse_score=[6,5,4,3,2,1],j=[6,2,4,5,3,1],experience=[1.]*6,jwin=[.1]*6,
            share=[.40,.2,.15,.11,.09,.05],won=[0,1,0,0,0,0],pos=[2,1,4,3,5,6],odds=[2,4,5,7,9,16]))
    def test_categories(self):
        self.assertEqual(e.classify(self.df).category.tolist(),['both','horse','both','rider','neither','neither'])
    def test_ties(self):
        x=self.df.copy();x.loc[3,'horse_score']=4
        self.assertEqual(e.classify(x).category.iloc[3],'both')
    def test_unknown(self):
        x=self.df.copy();x.loc[0,'experience']=0;x.loc[1,'jwin']=np.nan
        c=e.classify(x)
        self.assertEqual(sum(c.category=='unknown'),2)
        self.assertFalse(c.complete.any())
        self.assertEqual(c.hr.iloc[1],1)
    def test_no_market_in_features(self):
        self.assertFalse(set(e.FEATURES)&set(['odds','pos','won','share','j','jwin','jrides','prevpop','prevfav','twin','truns']))
        a=e.classify(self.df)
        b=e.classify(self.df.assign(share=self.df.share[::-1].to_numpy(),pos=7-self.df.pos,won=[1,0,0,0,0,0],odds=[2]*6))
        self.assertTrue(a.category.equals(b.category))
    def test_population(self):
        for k in ('2025','2026','2025_complete','2026_complete'):
            a=self.a[k]
            self.assertEqual(a['unknown']+sum(x['n'] for x in a['all'].values()),a['starts'])
        self.assertEqual(self.a['2025']['races']+self.a['2026']['races'],6076)
        self.assertEqual(self.a['2026']['starts']-self.a['2026']['unknown'],35439)
    def test_am_overlap(self):
        a=self.a['early']
        for band in ['all','long','popular']:
            for key in e.GROUPS:
                self.assertEqual(a['all_am'][band][key]['n'],sum(a[k][band][key]['n'] for k in ['matched_am','other_am']))
        self.assertEqual(self.b['morning']['n'],161)
    def test_balance(self):
        for yr in ['2025','2026']:
            for k in ['long_primary','popular_primary']:
                a=self.a[yr][k]
                for col in ['win','pod']:
                    self.assertAlmostEqual(a['delta'][col],a['a'][col]-a['b'][col])
                    self.assertEqual(sorted(a['interval'][col]),a['interval'][col])
                self.assertLess(abs(a['delta']['share']),.025)
    def test_crosscheck(self):
        for yr in ['2025','2026']:
            for name in ['long','popular']:
                d=self.b[yr][name]
                self.assertEqual(d['a']['n'],d['b']['n'])
                self.assertLessEqual(d['mean_abs_gap'],.005)
    def test_baseline(self):
        ref=json.loads(Path('em08_result.json').read_text())['final']['means']['base']
        for k in ref:self.assertAlmostEqual(self.a['calibration']['market'][k],ref[k])
    def test_calibration(self):
        x=e.classify(self.df)
        model=e.Model(x)
        self.assertAlmostEqual(sum(model.probs([1,0,0,0,0])),1)
        np.testing.assert_allclose(model.probs([1,0,0,0,0]),model.p)
if __name__=='__main__':unittest.main(argv=[sys.argv[0]])
