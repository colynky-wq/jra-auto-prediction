"""Offline stability audit for an apparent inversion of expected win returns."""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd

from research_longshot_value import (ROOT, END, predict, entrants, calibrate, target,
                                     save, sample_ci, build_panel)
from research_longshot_win_portfolio import prior_features, race_features, rank_dogs
from review_longshot_win_portfolio import capture, read, verified_fresh_win_odds

P = ["ai1","ai2","aiRest"]


def classify(x):
    return np.where(x<1,"below",np.where(x*.95<1,"border","buffer"))


def summarize(group,period,category):
    g = group
    a,b = g.firstPay,g.secondPay
    payout = 5*a+b
    daily = payout.groupby(g.day).sum()
    keep = payout[g.day.ne(daily.idxmax())]
    return dict(period=period,category=category,n=len(g),days=len(daily),
                wins1=int(a.gt(0).sum()),wins2=int(b.gt(0).sum()),
                expected1=g.ai1.sum(),expected2=g.ai2.sum(),hitPct=payout.gt(0).mean()*100,
                minForecast=g.ai5.min()*100,maxForecast=g.ai5.max()*100,
                roi600=a.mean(),roi500=payout.mean()/6,roi300=(a+b).mean()/2,roiSecond=b.mean(),
                net=int(payout.sum()-600*len(g)),bestDay=str(daily.idxmax().date()),
                omitBestDay=keep.mean()/6 if len(keep) else None)


def matched(g):
    gen = np.random.default_rng(20261213)
    draws = np.zeros((10000,3))
    for _,part in g.groupby("year"):
        n = part.category.eq("below").sum()
        sample = gen.random((len(draws),len(part))).argsort(axis=1)[:,:n]
        x = part[["firstPay","secondPay"]].to_numpy()[sample]
        draws[:,:2] += (x>0).sum(1)
        draws[:,2] += (x@np.array([5,1])).sum(1)
    low = g[g.category=="below"]
    ref = [low.firstPay.gt(0).sum(),low.secondPay.gt(0).sum(),(5*low.firstPay+low.secondPay).mean()/6]
    draws[:,2] /= 6*len(low)
    rows = []
    for i,metric in enumerate(["wins1","wins2","roi500","hits"]):
        vals = draws[:,i] if i<3 else draws[:,0]+draws[:,1]
        obs = ref[i] if i<3 else sum(ref[:2])
        rows.append(dict(metric=metric,actual=obs,randomMean=vals.mean(),lo=np.quantile(vals,.025),
                         hi=np.quantile(vals,.975),tail=(1+np.sum(vals>=obs-1e-10))/10001))
    return rows


def corrected(train,test):
    if train.empty or train.day.max()>=test.day.min():
        raise ValueError("training must end before evaluation")
    out = test[P].to_numpy(copy=True)
    for c in ["below","border","buffer"]:
        past = train[train.category.eq(c)]
        ratio = (target(past).sum(0)[:2]+10)/(past[P[:2]].sum().to_numpy()+10)
        out[test.category.eq(c).to_numpy(),:2] *= ratio
    return out/out.sum(1,keepdims=True)


def assess(g,period):
    baseline = g[P].to_numpy()
    y = target(g)
    payout = 5*g.firstPay+g.secondPay
    score = lambda p: ((p-y)**2).sum(1)
    rows = []
    for label,cols in [("annual",P),("fixed",["fixed1","fixed2","fixedRest"]),
                       ("corrected",["new1","new2","newRest"])]:
        p = g[cols].to_numpy()
        delta = score(p)-score(baseline)
        lo,hi = sample_ci(g.day,delta[:,None])
        expected = (5*p[:,0]*g.firstodds+p[:,1]*g.secondodds)/6
        for policy,mask in [("all",expected.ge(0)),("enter",expected.ge(1)),("below",expected.lt(1))]:
            pay = payout[mask]
            rows.append(dict(period=period,model=label,policy=policy,n=len(g),score=score(p).mean(),
                             delta=delta.mean(),lo=lo[0],hi=hi[0],entered=len(pay),
                             overlapBelow=int((mask & g.ai5.lt(1)).sum()),
                             hits=int(pay.gt(0).sum()),hitPct=100*pay.gt(0).mean(),
                             roi=pay.mean()/6,net=int(pay.sum()-600*len(pay))))
    return rows


