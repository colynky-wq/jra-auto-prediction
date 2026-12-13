"""Evaluate pre-outcome value estimates separately from payout and annual volatility."""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import softmax

from research_longshot_second import pairs, sample_ci, END
from research_longshot_rank_changes import build_panel
from research_wide_pair_support import december
from research_wide_two_price import (MAX_AGE, CAPTURE_NAME, read, validate_capture,
                                     prices, frozen_models)
ROOT = Path(__file__).resolve().parents[1]/"research"


def entrants(panel):
    f = pairs(panel)
    ordered = panel[panel.odds.lt(15)].sort_values(["prior","odds","number"],ascending=[False,True,True])
    ordered = ordered[ordered.id.isin(f.index)]
    rank = ordered.groupby("id").cumcount()
    for i,side in enumerate(["first","second"]):
        horse = ordered[rank.eq(i)].set_index("id").loc[f.index]
        if not horse.number.eq(f[side+"Horse"]).all() or not horse.yen.eq(f[side+"Pay"]).all():
            raise ValueError("rank mismatch")
        for col in ["market","prior","odds"]:
            f[side+col] = horse[col]
    return f


def design(f, ai):
    x = []
    for side in ["first","second"]:
        base = f[side+"market"]
        cols = [np.log(base), f.mass, f.sizeBand]
        if ai:
            cols += [np.log(f[side+"prior"]/base), np.full(len(f),float(side=="first")),
                     f.disagree.astype(float), f.disagree.astype(float)*float(side=="first")]
        x.append(np.column_stack(cols))
    return np.stack(x,axis=1)


def market(f):
    m = f[["firstmarket","secondmarket"]].to_numpy()
    result = np.column_stack([m,1-m.sum(axis=1)])
    if not np.all(result>0):
        raise ValueError("invalid market")
    return result


def target(f):
    hits = f[["firstPay","secondPay"]].to_numpy()>0
    if hits.all(axis=1).any():
        raise ValueError("two winners")
    return np.column_stack([hits,~hits.any(axis=1)]).astype(float)


def calibrate(train,test,ai,*,export=None):
    if train.day.max()>=test.day.min():
        raise ValueError("overlap")
    x = design(train,ai)
    mean = x.mean(axis=(0,1))
    sd = np.maximum(x.std(axis=(0,1)),1e-7)
    def transform(features):
        return np.concatenate([np.ones((*features.shape[:2],1)),(features-mean)/sd],axis=2)
    x = transform(x)
    y = target(train)
    def estimate(m,values,w):
        score = np.log(m)
        score[:,:2] += values@w
        return softmax(score,axis=1)
    m = market(train)
    def cost(w):
        p = estimate(m,x,w)
        pen = np.r_[0.,50*w[1:]]
        return -(y*np.log(p)).sum()+.5*pen@w,np.einsum("ij,ijk->k",(p-y)[:,:2],x)+pen
    model = minimize(cost,np.zeros(x.shape[-1]),jac=True,method="L-BFGS-B")
    if not model.success:
        raise ValueError(model.message)
    if export is not None:
        export.update(center=mean.tolist(),scale=sd.tolist(),weight=model.x.tolist())
    return estimate(market(test),transform(design(test,ai)),model.x)


def predict(f):
    pieces = []
    for year in range(2019,2027):
        train = f[f.year.lt(year)]
        test = f[f.year.eq(year)].copy()
        models = dict(raw=market(test),price=calibrate(train,test,False),ai=calibrate(train,test,True))
        for name,p in models.items():
            test[[name+"1",name+"2",name+"Rest"]] = p
            test[name+"Score"] = ((p-target(test))**2).sum(1)
            for units in [5,6]:
                test[name+str(units)] = (units*p[:,0]*test.firstodds+(6-units)*p[:,1]*test.secondodds)/6
        pieces.append(test)
    return pd.concat(pieces).sort_values(["day","id"])


def compare(f,group):
    rows = []
    for name in ["raw","price","ai"]:
        score = f[name+"Score"]
        gap = score-f.priceScore
        lo,hi = sample_ci(f.day,gap.to_numpy()[:,None])
        rows.append(dict(group=group,model=name,n=len(f),score=score.mean(),vsPrice=gap.mean(),
                         lo=lo[0],hi=hi[0],expectedFirst=f[name+"1"].sum(),
                         firstWins=f.firstPay.gt(0).sum(),expectedSecond=f[name+"2"].sum(),
                         secondWins=f.secondPay.gt(0).sum()))
    return rows


def strategy(f,label):
    for units in [5,6]:
        paid = units*f.firstPay+(6-units)*f.secondPay
        for rule,d in [("all",1),("price",1),("ai",1),("ai",.95)]:
            pred = f[("ai" if rule=="all" else rule)+str(units)]
            mask = (pred*d).ge(1) if rule!="all" else pd.Series(True,index=f.index)
            sub = paid[mask]
            lo,hi = sample_ci(f.loc[mask,"day"],(sub/6).to_numpy()[:,None])
            net = int(sub.sum()-600*len(sub))
            yield dict(period=label,firstYen=100*units,rule=rule,shock=d,races=len(f),entered=len(sub),
                       hits=sub.gt(0).sum(),hitPct=100*sub.gt(0).mean(),forecastPct=100*pred[mask].mean()*d,
                       roi=sub.mean()/6,net=net,lo=lo[0],hi=hi[0],deltaNet=net-int((paid-600).sum()))


