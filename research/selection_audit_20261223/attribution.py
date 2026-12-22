"""Horse-level diagnostics and coherent marginal-only challenger."""
from collections import defaultdict
import numpy as np


def roles(r,i):
    t=r.keys[i]
    return sorted((int(t[:2]),int(t[2:])),key=lambda n:(r.odds[n],n))


def horse_probability(r,pairs):
    # Every top-3 horse appears in two winning pairs.
    out=defaultdict(float)
    for i,p in enumerate(pairs):
        for n in roles(r,i):
            out[n]+=p/2
    return out


def profile(rows):
    buckets=defaultdict(list)
    for r in rows:
        market=horse_probability(r,r.market)
        proxy=horse_probability(r,r.proxy)
        tilted=horse_probability(r,r.marginals(r.mass(r.b)))
        chosen={n for i in r.picks for n in roles(r,i)}
        groups={"all":set(r.odds),"chosen":chosen,"other":set(r.odds)-chosen,
                "short":{roles(r,i)[0] for i in r.picks},
                "long":{roles(r,i)[1] for i in r.picks}}
        for name,subset in groups.items():
            for n in sorted(subset):
                buckets[name].append((r.day,r.rid,n,r.base_top[n],market[n],proxy[n],tilted[n],int(n in r.top)))
    out=[]
    for role,values in buckets.items():
        data=np.array([v[3:] for v in values])
        out.append(dict(role=role,unique=len(values),ai=data[:,0].sum(),market=data[:,1].sum(),
                        wideSignal=data[:,2].sum(),joint=data[:,3].sum(),actual=int(data[:,4].sum())))
    return out


def comparison(rows,match):
    per_day=defaultdict(lambda:np.zeros(7))
    matched_races=0
    for r in rows:
        a,c=match(r)
        if not a:
            continue
        matched_races+=1
        per_day[r.day]+=[len(a),sum(r.y[a]),sum(r.y[c]),sum(r.ai[a]),sum(r.ai[c]),
                         sum(r.proxy[a]),sum(r.proxy[c])]
    d=np.array(list(per_day.values()))
    n,ya,yc,pa,pc,ma,mc=d.sum(axis=0)
    # Resample days as a unit. Only descriptive with a few dates.
    draws=np.random.default_rng(1223).integers(0,len(d),(10000,len(d)))
    resampled=d[draws].sum(axis=1)
    gap=(resampled[:,1]-resampled[:,2])/resampled[:,0]
    return dict(races=matched_races,days=len(d),pairs=int(n),aiSelected=pa,aiControl=pc,
                marketSelected=ma,marketControl=mc,actualSelected=int(ya),actualControl=int(yc),
                hitRateDiff=(ya-yc)/n,low=np.quantile(gap,.025),high=np.quantile(gap,.975))


def same_budget(rows):
    # On AI-entry races only, keep count, stake and candidate floor fixed.
    by_method = defaultdict(list)
    for r in rows:
        if not r.picks:
            continue
        pool = np.flatnonzero(r.ai >= .05)
        joint = r.marginals(r.mass(r.b))
        # Only the original AI rule determines participation. Rerank without an EV cutoff.
        scores = {"AI_EV":r.ai*r.low, "half_EV":(r.ai+r.proxy)*.5*r.low,
                  "joint_EV":joint*r.low, "AI_prob":r.ai, "joint_prob":joint}
        for name,score in scores.items():
            picks = sorted(pool,key=lambda i:(-score[i],i))[:len(r.picks)]
            assert len(picks)==len(r.picks)
            if name=="AI_EV":
                assert picks==r.picks
            cost=100*len(picks)
            by_method[name].append((r.day,cost,int(r.pay[picks].sum()),len(set(picks)&set(r.picks))))
    for name,data in by_method.items():
        paid = sum(p for _,_,p,_ in data)
        cost = sum(c for _,c,_,_ in data)
        _,c0,p0,_ = max(data,key=lambda x:x[2])
        yield dict(method=name,races=len(data),cost=cost,paid=paid,roi=paid/cost,
                   hitR=sum(p>0 for _,_,p,_ in data),torigami=sum(0<p<c for _,c,p,_ in data),
                   profitR=sum(p>c for _,c,p,_ in data),kept=sum(i for *_,i in data),
                   exMax=(paid-p0)/(cost-c0) if cost>c0 else None)


def selection_bridge(rows):
    lines=[]
    for r in rows:
        base=r.picks
        half=(r.ai+r.proxy)/2
        revised=r.choose(half)
        for i in sorted(set(base)|set(revised)):
            lines.append(dict(day=r.day,raceID=r.rid,ticket=r.keys[i],
                original=int(i in base),keptRace=int(i in base and bool(revised)),
                equalCount=int(i in base[:len(revised)]),half=int(i in revised),
                originalCount=len(base),halfCount=len(revised),aiP=r.ai[i],
                proxyP=r.proxy[i],halfP=half[i],low=r.low[i],aiEV=r.ai[i]*r.low[i],
                halfEV=half[i]*r.low[i],paid=r.pay[i]))
    return lines


def gate_ablation(rows):
    """Change one of probability floor, EV threshold, or ranking, then all."""
    groups=defaultdict(list)
    for r in rows:
        half=(r.ai+r.proxy)/2
        for name,floor,threshold,order in [
                ("original",r.ai,r.ai,r.ai), ("floor",half,r.ai,r.ai),
                ("threshold",r.ai,half,r.ai), ("ranking",r.ai,r.ai,half),
                ("half",half,half,half)]:
            eligible=np.flatnonzero((floor>=.05)&(threshold*r.low>=1.10))
            selected=sorted(eligible,key=lambda i:(-order[i]*r.low[i],i))[:3]
            added=set(selected)-set(r.picks)
            if name=="half":
                assert selected==r.choose(half)
            groups[name].append((len(selected),sum(r.pay[selected]),len(added),sum(r.pay[i] for i in added)))
    for name,values in groups.items():
        qty,paid,added,added_paid=np.array(values).sum(axis=0)
        yield dict(policy=name,races=sum(t[0]>0 for t in values),points=qty,pay=paid,added=added,
                    addedPaid=added_paid,roi=paid/(100*qty) if qty else None)
