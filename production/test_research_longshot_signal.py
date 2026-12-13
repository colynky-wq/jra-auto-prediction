import unittest
from research_longshot_forward import check_record,digest,read,stamp
import ast
import numpy as np
import pandas as pd
from research_longshot_signal import OUT,prior_day_rate,earlier_bias,soft,binary
from record_longshot_joint import agreed,comparison_spec


class TestSignal(unittest.TestCase):
    def test_no_same_day_outcome(self):
        group=['A','A','A','B']
        a=prior_day_rate([1,1,2,2],group,[1.,0.,1.,1.],2)
        np.testing.assert_allclose(a,[0,0,.25,0])

    def test_bias_earlier_numbers_only(self):
        d=pd.DataFrame(dict(id=['202606050402','202606050401','202607040403','202606050404'],
            front=[1.,1.,1.,1.],win=[0.,1.,1.,1.],market=[.5]*4,day=[1]*4,surface=['芝','芝','芝','ダ']))
        np.testing.assert_allclose(earlier_bias(d),[.125,0,0,0])
        d.loc[0,'win']=1
        np.testing.assert_allclose(earlier_bias(d),[.125,0,0,0])

    def test_stable_softmax_and_loss(self):
        p=soft(np.array([1000.,-900.,1000.]),np.array([0,1,0]))
        np.testing.assert_allclose(p,[.5,1,.5])
        with self.assertRaises(ValueError):
            binary(np.array([0]),np.array([1.]))

    def test_joint_and_simple(self):
        self.assertNotIn('simple',comparison_spec(False))
        self.assertIn('simple',comparison_spec(True))
        base=dict(rule='quoted',numbers=[4],yen=[600],eligible=True)
        self.assertEqual(agreed(base,dict(eligible=True,numbers=[5]))['numbers'],[4])
        self.assertFalse(agreed(base,dict(eligible=False))['eligible'])
        self.assertEqual(base['numbers'],[4])

    def test_frozen_archive(self):
        d=pd.read_csv(OUT/'dec13.csv')
        self.assertEqual(len(d),d.id.nunique())
        self.assertEqual((len(d),int(d.wideEnter.sum())),(26,7))
        self.assertEqual(sum(bool(ast.literal_eval(x)) for x in d.combined),3)
        t=pd.read_csv(OUT/'settled.csv')
        self.assertTrue(t.paid.isna().eq(~t.settled).all())
        self.assertEqual(t[t['mode']=='wide'].paid.sum(),2880)
        self.assertTrue(t[t['mode']=='wide'].settled.all())

    def test_prospective_pilot(self):
        raw=read(OUT/'pilot/202607040410.json')
        check_record(raw)
        self.assertEqual(raw['model'],digest(comparison_spec(True)))
        self.assertLess(stamp(raw['created']),stamp(raw['deadline']))
        self.assertEqual(raw['version'],'signal-pilot-1')
        self.assertFalse(raw['decisions']['both']['selected'])
        self.assertEqual(raw['decisions']['both']['selected'],
                         raw['decisions']['quoted']['selected'] and raw['decisions']['simple']['selected'])
        with self.assertRaises(ValueError):
            check_record(dict(raw,source='changed'))

    def test_shared(self):
        f=pd.read_csv(OUT/'shared.csv')
        self.assertEqual((f.id.nunique(),len(f)),(582,582))
        self.assertTrue(f.combined[f.same].eq(f.simple[f.same]).all())
        self.assertEqual(int(f.combined.sum()-600*len(f)),165210)


if __name__=='__main__':
    unittest.main()
