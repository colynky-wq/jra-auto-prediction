"""Research-only paired emulation. Run with python em02.py <input root>."""
import os
for k in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS'): os.environ[k]='1'
import duckdb, numpy as np, pandas as pd, json,sys,hashlib
from pathlib import Path
from scipy.optimize import minimize
from datetime import datetime, timedelta
from collections import Counter
from scipy.stats import binomtest
ROOT=Path(sys.argv[1] if len(sys.argv)>1 else '.')
def blob(f):
 b=f.read_bytes()
 return hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()
H=ROOT/'production/production_history.parquet'
assert blob(H)=='fdc707d711066ac26b3fd61ee77ccb8ff436c13b'
db=duckdb.connect()
db.execute("set threads=3; set memory_limit='3GB';")
db.read_parquet(str(H)).create_view('hist')
def features():
 # Current odds only define analysis eligibility and outcomes. No same-day inputs to history statistics.
 db.execute("""create temp table f as select cast(レースID as varchar) rid,cast(日付 as date) dt,
   馬キー hk, 馬名 nm, 馬番 num,騎手 jk,調教師 tr,年齢 age,斤量 kg, 頭数 n,
   芝ダ surf, 距離 dist,クラス cl, substr(cast(レースID as varchar),5,2) venue,
   case クラス when '新馬' then 0 when '未勝利' then 1 when '1勝' then 2 when '2勝' then 3 when '3勝' then 4 else 5 end grade,
   着順 pos, 単勝オッズ odds, cast(着順=1 as int) won,
   (頭数-着順)/greatest(頭数-1,1) performance, (頭数-人気)/greatest(頭数-1,1) supp,
   least(8,タイム秒-min(タイム秒) over(partition by レースID)) gap,
   上がり3F-avg(上がり3F) over(partition by レースID) closing,
   初角/greatest(頭数,1) pace,
   (count(*) over r=頭数 and count(distinct 馬キー) over r=頭数 and count(distinct 馬番) over r=頭数
   and countif(着順=1) over r=1 and countif(単勝オッズ>=1 and isfinite(単勝オッズ)) over r=頭数 and 頭数>=4) ok
   from hist where not 障害 and 芝ダ in ('芝','ダ') window r as (partition by レースID)""")
 print('audit',db.sql("select year(dt),count(distinct rid),count(distinct rid) filter(ok) from f group by 1 order by 1").fetchall(),flush=True)
 db.execute("""create temp table hf as select rid,dt,num,hk,nm,odds,coalesce(won,0) won,age,kg,n,cl,ok,
  num/n draw, age*age age2, grade-last_value(grade) over h grade_delta,
  ln(1+date_diff('day',max(dt) over h,dt)) rest,
  last_value(supp) over h prevpop, cast((last_value(supp) over h)=1 as int) prevfav,
  last_value(performance) over h lastfin, last_value(gap) over h lastgap, last_value(closing) over h lastclose,
  last_value(pace) over h lastpace, ln(1+count(*) over h) experience,
  avg(performance) over yr meanfin, avg(won) over yr winrate,
  avg(performance) over sd ontype, ln(1+count(*) over sd) ntype,
  avg(performance) over dv ondist, ln(1+count(*) over dv) ndist,
  avg(performance) over vc oncourse, abs(dist-last_value(dist) over h) distancechange,
  (sum(coalesce(won,0)) over j+4)/(count(*) over j+50) jwin, ln(1+count(*) over j) jrides,
  (sum(coalesce(won,0)) over t+4)/(count(*) over t+50) twin, ln(1+count(*) over t) truns
  from f where odds>=1
  window h as (partition by hk order by dt range between unbounded preceding and interval 2 day preceding),
  yr as (partition by hk order by dt range between interval 365 day preceding and interval 2 day preceding),
  sd as (partition by hk,surf order by dt range between unbounded preceding and interval 2 day preceding),
  dv as (partition by hk,surf,round(dist/400) order by dt range between unbounded preceding and interval 2 day preceding),
  vc as (partition by hk,surf,venue order by dt range between unbounded preceding and interval 2 day preceding),
  j as (partition by jk order by dt range between interval 365 day preceding and interval 2 day preceding),
  t as (partition by tr order by dt range between interval 365 day preceding and interval 2 day preceding)""")
 return db.sql("select * from hf where ok and dt>=date '2018-01-01' order by dt,rid,num").df()
class Fields:
 def __init__(self,df):
  self.df=df
  self.starts=np.flatnonzero(~df.rid.duplicated().values)
  self.n=np.diff(np.r_[self.starts,len(df)])
  self.idx=np.repeat(np.arange(len(self.n)),self.n)
  assert (self.n==df.n.values[self.starts]).all() and len(self.starts)==df.rid.nunique()
  self.win=df.won.values.astype(float)
  self.market=self.normalize(1/df.odds.values)
  self.days=df.dt.values[self.starts]
  assert (self.total(self.win)==1).all()
 def total(self,v):return np.add.reduceat(v,self.starts)
 def normalize(self,v):return v/self.total(v)[self.idx]
 def prob(self,z):return self.normalize(np.exp(z-np.maximum.reduceat(z,self.starts)[self.idx]))
 def top(self,p,k):
  # Fractional membership at a tied boundary.
  a=np.full((len(self.n),self.n.max()),-np.inf)
  a[self.idx,np.arange(len(self.idx))-self.starts[self.idx]]=p
  cut=np.partition(a,-k,axis=1)[:,-k][self.idx]
  return (p>cut).astype(float)+(p==cut)*(k-self.total((p>cut).astype(int))[self.idx])/self.total((p==cut).astype(int))[self.idx]
 def scores(self,p):
  t=self.top(p,1)
  return dict(favorite=self.total(t*self.top(self.market,1)),win=self.total(t*self.win),
    cover3=self.total(self.top(p,3)*self.win),loss=-self.total(self.win*np.log(np.maximum(p,1e-300))),
    brier=self.total((self.win-p)**2)/self.n,marketCE=-self.total(self.market*np.log(np.maximum(p,1e-300))))
