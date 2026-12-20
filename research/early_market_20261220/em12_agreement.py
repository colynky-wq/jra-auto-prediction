"""Exploratory analysis after observing the difference in podium frequencies."""
import em12
import pandas as pd,numpy as np,json
from scipy.optimize import linear_sum_assignment
from scipy.stats import binomtest
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

def favorites(x):
    rows=[]
    for rid,g in x.groupby('rid'):
        g=g.sort_values(['share','num'],ascending=[False,True])
        top=g.iloc[0]
        idx=g.sort_values(['horse_score','num'],ascending=[False,True]).iloc[0]
        rows.append(dict(rid=rid,day=top['dt'],n=len(g),share=top.share,gap=top.share-g.iloc[1].share,
            agree=int(top.num==idx.num),won=int(top.won),pod=int(top.pod),unique=top.share>g.iloc[1].share,
            known=bool(g.hr.notna().all())))
    return pd.DataFrame(rows)
def pairs(a,b):
    p=np.abs(np.subtract.outer(a.share.to_numpy(),b.share.to_numpy()))
    n=np.abs(np.subtract.outer(a.n.to_numpy(),b.n.to_numpy()))
    cost=np.where((p<=.03)&(n<=3),p/.03+n/3,1.e6)
    u,v=linear_sum_assignment(cost)
    ok=cost[u,v]<1.e6
    return a.iloc[u[ok]].reset_index(drop=True),b.iloc[v[ok]].reset_index(drop=True)
def summary(g):
    return dict(n=len(g),wins=int(g.won.sum()),pod=int(g.pod.sum()),mean_share=float(g.share.mean()),mean_n=float(g.n.mean()))
def compare(t):
    a=t[t.agree==1];b=t[t.agree==0]
    r=dict(agree=summary(a),disagree=summary(b))
    u,v=pairs(a,b)
    assert (abs(u.share-v.share)<=.03).all() and (abs(u.n-v.n)<=3).all()
    assert u.rid.is_unique and v.rid.is_unique and not set(u.rid)&set(v.rid)
    r.update(matched_yes=summary(u),matched_no=summary(v))
    for k in ['pod','won']:
        gain=int(sum(u[k]>v[k]));lost=int(sum(u[k]<v[k]))
        r[k]=dict(gain=gain,lost=lost,paired_p=binomtest(gain,gain+lost).pvalue if gain+lost else 1.)
    return r
def forward(t):
    rows=[]
    for day in sorted(t.day.unique()):
        train=t[t.day<=str(em12.date.fromisoformat(day)-em12.timedelta(days=2))]
        if train.day.nunique()<2:continue
        test=t[t.day==day].copy()
        assert train.day.max()<day and not set(train.rid)&set(test.rid)
        for k,cols in [('base',['share','gap','n']),('plus',['share','gap','n','agree'])]:
            model=make_pipeline(StandardScaler(),LogisticRegression(C=1,tol=1e-10))
            model.fit(train[cols],train.pod)
            p=model.predict_proba(test[cols])[:,1]
            test[k]=(test.pod-p)**2
        rows.append(test)
    q=pd.concat(rows)
    daily={d:[len(g),float((g.plus-g.base).sum())] for d,g in q.groupby('day')}
    return dict(n=len(q),base=float(q.base.mean()),plus=float(q.plus.mean()),band=em12.band(daily),daily=daily)
def run():
    x=em12.load();p=favorites(x[x.slot=='prior']);a=favorites(x[x.slot=='am'])
    return dict(prior=compare(p),matched_am=compare(a[a.rid.isin(p.rid)]),
        other=compare(a[~a.rid.isin(p.rid)]),prior_known_unique=compare(p[p.known&p.unique]),
        other_known_unique=compare(a[~a.rid.isin(p.rid)&a.known&a.unique]),rolling_am=forward(a))
if __name__=='__main__':print(json.dumps(run(),indent=2,allow_nan=False))