def analyze(panel,folder):
    full = entrants(panel)
    f = predict(full)
    f = f[f.disagree].copy()
    f["category"] = classify(f.ai5)
    h = f[f.day.le(END)]
    if len(h)!=819 or h.category.eq("below").sum()!=147:
        raise ValueError("reference cohort changed")
    ref = pd.read_csv(ROOT/"longshot_value_20261213"/"ledger.csv",dtype={"id":str},index_col="id")
    if not np.allclose(ref.loc[h.index,"ai5"],h.ai5,atol=1e-8,rtol=0):
        raise ValueError("previous decisions changed")
    rows = []
    for period,group in [("all",h),("early",h[h.year.le(2021)]),("recent",h[h.year.ge(2022)]),
                         *[(str(y),p) for y,p in h.groupby("year")]]:
        for c,part in group.groupby("category"):
            rows.append(summarize(part,period,c))
    save(rows,folder,"groups")
    save(matched(h),folder,"matched")
    later = f[f.year.ge(2022)].copy()
    later[["fixed1","fixed2","fixedRest"]] = calibrate(full[full.year.le(2021)],later,True)
    batches = []
    for y,part in later.groupby("year"):
        part = part.copy()
        part[["new1","new2","newRest"]] = corrected(h[h.year.lt(y)],part)
        batches.append(part)
    g = pd.concat(batches)
    g["fixedEV"] = (5*g.fixed1*g.firstodds+g.fixed2*g.secondodds)/6
    g["newEV"] = (5*g.new1*g.firstodds+g.new2*g.secondodds)/6
    g[["day","category","ai5","fixedEV","newEV","firstPay","secondPay"]].to_csv(
        folder/"decisions.csv",float_format="%.10f")
    history = g[g.day.le(END)]
    rows = []
    for period,part in [("recent",history),("saved",g[g.day.gt(END)]),
                        *[(str(y),p) for y,p in history.groupby("year")]]:
        rows.extend(assess(part,period))
    save(rows,folder,"adjustment")
    # Post-analysis diagnostics; do not choose new thresholds from these.
    paid = 5*history.firstPay+history.secondPay
    choose = history.newEV.ge(1)
    selected = history[choose]
    gross = paid[choose]
    ci = sample_ci(selected.day,(gross/6).to_numpy()[:,None])
    diagnostics = []
    for yr in [0,*range(2022,2027)]:
        pay = gross[selected.year.ne(yr)]
        diagnostics.append(dict(excluded=yr,n=len(pay),hits=pay.gt(0).sum(),roi=pay.mean()/6,
                                net=int(pay.sum()-600*len(pay)),lo=ci[0,0] if yr==0 else None,
                                hi=ci[1,0] if yr==0 else None))
    save(diagnostics,folder,"sensitivity")
    changes = []
    for (was,now),sub in history.groupby([history.ai5.ge(1),choose]):
        pay = paid.loc[sub.index]
        changes.append(dict(previous=was,corrected=now,races=len(sub),wins=pay.gt(0).sum(),
                            roi=pay.mean()/6,net=int(pay.sum()-600*len(pay))))
    save(changes,folder,"changes")
    return full


def archive(book):
    audit = read(book/"AlignedPortfolioReview.json")
    if (audit["projectionState"]!="verified" or audit["aligned"]["countsAreCurrent"] is not True
        or audit.get("cohortLockRecoveryRequired") or len(audit["races"])!=audit["aligned"]["racesObserved"]):
        raise ValueError("invalid audit")
    excluded = {(x["raceDate"],x["raceID"]) for x in audit["quality"]["resultExclusions"]}
    out = []
    for entry in audit["races"]:
        day,rid = entry["raceDate"],entry["raceID"]
        if not "2026-11-07"<=day<="2026-11-23" or (day,rid) in excluded or entry["resultState"]!="matched":
            continue
        raw = capture.load(book,day,rid)
        race = raw["prediction"]
        if (raw["fingerprint"]!=entry["inputFingerprint"] or race["raceID"]!=rid or
            verified_fresh_win_odds(race)[1]!="missing_source_provenance"):
            raise ValueError("input state changed")
        block = pd.DataFrame(race["horses"])[["number","name","popularity","odds"]]
        block["id"] = rid
        out.append(block)
    return pd.concat(out,ignore_index=True)


def card(ordered,ref):
    if len(ordered)<3:
        return dict(band=False,selected=False,top=None,second=None)
    band = ordered[ordered.odds.lt(15)]
    enough = len(band)>=2
    market = ordered.sort_values(["market","odds","number"],ascending=[False,True,True]).iloc[0]
    first = ordered.iloc[0]
    use = enough and first.odds<15 and first.number!=market.number
    row = dict(band=enough,selected=use,top=int(first.number),
               second=int(band.iloc[1].number) if enough else None)
    if not use:
        return row
    second = band.iloc[1]
    rec = dict(day=first.day,mass=ordered.market.sum(),sizeBand=len(band),disagree=True)
    for key,horse in [("first",first),("second",second)]:
        rec[key+"market"]=horse.market
        rec[key+"prior"]=horse.prior
    p = calibrate(ref,pd.DataFrame([rec]),True)[0]
    row["ev"] = (5*p[0]*first.odds+p[1]*second.odds)/6
    row["p1"],row["p2"],row["pRest"] = p
    return row


