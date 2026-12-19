import em04 as e
import numpy as np, unittest,sys
class Check(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.df,cls.ex=e.make_rows()
 def test_replay(self):
  x=e.split(self.df)
  self.assertEqual([x[g][k] for g in ('1','0') for k in ['n','win','pod']],[141,60,110,151,42,81])
  self.assertAlmostEqual(e.adjusted(self.df,'pod'),.14673984811863788,places=10)
 def test_future(self):
  a=self.df.copy();r=e.rolling(a,'pod')
  a.loc[a.day==a.day.max(),'pod']=1-a.loc[a.day==a.day.max(),'pod']
  self.assertEqual(r['daily'][:-1],e.rolling(a,'pod')['daily'][:-1])
  self.assertEqual(r['n'],158)
 def test_export(self):
  spec=e.read('em04_frozen.json')['morning_podium']
  for m,coef in spec.items():
   cols=coef['columns']; X=self.df[cols].values
   p=1/(1+np.exp(-(((X-coef['mean'])/coef['sd'])@coef['coef']+coef['intercept'])))
   np.testing.assert_allclose(p,e.fit(self.df,'pod',cols).predict_proba(self.df[cols])[:,1],atol=1e-10)
 def test_match(self):
  x=e.match(self.df)
  self.assertEqual(x['agree']['n'],x['differ']['n'])
  self.assertTrue((x['mean_abs_differences']<=[.02,.02,2]).all())
 def test_payout(self):
  x=e.payout(self.df)
  self.assertEqual(x['overall']['n']+sum(x['excluded'].values()),len(self.df))
  self.assertEqual(x['overall']['gross'],sum(v['gross'] for v in x['by_group'].values()))
if __name__=='__main__':unittest.main(argv=sys.argv[:1])
