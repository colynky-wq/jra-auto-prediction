"""EM-09: historical horse/rider split. Use EM-02's pinned checkout as argv[1]."""
import em02 as e
import em08
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from pathlib import Path
import json,sys,hashlib

GROUPS=['both','horse','rider','neither']
FEATURES=e.groups['form']+e.groups['aptitude']+e.groups['entry']

def features():
    d=em08.load_rows()
    a=e.db.sql("select * from hf where ok and dt>=date '2018-01-01' and dt<date '2025-01-01' order by dt,rid,num").df()
    assert a.rid.nunique()==22110 and a.dt.max()<d.dt.min()
    assert not (set(FEATURES)&set(e.groups['jockey']+e.groups['trainer']+e.groups['previous_popularity']))
    x=a[FEATURES].to_numpy(dtype=float,na_value=np.nan)
    m=np.nanmean(x,0);sd=np.nanstd(x,0)
    assert np.all(sd>0)
    def design(q):
        v=q[FEATURES].to_numpy(dtype=float,na_value=np.nan)
        return np.column_stack([np.clip(np.nan_to_num((v-m)/sd),-5,5),np.isnan(v).astype(float)])
    mat=design(a)
    keep=mat.std(0)>1e-9
    w=e.fit(np.ascontiguousarray(mat[:,keep]),e.Fields(a),'win')
    d['horse_score']=design(d)[:,keep]@w
    assert np.isfinite(d.horse_score).all()
    info=dict(columns=FEATURES,mean=m.tolist(),sd=sd.tolist(),active=keep.tolist(),weights=w.tolist())
    return d,info

def classify(frame):
    d=frame.copy()
    for name,x,missing in [('hr',d.horse_score,d.experience<=0),('jr',d.j,d.jwin.isna())]:
        d[name]=x.mask(missing).groupby(d.rid).rank(ascending=False,method='min')
    known=d.hr.notna()&d.jr.notna()
    h=d.hr<=3;j=d.jr<=3
    d['category']=np.select([~known,h&j,h,j],['unknown','both','horse','rider'],default='neither')
    d['complete']=known.groupby(d.rid).transform('all')
    d['rank_market']=d.share.groupby(d.rid).rank(ascending=False,method='min')
    d['pod']=(d.pos<=3).astype(int)
    d['gross']=d.won*np.rint(d.odds*100)
    d['gap']=d.won-d.share
    d['stratum']=np.floor(d.share*40+1e-10).astype(int)*3+np.select([d.n<=12,d.n<=15],[0,1],default=2)
    return d

def stats(g):
    if not len(g):return {'n':0}
    return dict(n=len(g),races=g.rid.nunique(),win=int(g.won.sum()),win_rate=float(g.won.mean()),
                podium=int(g.pod.sum()),pod_rate=float(g.pod.mean()),support=float(g.share.mean()),
                gross=int(g.gross.sum()),roi=float(g.gross.mean()),max_pay=int(g.gross.max()),
                zero_max=float((g.gross.sum()-g.gross.max())/len(g)))

def balanced(g,a,b,boot=False):
    v=g[g.category.isin([a,b])]
    if not len(v):return dict(weight=0)
    days,ix=np.unique(v.dt.to_numpy(),return_inverse=True)
    code=pd.factorize(v.stratum)[0]
    z=(v.category==a).to_numpy(dtype=int)
    raw=np.zeros((len(days),code.max()+1,2,6))
    np.add.at(raw,(ix,code,z),np.column_stack([np.ones(len(v)),v.won,v.pod,v.share,v.gap,v.gross]))
    def estimate(mat):
        n=mat[:,:,:,0]
        w=n.min(axis=2)
        m=mat[:,:,:,1:]/np.maximum(n[:,:,:,None],1)
        return (m*w[:,:,None,None]).sum(axis=1)/np.maximum(1,w.sum(axis=1)[:,None,None])
    t=raw.sum(0)
    w=t[:,:,0].min(1)
    if not w.sum():return dict(weight=0)
    p=estimate(t[None])[0]
    cols=['win','pod','share','gap','roi']
    out=dict(weight=int(w.sum()),strata=int(sum(w>0)),used_a=int(t[w>0,1,0].sum()),used_b=int(t[w>0,0,0].sum()),
             a=dict(zip(cols,p[1].tolist())),b=dict(zip(cols,p[0].tolist())),delta=dict(zip(cols,(p[1]-p[0]).tolist())))
    if boot:
        rng=np.random.default_rng(20261220)
        weights=rng.multinomial(len(days),np.ones(len(days))/len(days),size=10000)
        samples=[]
        for u in np.array_split(weights,50):
            val=(u@raw.reshape(len(days),-1)).reshape(len(u),*raw.shape[1:])
            assert (val[:,:,:,0].min(axis=2).sum(1)>0).all()
            samples.append(estimate(val))
        sims=np.concatenate(samples)
        change=sims[:,1,:]-sims[:,0,:]
        out['days']=len(days)
        out['interval']={k:np.quantile(change[:,i],[.0125,.025,.975,.9875]).tolist() for i,k in enumerate(cols)}
        out['roi_a_band']=np.quantile(sims[:,1,4],[.025,.975]).tolist()
    return out