def annual_analysis(d,dest):
    old = pd.read_csv(ROOT/"longshot_pace_20261212/pace_ledger.csv",dtype={"id":str},
                      index_col="id",parse_dates=["day"])
    if len(old)!=819 or not old.index.is_unique:
        raise ValueError("wrong selections")
    lookup = d.set_index(["id","number"]).yen
    yearly, effects, shuffle = [],[],[]
    for name in ("prior","pace"):
        g = old[["day"]].copy()
        g["year"] = g.day.dt.year
        for i,suffix in [(1,"Band"),(2,"Second")]:
            ix = pd.MultiIndex.from_arrays([old.index,old[name+suffix]])
            g[str(i)] = lookup.loc[ix].to_numpy()
        g["paid"] = 5*g["1"]+g["2"]
        if not old[name+"Two"].eq(g.paid).all():
            raise ValueError("previous payout mismatch")
        rates = {}
        for year,t in g.groupby("year"):
            row = dict(model=name,year=year,n=len(t),hits=t.paid.gt(0).sum(),roi=t.paid.mean()/6,
                       net=int(t.paid.sum()-600*len(t)),omitROI=g[g.year.ne(year)].paid.mean()/6)
            for col,w in [("1",5),("2",1)]:
                hits = t[col].gt(0)
                h = hits.mean()
                odd = t.loc[hits,col].mean()/100
                row.update({"wins"+col:hits.sum(),"odds"+col:odd,"roiPart"+col:t[col].mean()*w/6})
                rates[year,col]=(h,odd)
            yearly.append(row)
        for col,w in [("1",5),("2",1)]:
            a,b = rates[2025,col]
            c,e = rates[2026,col]
            effects.append(dict(model=name,rank=col,frequencyPP=100*w/6*(c-a)*(b+e)/2,
                                oddsPP=100*w/6*(e-b)*(c+a)/2,deltaPP=100*w/6*(c*e-a*b)))
        daily = g.groupby("day").paid.agg(["sum","size"])
        start = np.r_[0,daily.groupby(daily.index.year).size().cumsum()[:-1]]
        def spread(x):
            totals = np.add.reduceat(x,start,axis=0)
            return np.ptp(totals[:,0]/totals[:,1]/6)
        v = daily.to_numpy()
        actual = spread(v)
        rng = np.random.default_rng(20261213)
        sims = np.array([spread(rng.permutation(v,axis=0)) for _ in range(10000)])
        shuffle.append(dict(model=name,days=len(v),spread=actual,median=np.median(sims),
                            low=np.quantile(sims,.025),high=np.quantile(sims,.975),
                            tail=(1+(sims>=actual-1e-10).sum())/10001))
    for key,rows in [("years",yearly),("decomposition",effects),("shuffle",shuffle)]:
        save(rows,dest,key)


def wide_plan(item):
    if item["officialWide"] is None or not 0<=item["quoteAgeSeconds"]<=MAX_AGE.total_seconds():
        raise ValueError("missing fresh Wide quote")
    price = prices(item["officialWide"])
    tickets = item["probabilityCards"]["coherentV2/pairRank"]["tickets"][:3]
    choices = [(t["a"],t["b"]) for t in tickets]
    if len(set(choices))!=3:
        raise ValueError("need three distinct pairs")
    q = np.array([t["probability"] for t in tickets])
    low = np.array([price[p][0] for p in choices])
    if not ((q>0)&(q<1)&(low>=1)&np.isfinite(low)).all():
        raise ValueError("invalid probabilities or quotes")
    return choices,q*low


def quote_ledger(roots, day):
    """Produce research flags from signed input only. No access to payouts."""
    rows,seen = [],set()
    for root in roots:
        path_base = root/"reports"/day.replace("-","")/"jra_wide_pilot"
        for path in sorted(path_base.glob("*/"+CAPTURE_NAME)):
            item = validate_capture(read(path),day)
            rid = item["prediction"]["raceID"]
            if rid!=path.parent.name or rid in seen:
                raise ValueError("duplicate or mismatched race")
            seen.add(rid)
            ok = (item["officialWide"] is not None and
                  0<=item["quoteAgeSeconds"]<=MAX_AGE.total_seconds())
            if not ok:
                rows.append(dict(day=day,id=rid,source=item["fingerprint"],count=0,
                                 usable=False,keep=False,robust=False))
                continue
            pairs_,ev = wide_plan(item)
            for n in [2,3]:
                value = ev[:n].mean()
                rows.append(dict(day=day,id=rid,source=item["fingerprint"],count=n,usable=True,
                                 ageSec=item["quoteAgeSeconds"],forecast=100*value,
                                 keep=value>=1,robust=.95*value>=1,tickets=pairs_[:n]))
    if not seen:
        raise ValueError("no archived inputs")
    return rows