def fit(x,fields,target):
 y=fields.market if target=='pop' else fields.win
 def obj(w):
  z=x@w;p=fields.prob(z)
  return (-y@np.log(np.maximum(p,1e-300))+0.5*(w@w),x.T@(p-y)+w)
 r=minimize(obj,np.zeros(x.shape[1]),method='BFGS',jac=True,options={'maxiter':1000,'gtol':0.0005})
 assert r.success,r.message
 return r.x
def means(scores):
 return {k:float(np.mean(v)) for k,v in scores.items()}
def interval(v,days):
 ix=np.unique(days,return_inverse=True)[1].ravel()
 sums=np.bincount(ix,weights=v); n=np.bincount(ix)
 rng=np.random.default_rng(20261220)
 take=rng.integers(len(n),size=(3000,len(n)))
 return [float(np.mean(v)),*np.quantile(sums[take].sum(1)/n[take].sum(1),[.025,.975]).tolist()]
groups={'previous_popularity':['prevpop','prevfav'],'form':['lastfin','lastgap','lastclose','lastpace','experience','meanfin','winrate'],
 'aptitude':['ontype','ntype','ondist','ndist','oncourse','distancechange'],'jockey':['jwin','jrides'],'trainer':['twin','truns'],
 'entry':['age','age2','kg','draw','grade_delta','rest']}
def run():
 d=features()
 train=d.dt.dt.year<=2024
 fields={key:Fields(d.loc[mask].reset_index(drop=True)) for key,mask in [('train',train),('2025',d.dt.dt.year==2025),('2026',d.dt.dt.year==2026)]}
 cols=sum(groups.values(),[])
 mat=d[cols].to_numpy(dtype=float,na_value=np.nan)
 mu=np.nanmean(mat[train],axis=0);sd=np.nanstd(mat[train],axis=0)
 x=np.column_stack([np.clip(np.nan_to_num((mat-mu)/sd),-5,5),np.isnan(mat).astype(float)])
 names=cols+[c+'_NA' for c in cols]
 active=x[train].std(0)>1e-9; x=x[:,active]; names=np.array(names)[active]
 assert np.isfinite(x).all()
 out={'input':blob(H),'features':groups,'sample':{},'scores':{},'delta_removed_minus_full':{},'coefficients':{}}
 for k,f in fields.items():
  out['sample'][k]=[len(f.n),len(f.df),len(np.unique(f.days)),str(f.df.dt.min().date()),str(f.df.dt.max().date())]
 print(out['sample'],flush=True)
 for k in ('2025','2026'):
  f=fields[k];out['scores'][k]={};out['delta_removed_minus_full'][k]={}
  for label,p in [('uniform',1/f.n[f.idx]),('final',f.market)]:
   out['scores'][k][label]=means(f.scores(p))
  f.pred={}
 for target in ['pop','win']:
  for omit in ['none',*groups]:
   keep=np.array([n.removesuffix('_NA') not in groups.get(omit,[]) for n in names])
   w=fit(np.ascontiguousarray(x[train][:,keep]),fields['train'],target)
   label=target+'_'+omit
   if omit=='none':out['coefficients'][target]=dict(zip(names[keep],w.tolist()))
   for k in ('2025','2026'):
    f=fields[k];p=f.prob(x[d.dt.dt.year==int(k)][:,keep]@w);s=f.scores(p)
    out['scores'][k][label]=means(s)
    if omit=='none':
     f.pred[target]=p; f.base=s
    else:
     out['delta_removed_minus_full'][k][label]={metric:interval(s[metric]-f.base[metric],f.days) for metric in (['favorite','marketCE'] if target=='pop' else ['cover3','win','loss','brier'])}
   print(label,flush=True)
 for k in ('2025','2026'):
  f=fields[k]
  for c in ['新馬','未勝利','1勝','2勝','3勝','OP']:
   mask=f.df.cl.values[f.starts]==c
   out.setdefault('by_class',{}).setdefault(k,{})[c]=dict(n=int(mask.sum()),**{j:{metric:float(v[mask].mean()) for metric,v in f.scores(p).items()} for j,p in {**f.pred,'final':f.market}.items()})
 json.dump(out,open('em02_result.json','w'),indent=2,ensure_ascii=False,allow_nan=False)
 f=fields['2026']
 pd.DataFrame(dict(rid=f.df.rid,dt=f.df.dt,num=f.df.num,nm=f.df.nm,pos1=f.win,odds=f.df.odds,pop=f.pred['pop'],win=f.pred['win'])).to_csv('em02_link.csv',index=False)
if __name__=='__main__':run()
