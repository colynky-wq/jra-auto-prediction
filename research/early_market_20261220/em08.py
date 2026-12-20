"""EM-08. Read-only calibration replay on previously studied data."""
import em02 as original
import em04_freeze
import em06_depth, em05
from pathlib import Path
from scipy.optimize import minimize
import numpy as np
import pandas as pd
import json, sys, contextlib

def bootstrap(delta,days):
    ix=np.unique(days,return_inverse=True)[1].ravel()
    counts=np.bincount(ix); sums=np.bincount(ix,weights=delta)
    take=np.random.default_rng(20261220).integers(0,len(counts),(10000,len(counts)))
    dist=sums[take].sum(1)/counts[take].sum(1)
    return dict(days=len(counts),mean=float(np.mean(delta)),band=np.quantile(dist,[.025,.975]).tolist(),
                days_improved=int(sum(sums<0)),loo_range=[float(func((sums.sum()-sums)/(counts.sum()-counts))) for func in (min,max)])

def load_rows():
    with contextlib.redirect_stdout(sys.stderr):raw=original.features()
    df=raw.loc[raw.dt.dt.year>=2025].reset_index(drop=True)
    pos=original.db.sql("select rid,num,coalesce(pos,99) as pos from f where ok and dt>=date '2025-01-01' order by dt,rid,num").df()
    assert (pos.rid==df.rid).all() and (pos.num==df.num).all() and ((pos.pos==1)==df.won).all()
    df['pos']=pos.pos
    prev=json.loads(Path('em02_result.json').read_text())
    model=dict(json.loads(Path('em04_frozen.json').read_text())['horse_model'],coefficients=prev['coefficients']['pop'])
    terms=original.groups['jockey']; coef=model['coefficients']
    j=np.zeros(len(df))
    for name in terms:
        i=model['columns'].index(name)
        x=df[name].to_numpy(dtype=float,na_value=np.nan)
        j+=np.clip(np.nan_to_num((x-model['mean'][i])/model['sd'][i]),-5,5)*coef[name]+np.isnan(x)*coef.get(name+'_NA',0)
    df['j']=j
    df['pop_full']=em04_freeze.score(df,model)
    model0=dict(model,coefficients={k:v for k,v in coef.items() if k.removesuffix('_NA') not in terms})
    df['pop_zero']=em04_freeze.score(df,model0)
    for year,g in df.groupby(df.dt.dt.year):
        f=original.Fields(g.reset_index(drop=True))
        assert np.max(abs(f.prob(np.log(g.pop_zero.values)+g.j.values)-g.pop_full.values))<1e-10
        assert abs(f.scores(g.pop_full.values)['marketCE'].mean()-prev['scores'][str(year)]['pop_none']['marketCE'])<1e-9
    df['share']=df.odds.rdiv(1.0)
    df['share']/=df.groupby('rid').share.transform('sum')
    return df

class Races:
    def __init__(self,df):
        self.df=df.sort_values(['dt','rid','num']).reset_index(drop=True)
        self.start=np.flatnonzero(~self.df.rid.duplicated().values)
        self.n=np.diff(np.r_[self.start,len(df)])
        self.ix=np.repeat(np.arange(len(self.n)),self.n)
        assert np.array_equal(self.n,self.df.n.values[self.start])
        self.y=self.df.won.values.astype(float)
        self.p=self.df.share.values
        assert np.all(self.total(self.y)==1) and min(self.p)>0 and np.max(abs(self.total(self.p)-1))<1e-9
        self.x=np.column_stack((np.log(self.p),self.df.j.to_numpy()))
        self.date=self.df.dt.to_numpy()[self.start]
    def total(self,x):return np.add.reduceat(x,self.start)
    def probs(self,w):
        z=self.x[:,:len(w)]@w
        v=np.exp(z-np.maximum.reduceat(z,self.start)[self.ix])
        return v/self.total(v)[self.ix]
    def fit(self,k):
        def obj(w):
            p=self.probs(w)
            return -self.y@np.log(p)+.5*(w@w), self.x[:,:k].T@(p-self.y)+w
        est=minimize(obj,np.r_[1.,np.zeros(k-1)],jac=True,method='BFGS',options={'gtol':1e-5})
        assert np.max(abs(est.jac))<1e-4,est.message
        return est.x
    def top(self,x):
        at=x==np.maximum.reduceat(x,self.start)[self.ix]
        return at,self.total(at)>1
    def metrics(self,w):
        p=self.probs(w);top,_=self.top(p)
        return dict(loss=-np.log(self.total(self.y*p)),brier=self.total((self.y-p)**2)/self.n,
                    wins=self.total(self.y*top)/self.total(top))

def compare(train,test):
    assert train.date.max()<test.date.min()
    assert not set(train.df.rid)&set(test.df.rid)
    base=train.fit(1);extra=train.fit(2)
    scores=[test.metrics(w) for w in [np.array([1.]),base,extra]]
    report=dict(n=len(test.start),train=len(train.start),train_end=str(train.date.max())[:10],
        start=str(test.date.min())[:10],end=str(test.date.max())[:10],base_coef=base.tolist(),extra_coef=extra.tolist())
    for name,g in zip(['raw','base','extra'],scores):report[name]={k:float(v.mean()) for k,v in g.items()}
    return report,scores

