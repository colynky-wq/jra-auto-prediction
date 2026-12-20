import json,unittest
from pathlib import Path
import numpy as np
import em07 as e
class Study(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models=json.loads(Path('em07_models.json').read_text())
        cls.signals=json.loads(Path('em07_signals.json').read_text())
        cls.ref=json.loads(Path('em07_result.json').read_text())
        cls.r=e.study()
        cls.u=e.settle()
    def test_same_input(self):
        self.assertEqual(self.ref['comparison'],self.r)
        self.assertEqual(self.ref['update'],self.u)
    def test_fixed_weight(self):
        v=e.forecasts([2,2],np.array([.3,.7]))
        np.testing.assert_allclose(v['mixed'],[.4,.6])
    def test_ties(self):
        np.testing.assert_allclose(e.ranking(np.array([1.,.5,.5,.5]),3),[1,2/3,2/3,2/3])
        self.assertAlmostEqual(sum(e.ranking(np.ones(4),5)),4)
    def test_market_counts(self):
        self.assertEqual([self.r[k]['n'] for k in ['evening','matched_am','other_am']],[79,79,220])
        self.assertEqual(self.r['evening']['market']['sum']['top3'],50)
        self.assertEqual(self.r['matched_am']['market']['sum']['top3'],50.5)
    def test_reconciliation(self):
        for g in self.r.values():
            for t in ['top3','top5']:
                x=g['changes_'+t]
                self.assertAlmostEqual(x['gain']-x['lost'],g['mixed']['sum'][t]-g['market']['sum'][t])
                self.assertAlmostEqual(g['delta_'+t]['delta'],(x['gain']-x['lost'])/g['n'])
    def test_model_frozen(self):
        self.assertEqual(self.r['evening']['ai'],self.r['matched_am']['ai'])
        self.assertEqual(self.models['all']['n'],6076)
        for k in ['2025','2026','all']:
            v=self.models[k]
            self.assertEqual(v['tie']+v['same']['n']+v['different']['n'],v['n'])
            self.assertEqual(v['same']['pop'],v['same']['win'])
    def test_refits(self):
        for k,g in self.signals.items():
            self.assertEqual(g['n'],self.r[k]['n'])
            scores=g['scores_ce_top1_top3']
            self.assertEqual(len(scores),8)
            for key,v in g['removed_minus_full_ce'].items():
                self.assertAlmostEqual(v['delta'],scores[key][0]-scores['none'][0])
    def test_update(self):
        self.assertEqual([self.u[k] for k in ['shared','new_result']],[35,36])
        self.assertEqual(self.u['pooled']['n'],66)
        self.assertEqual(self.u['depth']['n'],34)
        self.assertEqual(self.u['last']['night_rank'],12)
        self.assertEqual(self.u['payments']['n'],32)
        self.assertEqual(len(set(z['n'] for z in self.u['payments']['common'].values())),1)
if __name__=='__main__':unittest.main()
