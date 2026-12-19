"""Run from the study dir: python test_em02.py <input root>."""
import unittest,sys
import numpy as np,pandas as pd
import em02 as e
import em03 as z
class Test(unittest.TestCase):
 def test_fractional(self):
  p=np.array([.3,.3,.2,.2])
  np.testing.assert_allclose(z.weights(p,1),[.5,.5,0,0])
  np.testing.assert_allclose(z.weights(p,3),[1,1,.5,.5])
 def test_probability(self):
  f=e.Fields(pd.DataFrame(dict(rid=['a']*4+['b']*5,n=[4]*4+[5]*5,won=[1,0,0,0,0,0,1,0,0],dt=[1]*4+[2]*5,odds=[3.]*9)))
  np.testing.assert_allclose(f.total(f.prob(np.arange(9.))),[1.,1.])
  np.testing.assert_allclose(f.scores(f.market)['cover3'],[.75,.6])
  np.testing.assert_allclose(f.scores(f.market)['brier'],[.1875,.16])
 def test_sales(self):
  self.assertEqual(z.classify("20261212",z.stamp("2026-12-11T13:18:00+09:00")),"presale")
  self.assertEqual(z.classify("20261123",z.stamp("2026-11-22T23:50:00+09:00")),"prior")
 def test_temporal_cutoff(self):
  # Perturb labels, odds, time, pace and body weight on the preceding day and target day.
  # Check all features on both days in a small copy of the historical data.
  e.db.execute("""create temp table source_copy as select * from hist where 日付 between '2026-10-01' and '2026-11-22'""")
  e.db.execute("create or replace temp view hist as select * from source_copy")
  a=e.features()
  e.db.execute("drop table hf;drop table f")
  e.db.execute("""update source_copy set 単勝オッズ=単勝オッズ*1.5,人気=頭数-人気+1,着順=r.rotated,タイム秒=タイム秒*1.1,上がり3F=上がり3F+馬番,馬体重=馬体重+50,初角=0 from (select レースID rid,馬番 num,first_value(着順) over(partition by レースID order by 馬番) firstpos,lead(着順,1,first_value_pos) over(partition by レースID order by 馬番) rotated from (select *,first_value(着順) over(partition by レースID order by 馬番) first_value_pos from source_copy)) r where レースID=r.rid and 馬番=r.num and 日付>='2026-11-21'""")
  b=e.features()
  cols=sum(e.groups.values(),[])
  assert len(a[a.dt>='2026-11-21'])>300 and not a.odds.equals(b.odds) and not a.won.equals(b.won)
  pd.testing.assert_frame_equal(a[cols],b[cols],check_exact=False,atol=1e-9)
if __name__=='__main__':unittest.main(argv=sys.argv[:1])