def timing(history,panel,full,book,dest):
    raw = archive(book)
    ids = set(raw.id)
    base = history[history["日付"].le(END)].copy()
    mask = base["レースID"].astype(str).isin(ids)
    keys = pd.MultiIndex.from_frame(base.loc[mask,["レースID","馬番"]])
    q = raw.set_index(["id","number"],verify_integrity=True)
    if (len(keys)!=len(q) or not keys.is_unique or not np.array_equal(
            q.loc[keys,"name"].to_numpy(),base.loc[mask,"馬名"].to_numpy())):
        raise ValueError("roster mismatch")
    if not np.isfinite(q[["popularity","odds"]]).all().all() or q.odds.min()<1:
        raise ValueError("invalid quote")
    closing = base.loc[mask].set_index(["レースID","馬番"])
    base.loc[mask,"単勝オッズ"] = q.loc[keys,"odds"].to_numpy()
    base.loc[mask,"人気"] = q.loc[keys,"popularity"].to_numpy()
    horses,r = race_features(base,start=2015)
    r["full"] = r.raw
    scores = rank_dogs(horses,r,2025)
    scores = scores[scores.id.isin(ids)].rename(columns={"日付":"day","ai":"prior"})
    # Only compare fields with valid final histories and at least three closing outsiders.
    close = panel[panel.id.isin(ids)]
    train = full[full.year.lt(2026)]
    results = []
    for rid,g in close.groupby("id"):
        entry = dict(id=rid,day=str(g.day.iloc[0].date()))
        for stage,block in [("early",scores[scores.id.eq(rid)]),("final",g)]:
            ordered = block.sort_values(["prior","odds","number"],ascending=[False,True,True])
            for k,v in card(ordered,train).items():
                entry[stage+"_"+k] = v
        results.append(entry)
    t = pd.DataFrame(results)
    if len(t)!=141 or len(ids)!=146:
        raise ValueError("legacy overlap changed")
    ref = predict(full)
    relevant = ref[ref.index.isin(t.id)&ref.disagree]
    sure = t[t.final_selected].set_index("id")
    if set(sure.index)!=set(relevant.index) or not np.allclose(sure.final_ev,relevant.loc[sure.index,"ai5"]):
        raise ValueError("closing gate failed to reproduce")
    # Use only archived inputs and pre-2026 estimates to reproduce entry choices.
    prior = ref[ref.disagree & ref.year.lt(2026)].copy()
    prior["category"] = classify(prior.ai5)
    for stage in ["early","final"]:
        selected = t[t[stage+"_selected"]].copy()
        frame = selected[[stage+"_p1",stage+"_p2",stage+"_pRest"]].copy()
        frame.columns = P
        frame["category"] = classify(selected[stage+"_ev"])
        frame["day"] = pd.to_datetime(selected.day)
        p = corrected(prior,frame)
        ev = np.zeros(len(frame))
        pay = np.zeros(len(frame))
        for i,(suffix,units) in enumerate([("top",5),("second",1)]):
            index = pd.MultiIndex.from_arrays([selected.id,selected[stage+"_"+suffix].astype(int)])
            last = closing.loc[index]
            prices = q.loc[index,"odds"] if stage=="early" else last["単勝オッズ"]
            ev += p[:,i]*prices.to_numpy()*units/6
            pay += (last["単勝オッズ"]*100).round().to_numpy()*last["着順"].eq(1).to_numpy()*units
        t.loc[selected.index,stage+"_adjusted"] = ev
        t.loc[selected.index,stage+"_paid"] = pay
    save(t,dest,"timing")


def options():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("book","receipts","output","history","report"):
        parser.add_argument("--"+key,type=Path,required=True)
    parser.add_argument("--pilot",type=Path,nargs="+",required=True)
    return parser.parse_args()


if __name__=="__main__":
    args=options()
    args.report.mkdir(exist_ok=True,parents=True)
    panel = build_panel(args,first_year=2016,band_limit=15)
    full = analyze(panel,args.report)
    timing(prior_features(pd.read_parquet(args.history)),panel,full,args.book,args.report)
