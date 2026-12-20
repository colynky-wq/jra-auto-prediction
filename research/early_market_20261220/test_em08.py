import em08 as m
import em08_diagnostics as d
from pathlib import Path
import unittest,json,sys
import pandas as pd
import numpy as np

class TestResearch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.study=json.loads(Path('em08_result.json').read_bytes())
        cls.extra=json.loads(Path('em08_diagnostics.json').read_bytes())
        cls.df=pd.DataFrame(dict(rid=['1']*3+['2']*3,dt=pd.to_datetime(['2025-01-01']*3+['2025-01-02']*3),n=[3]*6,
             num=[1,2,3]*2,share=[.4,.4,.2,.5,.3,.2],won=[0,1,0,0,0,1],j=[1.,0.,0.,1.,1.,0.]))
    def test_normalization(self):
        r=m.Races(self.df)
        np.testing.assert_allclose(r.probs([1]),r.p,atol=1e-12)
        np.testing.assert_allclose(r.total(r.probs([1,-.2])),[1,1])
    def test_tie(self):
        r=m.Races(self.df)
        self.assertEqual(r.top(r.p)[1].tolist(),[True,False])
        self.assertEqual(r.top(r.df.j.to_numpy())[1].tolist(),[False,True])
        self.assertEqual(r.metrics([1])['wins'].tolist(),[.5,0])
    def test_unchanged_by_field_offsets(self):
        r=m.Races(self.df);shifted=m.Races(self.df.assign(j=self.df.j+[3,3,3,-2,-2,-2]))
        np.testing.assert_allclose(shifted.probs([1,-.23]),r.probs([1,-.23]))
    def test_future_is_excluded(self):
        r=m.Races(self.df)
        with self.assertRaises(AssertionError):m.compare(r,r)
        for name in ['final','morning']:
            folds=self.study[name]['folds']
            self.assertTrue(all(row['train_end']<row['start'] for row in folds))
            self.assertEqual(sum(row['n'] for row in folds),self.study[name]['n'])
    def test_incomplete_field(self):
        with self.assertRaises(AssertionError):m.Races(self.df.iloc[:-1])
    def test_outcome_does_not_change_predictions(self):
        r=m.Races(self.df);s=m.Races(self.df.assign(won=[1,0,0,0,1,0]))
        w=self.study['final']['folds'][0]['extra_coef']
        np.testing.assert_array_equal(r.probs(w),s.probs(w))
    def test_counts(self):
        for name,row in self.study['favorite'].items():
            self.assertEqual(row['all'],row['market_ties']+row['jockey_ties_only']+row['highest']['n']+row['other']['n'])
        self.assertEqual(self.study['final']['n'],2905)
        self.assertEqual(self.study['morning']['n'],161)
        self.assertEqual(self.study['favorite']['evening']['all'],79)
    def test_balance(self):
        for yr in ['2025','2026']:
            for col in ['win','gap','roi']:
                self.assertAlmostEqual(self.study['favorite'][yr]['balance'][col],self.extra[yr]['bootstrap'][col]['point'])
            self.assertEqual(self.extra[yr]['fields_missing']+self.extra[yr]['no_missing']['all'],self.extra[yr]['n'])
    def test_repeated_sampling(self):
        days=np.array([1,1,2,3])
        x=m.bootstrap(np.array([1.,-1.,0.,0.]),days)
        self.assertEqual(x['band'],[0.,0.])
    def test_losses(self):
        for group in ['final','morning']:
            row=self.study[group]
            for k in ('loss','brier','wins'):
                self.assertAlmostEqual(row['means']['extra'][k]-row['means']['base'][k],row['change'][k]['mean'])
if __name__=='__main__':unittest.main(argv=[sys.argv[0]])
