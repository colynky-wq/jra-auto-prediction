"""Standalone trio and marginal podium tests. No post-race payouts enter prediction."""
import em12,em11 as e,em11_public as extra,em12_payout as paid,em06_depth as hist,em06 as m
import em13_rank
import numpy as np,pandas as pd,json
from scipy.special import softmax
from itertools import combinations,permutations
from functools import lru_cache
from collections import defaultdict

@lru_cache(None)
def indices(n):
    c=np.array(list(combinations(range(n),3)),int)
    return c,np.stack([c[:,j] for j in permutations(range(3))])
def distribution(p):
    assert min(p)>0 and abs(p.sum()-1)<1e-9
    c,seq=indices(len(p))
    i,j,k=seq.transpose(2,0,1)
    mass=(p[i]*p[j]/(1-p[i])*p[k]/(1-p[i]-p[j])).sum(0)
    pod=np.bincount(c.ravel(),weights=mass.repeat(3),minlength=len(p))
    assert abs(mass.sum()-1)<1e-9 and min(mass)>0
    assert abs(sum(pod)-3)<1e-9 and min(pod)>=0 and max(pod)<=1+1e-10
    return mass,pod

def predict(g,r):
    horses={h['number']:h for h in r['horses']}
    assert len(horses)==len(r['horses'])==len(g)
    assert g.num.is_monotonic_increasing and r['raceID']==g.rid.iloc[0] and r['raceDate']==g.dt.iloc[0]
    assert dict(zip(g.num,g.nm))=={n:h['name'] for n,h in horses.items()}
    def vector(k):return np.array([horses[n][k] for n in g.num],float)
    p=1/vector('odds');p/=p.sum()
    np.testing.assert_allclose(p,g.share,rtol=0,atol=1e-10)
    ai=vector('aiProbability')/100
    marginal=vector('aiTop3Probability')/100
    assert abs(sum(ai)-1)<1e-4 and abs(sum(marginal)-3)<1e-4 and min(marginal)>=0 and max(marginal)<=1
    methods={'market':p,'saved_win':ai/ai.sum()}
    if 'horse_score' in g:methods['blend']=softmax(.8*np.log(p)+.2*g.horse_score.to_numpy())
    a=np.lexsort((g.num.to_numpy(),-p))
    k=int(g.size_adapt.iloc[0])
    assert 3<=k<=min(7,len(a))
    adaptive=tuple(sorted(a[[0,1,k-1]]))
    comb,_=indices(len(g))
    pred={};margs={'saved_top3':marginal}
    for name,v in methods.items():
        mass,pod=distribution(v)
        pick=tuple(sorted(np.lexsort((g.num.to_numpy(),-v))[:3]))
        assert np.isclose(mass.max(),mass[(comb==pick).all(1)][0],atol=1e-13,rtol=1e-11)
        pred[name]=(mass,pick)
        margs[name]=pod
    return pred,margs,adaptive,a

def stats(rows):
    d=pd.DataFrame(rows)
    out={}
    for k in d.columns:
        if k=='day':continue
        t=dict(mean=float(d[k].mean()))
        if 'market' in d and k!='market':
            delta=d[k]-d.market
            daily={date:[len(g),float(g.sum())] for date,g in delta.groupby(d.day)}
            t['delta']=float(delta.mean())
            t['improved_days']=int(sum(q[1]<0 for q in daily.values()))
            t['days']=len(daily)
            if len(daily)>1:t['band']=em12.band(daily)
        out[k]=t
    return out

def evaluate(x,raw,pay):
    logs=defaultdict(list);loss=[];brier=[];fav=[];second=[];omitted=[]
    switches=defaultdict(int);expected=defaultdict(float)
    for rid,g in x.groupby('rid',sort=False):
        g=g.sort_values('num')
        if g.pod.sum()!=3:
            assert g.pod.sum()==4 and len(pay[rid][1])==2
            omitted.append(rid);continue
        cols=['nm','num','rid','dt','share','size_adapt']+(['horse_score'] if 'horse_score' in g else [])
        preds,marg,adaptive,a=predict(g[cols],raw[rid])
        rows=g.pod.to_numpy()
        ids=g.num.to_numpy();true=tuple(np.flatnonzero(rows));c,_=indices(len(g))
        assert set(pay[rid][1])=={tuple(ids[list(true)])}
        date=g.dt.iloc[0]
        loss.append(dict(day=date,**{k:float(-np.log(v[(c==true).all(1)][0])) for k,(v,_) in preds.items()}))
        for data,ranks in [(brier,a),(fav,a[:1]),(second,a[1:5])]:
            data.append(dict(day=date,**{k:float(np.mean((v[ranks]-rows[ranks])**2)) for k,v in marg.items()}))
        picks={k:seq for k,(_,seq) in preds.items()};picks['adaptive']=adaptive
        for name,seq in picks.items():
            switches[name]+=int(picks['market']!=seq)
            q=preds[name if name!='adaptive' else 'market'][0]
            expected[name]+=float(q[(c==seq).all(1)][0])
            gross=pay[rid][1].get(tuple(ids[list(seq)]),0)
            assert (gross>0)==(seq==true)
            logs[name].append((date,rid,100,gross))
    tickets={}
    for key,rows in logs.items():
        t=paid.describe(rows)
        t.update(switch=switches[key],expected=expected[key],gained=sum(y[3]>0 and u[3]==0 for u,y in zip(logs['market'],rows)),
                 lost=sum(y[3]==0 and u[3]>0 for u,y in zip(logs['market'],rows)))
        tickets[key]=t
    return dict(n=len(loss),excluded=omitted,trio_loss=stats(loss),brier=stats(brier),favorite=stats(fav),second_fifth=stats(second),ticket=tickets)
def run():
    x=em12.load();pool={};hist.history(pool)
    pay,ex=e.payouts(x)
    extra.supplement(x[x.slot=='am'],pay,ex,'em11')
    sets=em13_rank.samples(x)
    out={}
    for name,g in dict(**sets,am=x[x.slot=='am']).items():
        raw={rid:pool[rid][g.slot.iloc[0]][0] for rid in g.rid.unique()}
        out[name]=evaluate(g,raw,pay)
    z=m.batches()
    for d,s,ids in [(19,'night',[17243378802,17244968418,17245589077]),(20,'night',[17316179131,17316924852,17317074517]),(20,'morning',[17336428662,17337139686])]:
        g,p,excluded=paid.december(d,s)
        raw={rid:r[3] for rid,r in m.merge([z[k] for k in ids]).items()}
        out[str(d)+s]=dict(evaluate(g,raw,p),roster_exclusions=excluded)
    return out
if __name__=='__main__':print(json.dumps(run(),indent=1,allow_nan=False))