def wide(args):
    plans = quote_ledger(args.pilot,"2026-12-12")
    receipts = read(args.receipts)
    december(args.pilot,receipts,frozen_models()["coherentV2"])
    payments = {x["raceID"]:{(a,b):y for a,b,y in x["pairs"]} for x in receipts}
    if len(plans)!=38 or set(x["id"] for x in plans)!=set(payments):
        raise ValueError("missing ticket or payout")
    for r in plans:
        r["paid"] = sum(payments[r["id"]].get(z,0) for z in r["tickets"])
    f = pd.DataFrame(plans)
    save(f,args.report,"wide_ledger")
    summary = []
    for n,g in f.groupby("count"):
        for key in ("all","keep","robust"):
            t = g if key=="all" else g[g[key]]
            summary.append(dict(count=n,rule=key,n=len(t),hits=t.paid.gt(0).sum(),
                        expected=t.forecast.mean()*(.95 if key=="robust" else 1),roi=t.paid.mean()/n,
                        net=t.paid.sum()-100*n*len(t),gross=t.paid.sum()))
    save(summary,args.report,"wide")


def save(rows,dest,name):
    pd.DataFrame(rows).to_csv(dest/(name+".csv"),index=False,float_format="%.10f")


def audit_groups(f,dest):
    paid = 5*f.firstPay+f.secondPay
    rows = []
    for name,mask in [("below",f.ai5.lt(1)),("border",f.ai5.ge(1)&(.95*f.ai5).lt(1)),
                      ("buffer",(.95*f.ai5).ge(1))]:
        g = f[mask]
        p = paid[mask]
        kept = [p[g.year.ne(y)].mean()/6 for y in range(2019,2027)]
        lo,hi = sample_ci(g.day,(p/6).to_numpy()[:,None])
        rows.append(dict(group=name,n=len(g),expected=100*g.ai5.mean(),hitPct=100*p.gt(0).mean(),
                   win1=g.firstPay.gt(0).sum(),win2=g.secondPay.gt(0).sum(),roi=p.mean()/6,
                   lo=lo[0],hi=hi[0],net=p.sum()-600*len(g),omitMin=min(kept),omitMax=max(kept),
                   omit2025=kept[6],stressRealized95=.95*p.mean()/6))
    save(rows,dest,"diagnostic")
    # Compare the retained races with equally frequent random choices in each year.
    rng = np.random.default_rng(20261213)
    draws = np.zeros((10000,2))
    selected = (.95*f.ai5).ge(1)
    for _,g in f.groupby("year"):
        payout = paid.loc[g.index].to_numpy()
        n = selected.loc[g.index].sum()
        idx = np.argsort(rng.random((len(draws),len(g))),axis=1)[:,:n]
        draws[:,0] += payout[idx].sum(1)
        draws[:,1] += (payout[idx]>0).sum(1)
    draws *= [1/(6*selected.sum()),100/selected.sum()]
    values = [paid[selected].mean()/6,100*paid[selected].gt(0).mean()]
    save([dict(metric=metric,actual=values[j],randomMean=draws[:,j].mean(),
               lo=np.quantile(draws[:,j],.025),hi=np.quantile(draws[:,j],.975),
               tail=(1+(draws[:,j]>=values[j]-1e-10).sum())/10001)
          for j,metric in enumerate(["roi","hitPct"])],dest,"random")


def report(panel,args):
    args.report.mkdir(exist_ok=True,parents=True)
    f = predict(entrants(panel))
    h = f[f.day.le(END)]
    chosen = h[h.disagree]
    live = f[f.day.gt(END)]
    if (len(h),len(chosen),len(live),live.disagree.sum())!=(3107,819,11,1):
        raise ValueError("evaluation set changed")
    scores,plans = [],[]
    for name,g in [("all",h),("selected",chosen),("early",chosen[chosen.year.le(2021)]),
                   ("recent",chosen[chosen.year.ge(2022)]),("saved",live),("savedSelected",live[live.disagree]),
                   *[(str(y),s) for y,s in chosen.groupby("year")]]:
        scores.extend(compare(g,name))
        plans.extend(strategy(g,name))
    save(scores,args.report,"accuracy")
    save(plans,args.report,"returns")
    cols = ["day","firstHorse","secondHorse","firstodds","secondodds","ai1","ai2","ai5","ai6",
            "firstPay","secondPay","disagree"]
    f[f.disagree | f.day.gt(END)][cols].to_csv(args.report/"ledger.csv",float_format="%.8f")
    audit_groups(chosen,args.report)
    annual_analysis(panel,args.report)
    wide(args)


def options():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("book","receipts","output","history","report"):
        parser.add_argument("--"+key,type=Path,required=True)
    parser.add_argument("--pilot",type=Path,nargs="+",required=True)
    return parser.parse_args()


if __name__ == "__main__":
    args=options()
    report(build_panel(args,first_year=2016,band_limit=15),args)