def blocks(d,boot=False):
    valid=d.category!='unknown'
    out=dict(races=d.rid.nunique(),starts=len(d),unknown=int(sum(~valid)),no_prior=int(d.hr.isna().sum()),
             no_rider=int(d.jr.isna().sum()),complete_races=d[d.complete].rid.nunique())
    for label,mask in [('all',valid),('long',valid&(d.rank_market>=6)),('popular',valid&(d.rank_market<=3))]:
        g=d[mask]
        out[label]={key:stats(g[g.category==key]) for key in GROUPS}
        if label=='long':
            out['long_primary']=balanced(g,'horse','neither',boot)
            out['long_rider_difference']=balanced(g,'horse','both',boot)
        if label=='popular':
            out['popular_primary']=balanced(g,'rider','both',boot)
            out['popular_rider_difference']=balanced(g,'rider','neither',boot)
    return out

class Model(em08.Races):
    def __init__(self,d):
        super().__init__(d)
        c=self.df.category
        self.x=np.column_stack([np.log(self.p),c=='unknown',c.isin(['both','horse']),c.isin(['both','rider']),c=='both'])
    def report(self,w):
        p=self.probs(w)
        s=self.metrics(w)
        for k in [3,5]:
            rank=pd.Series(p).groupby(self.df.rid)
            lo=rank.rank(ascending=False,method='min').values-1
            hi=rank.rank(ascending=False,method='max').values
            s['top'+str(k)]=self.total(self.y*np.clip((k-lo)/(hi-lo),0,1))
        return s

def calibrate(d):
    a=Model(d[d.dt.dt.year==2025]);b=Model(d[d.dt.dt.year==2026])
    assert max(a.date)<min(b.date)
    out={};data={}
    for name,k in [('market',1),('availability',2),('horse',3),('four',5)]:
        w=a.fit(k);data[name]=b.report(w)
        out[name]=dict(weights=w.tolist(),**{c:float(v.mean()) for c,v in data[name].items()})
    for x,y in [('horse','market'),('four','market'),('four','horse'),('horse','availability')]:
        out[x+'_minus_'+y]={c:em08.bootstrap(v-data[y][c],b.date) for c,v in data[x].items()}
    return out

def run():
    raw,meta=features()
    early=em08.early_frames(raw)
    d=classify(raw)
    result=dict(horse_model=meta,calibration=calibrate(d))
    for yr in [2025,2026]:
        subset=d[d.dt.dt.year==yr]
        result[str(yr)]=blocks(subset,True)
        result[str(yr)+'_complete']=blocks(subset[subset.complete])
    result['early']={}
    early['all_am']=pd.concat([early['matched_am'],early['other_am']],ignore_index=True)
    assert not early['all_am'].duplicated(['rid','num']).any()
    original=d.set_index(['rid','num']).category
    for label,x in early.items():
        y=classify(x);categories=y.set_index(['rid','num']).category
        assert original.loc[categories.index].equals(categories)
        result['early'][label]=blocks(y)
    return result
if __name__=='__main__':
    print(json.dumps(run(),indent=2,allow_nan=False))