def pooled(checks):
    metrics={};deltas={}
    days=np.concatenate([dates for dates,_,_ in checks])
    for idx,key in enumerate(['raw','base','extra']):
        metrics[key]={k:np.concatenate([s[idx][k] for _,_,s in checks]) for k in checks[0][2][0]}
    for name in metrics['base']:
        deltas[name]=bootstrap(metrics['extra'][name]-metrics['base'][name],days)
    return dict(n=len(days),folds=[row for _,row,_ in checks],change=deltas,
                means={k:{c:float(v.mean()) for c,v in values.items()} for k,values in metrics.items()})

def favorites(r):
    df=r.df
    market,mtie=r.top(r.p);high,jtie=r.top(df.j.values)
    keep=market&~(mtie|jtie)[r.ix]
    chosen=df.loc[keep].copy()
    chosen['high']=high[keep]
    chosen['error']=chosen.won-chosen.share
    chosen['third']=chosen.pos<=3
    chosen['gross']=chosen.won*np.rint(chosen.odds*100)
    chosen['bucket']=np.floor(chosen.share*20+1e-10).astype(int)
    chosen['size']=np.select([chosen.n<=12,chosen.n<=15],[0,1],default=2)
    def summarize(g):
        return dict(n=len(g),wins=int(g.won.sum()),win=float(g.won.mean()),podium=float(g.third.mean()),
                    expected=float(g.share.mean()),gap=float(g.error.mean()),roi=float(g.gross.mean()))
    res=dict(all=len(r.n),market_ties=int(mtie.sum()),jockey_ties_only=int((jtie&~mtie).sum()))
    for flag,g in chosen.groupby('high'):
        res['highest' if flag else 'other']=summarize(g)
    strata=[]
    for _,g in chosen.groupby(['bucket','size']):
        a=g[g.high];b=g[~g.high]
        if len(a)*len(b)>0:
            strata.append([min(len(a),len(b)),len(g),*[a[t].mean()-b[t].mean() for t in ['won','share','error','third','gross']]])
    if strata:
        v=np.array(strata)
        res['balance']=dict(weight=int(v[:,0].sum()),races=int(v[:,1].sum()),strata=len(v),
            **dict(zip(['win','expected','gap','podium','roi'],np.average(v[:,2:],axis=0,weights=v[:,0]).tolist())))
    return res

def switches(r):
    a,ta=r.top(r.df.pop_full.values);b,tb=r.top(r.df.pop_zero.values)
    market,_=r.top(r.p)
    use=~(ta|tb)&(r.total(a&b)==0)
    res={'n':len(r.n),'both_unique':int((~(ta|tb)).sum()),'changed':int(use.sum())}
    for name,preferred in [('full',a),('zero',b)]:
        share=r.total(r.p*preferred)[use]
        wins=r.total(r.y*preferred)[use]
        res[name]=dict(wins=int(wins.sum()),expected=float(share.sum()),
            favorites=float((r.total(preferred&market)/r.total(market))[use].sum()))
    return res

def early_frames(df):
    raw={}
    prior,am=em06_depth.history(raw)
    by={k:v for k,v in df.groupby('rid') if k in raw}
    def subset(keys,when):
        pieces=[]
        for rid in sorted(keys):
            early,result=raw[rid][when];odds=em05.odds(early)
            g=by[rid].sort_values('num').copy()
            assert g.num.tolist()==sorted(odds)
            assert em05.roster(early)==list(zip(g.num,g.nm))
            actual={h['number']:h for h in result['horses']}
            assert set(g.dt.dt.strftime('%Y-%m-%d'))=={early['raceDate']}
            assert np.array_equal(g.odds,[actual[n]['finalOdds'] for n in g.num])
            assert np.array_equal(g.won,[actual[n]['finishPosition']==1 for n in g.num])
            p=1/g.num.map(odds).to_numpy(dtype=float)
            g['share']=p/p.sum()
            pieces.append(g)
        return pd.concat(pieces,ignore_index=True)
    return {'evening':subset(prior,'prior'),'matched_am':subset(prior,'am'),'other_am':subset(set(am)-set(prior),'am')}

def run():
    df=load_rows()
    f25,f26=[Races(df[df.dt.dt.year==y]) for y in [2025,2026]]
    report,scores=compare(f25,f26)
    out=dict(final=pooled([(f26.date,report,scores)]))
    groups={'2025':f25,'2026':f26}
    frames=early_frames(df)
    groups.update({k:Races(v) for k,v in frames.items()})
    out['favorite']={k:favorites(r) for k,r in groups.items()}
    out['change_of_leader']={k:switches(r) for k,r in groups.items()}
    am=pd.concat([frames['matched_am'],frames['other_am']],ignore_index=True)
    assert am.rid.nunique()==299 and not am.duplicated(['rid','num']).any()
    days=sorted(am.dt.unique());checks=[]
    assert len(days)==11
    for day in days[5:]:
        train=Races(am[am.dt<day]);test=Races(am[am.dt==day])
        row,s=compare(train,test)
        checks.append((test.date,row,s))
    out['morning']=pooled(checks)
    return out
if __name__=='__main__':print(json.dumps(run(),indent=2,allow_nan=False))
