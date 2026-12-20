"""Fixed and rolling horse-strength adjustment. Run after em11_frames and em12_features."""
import em11 as e
import pandas as pd,numpy as np,json
from scipy.optimize import minimize
from scipy.special import softmax,log_softmax
from scipy.stats import binomtest
from datetime import date,timedelta

def load():
    x=e.load()
    y=pd.read_csv('em12_local.csv',dtype={'rid':str},float_precision='round_trip')
    z=x.merge(y,on=['rid','num','slot'],validate='one_to_one')
    assert len(z)==len(x) and np.isfinite(z.horse_score).all()
    assert z.groupby(['rid','num']).horse_score.nunique().max()==1
    return z

def band(stats):
    daily=np.array(list(stats.values()),float)
    ix=np.random.default_rng(20261220).integers(len(daily),size=(10000,len(daily)))
    z=daily[ix].sum(1)
    return np.quantile(z[:,1]/z[:,0],[.025,.975]).tolist()

def design(g):
    assert min(g.share)>0 and np.isclose(g.share.sum(),1)
    return np.column_stack([np.log(g.share),log_softmax(g.horse_score.to_numpy())])
def fit(t,k):
    t=t.sort_values(['rid','num'])
    assert (t.groupby('rid').won.sum()==1).all()
    inputs=np.vstack([design(g) for _,g in t.groupby('rid')])[:,:k]
    start=np.flatnonzero(~t.rid.duplicated())
    ix=np.repeat(np.arange(len(start)),np.diff(np.r_[start,len(t)]))
    y=t.won.to_numpy()
    initial=np.array([1.,0.])[:k]
    def f(b):
        z=inputs@b
        v=z-np.maximum.reduceat(z,start)[ix]
        lp=v-np.log(np.add.reduceat(np.exp(v),start))[ix]
        d=b-initial
        return -y@lp+.5*d@d,inputs.T@(np.exp(lp)-y)+d
    r=minimize(f,initial,jac=True,method='L-BFGS-B',options={'gtol':1e-8,'ftol':1e-14})
    assert r.success and abs(r.jac).max()<1e-4
    return np.pad(r.x,(0,2-k)).tolist()

def rolling(x):
    m=x[x.slot=='am'];out={}
    for d in sorted(m.dt.unique()):
        cutoff=(date.fromisoformat(d)-timedelta(days=2)).isoformat()
        t=m[m.dt<=cutoff]
        if t.dt.nunique()<2:continue
        assert not set(t.rid)&set(x.rid[x.dt==d])
        out[d]=dict(last=t.dt.max(),n=t.rid.nunique(),base=fit(t,1),adjusted=fit(t,2))
    return out

def run_group(x,models=None):
    rows=[]
    for rid,g in x.groupby('rid',sort=False):
        day=g.dt.iloc[0]
        if models is not None and day not in models:continue
        weights=models[day] if models is not None else dict(base=[1,0],adjusted=[.8,.2])
        z=design(g)
        y=g.won.to_numpy();num=g.num.to_numpy();pod=g.pod.to_numpy()
        row=dict(day=day)
        for key in ['base','adjusted']:
            s=z@weights[key];idx=np.lexsort((num,-s))
            p=softmax(s)
            assert np.isclose(sum(p),1) and y.sum()==1
            row[key]=[float(-y@log_softmax(s)),float(np.mean((p-y)**2)),*[int(y[idx[:k]].sum()) for k in (1,3,5)],int(pod[idx[0]]),int(num[idx[0]])]
        row['agree']=num[np.lexsort((num,-z[:,1]))[0]]==row['base'][-1]
        row['support']=float(g.share.max())
        row['known']=bool(g.hr.notna().all())
        rows.append(row)
    a,b=[np.array([r[k] for r in rows]) for k in ['base','adjusted']]
    daily={}
    for d in sorted({r['day'] for r in rows}):
        w=np.array([r['day']==d for r in rows])
        daily[d]=[int(w.sum()),float(sum((b-a)[w,0])),*map(int,(b-a)[w,2:5].sum(0))]
    def summary(q):
        return dict(loss=float(q[:,0].mean()),brier=float(q[:,1].mean()),hits=q[:,2:5].sum(0).astype(int).tolist(),pod=int(q[:,5].sum()))
    def diff(k):
        gain=int(sum(b[:,k]>a[:,k]));loss=int(sum(b[:,k]<a[:,k]))
        return dict(gain=gain,lost=loss,p=binomtest(gain,gain+loss).pvalue if gain+loss else 1.)
    out=dict(n=len(rows),base=summary(a),adjusted=summary(b),switch=int(sum(a[:,6]!=b[:,6])),
             change=[diff(k) for k in (2,3,4)],daily=daily,loss_delta=float(np.mean(b[:,0]-a[:,0])),band=band(daily))
    for label,agree in [('agree',True),('disagree',False)]:
        w=np.array([r['agree']==agree for r in rows])
        out[label]=dict(n=int(w.sum()),wins=int(a[w,2].sum()),pod=int(a[w,5].sum()),expected=float(sum(r['support'] for r in rows if r['agree']==agree)))
    known=np.array([r['known'] for r in rows])
    if known.any():out['all_have_history']=dict(n=int(sum(known)),base=summary(a[known]),adjusted=summary(b[known]))
    return out
def run():
    x=load();m=rolling(x);p=x[x.slot=='prior'];am=x[x.slot=='am'];live=am.rid.isin(p.rid)
    return dict(weights=m,fixed={k:run_group(g) for k,g in [('prior',p),('matched',am[live]),('other',am[~live])]},
                rolling={k:run_group(g,m) for k,g in [('prior',p),('matched',am[live]),('all_am',am)]})
if __name__=='__main__':print(json.dumps(run(),indent=2,allow_nan=False))
