"""Five retrospective pace tests. Keep measured sectionals separate from ticket selection."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit, softmax

from pace_baseline_runtime import eligible_record
from research_longshot_pace import END, features, picks, predictions
from research_longshot_second import sample_ci
from research_longshot_win_portfolio import HISTORY_SHA, prior_features
from review_longshot_win_portfolio import frozen_inputs
from research_longshot_wide_coherent import (build_races, combinations_for_field,
        outcome_probabilities, pair_marginals, softmax_by_race)
from research_wide_race_context import (forecast, attach_payouts, sha, PAYOUT_SHA,
        aligned_candidates, frozen_models, wide_results, path_for, official_podium,
        frozen_coherent_field, odds_underdog, capture)
from research_wide_pair_support import CAPTURE_NAME, read, validate_capture, december

PACE_INPUT = ["sizeField","frontCount","leadCount","favCount","coverage","meanFront",
              "maxLead","meanLead","maxFront","short","turf"]
KEY = ["venue","surface","distance","length"]


def styles(h):
    v = features(h)
    v = v[v["日付"].dt.year.ge(2019) & ~v["障害"].fillna(False)].copy()
    v["id"] = v["レースID"].astype(str)
    v["number"] = v["馬番"]
    v["venue"] = v.id.str[4:6]
    v["straight"] = v.venue.eq("04") & v["芝ダ"].eq("芝") & v["距離"].eq(1000)
    known = v.n.ge(3) & ~v.straight
    v["known"] = known
    v["sprinter"] = known & v.lead.ge(.30)
    v["forward"] = known & v.front.ge(.45)
    v["late"] = known & v.front.lt(.25) & v.kick.ge(.55)
    v["fav"] = v["人気"].le(3)
    v["duelist"] = v.fav & v.forward
    v["dog"] = v["人気"].ge(6) & v["単勝オッズ"].ge(10)
    return v


def context(v):
    f = v.groupby("id").agg(day=("日付","first"),sizeField=("id","size"),
        straight=("straight","first"),venue=("venue","first"),surface=("芝ダ","first"),
        distance=("距離","first"),frontCount=("forward","sum"),leadCount=("sprinter","sum"),
        favCount=("duelist","sum"),coverage=("known","mean"),meanFront=("front","mean"),
        maxLead=("lead","max"),meanLead=("lead","mean"),maxFront=("front","max"))
    f["length"] = 600+f.distance%200
    f["short"] = f.distance.le(1400).astype(int)
    f["turf"] = f.surface.eq("芝").astype(int)
    f["lone"] = f.leadCount.eq(1)
    f["duel"] = f.favCount.ge(2)
    f["usePace"] = ~f.straight & (f.lone | f.frontCount.ge(3) | f.duel)
    return f


def lagged_clock(f, folder, inputs=PACE_INPUT):
    # The target uses the measured initial split. No timing value goes into PACE_INPUT.
    laps = [r for p in sorted(folder.glob("*/RaceLapData.json"))
            for r in read(p)["races"] if eligible_record(r) and "2024-01-01"<=r["raceDate"]<="2026-11-28"]
    a = pd.DataFrame(laps).set_index("raceID",verify_integrity=True)
    g = f.loc[f.index.intersection(a.index)].copy()
    a = a.loc[g.index]
    for col,key in [("distance","distanceM"),("length","earlyRecordedDistanceM"),("surface","surface")]:
        if not g[col].eq(a[key]).all():
            raise ValueError("sectional metadata mismatch")
    if not g.day.eq(pd.to_datetime(a.raceDate)).all():
        raise ValueError("sectional date mismatch")
    g["seconds"] = a.earlyRecordedTimeSeconds
    old = g.day.dt.year.lt(2026)
    ref = g[old].groupby(KEY).seconds.agg(n="size",cut=lambda x:x.quantile(.25))
    g = g.join(ref[ref.n.ge(30)],on=KEY).dropna(subset=["cut"])
    g["fast"] = g.seconds.lt(g.cut)
    train = g[g.day.dt.year.lt(2026)]
    test = g[g.day.dt.year.eq(2026)].copy()
    x = train[inputs].to_numpy(float)
    mean,sd = x.mean(0),np.maximum(x.std(0),1e-8)
    x = np.column_stack([np.ones(len(x)),(x-mean)/sd])
    y = train.fast.to_numpy(float)

    def loss(w):
        s = x@w
        pen = np.r_[0.,10*w[1:]]
        return np.logaddexp(0,s).sum()-y@s+.5*pen@w, x.T@(expit(s)-y)+pen

    opt = minimize(loss,np.zeros(x.shape[1]),jac=True,method="L-BFGS-B")
    if not opt.success:
        raise ValueError(opt.message)
    threshold = np.quantile(expit(x@opt.x),.75)
    test["prob"] = expit(opt.x[0]+(test[inputs].to_numpy(float)-mean)/sd@opt.x[1:])
    test["expectedFast"] = test.prob.ge(threshold)
    test["normal"] = test[KEY].merge(train.groupby(KEY).fast.mean().rename("normal"),
                       left_on=KEY,right_index=True,how="left").normal
    return test, dict(training=len(train),assessment=len(test),threshold=threshold,
                      input=inputs,mean=mean.tolist(),scale=sd.tolist(),beta=opt.x.tolist())


def switch_report(p, dest):
    rows = []
    for period,g in [("all",p),("earlier",p[p.year.le(2021)]),("recent",p[p.year.ge(2022)]),
                     ("except2025",p[p.year.ne(2025)]),*[(str(y),s) for y,s in p.groupby("year")]]:
        for key in ["Pay","One","Two"]:
            f = g if key=="Pay" else g[g.priorSelect]
            ref = f["prior"+key]
            for model in ["prior","pace","switch"]:
                flag = f.usePace if model=="switch" else np.full(len(f),model=="pace")
                pay = f["pace"+key].where(flag,ref)
                if pay.isna().any():
                    raise ValueError("unknown payout")
                delta = (pay-ref)/6
                dh = 100*(pay.gt(0).astype(int)-ref.gt(0).astype(int))
                lo,hi = sample_ci(f.day,np.column_stack([delta,dh]))
                rows.append(dict(period=period,method=key,model=model,races=len(pay),uses=int(flag.sum()),
                    hits=int(pay.gt(0).sum()),hitPct=100*pay.gt(0).mean(),roi=pay.mean()/6,
                    net=int(pay.sum()-600*len(pay)),deltaPP=delta.mean(),lo=lo[0],hi=hi[0],
                    hitDelta=dh.mean(),hitLo=lo[1],hitHi=hi[1]))
    save(rows,dest/"switch.csv")


def save(rows,path):
    pd.DataFrame(rows).to_csv(path,index=False,float_format="%.10f")


def investigate(v,d,folder,dest):
    race = picks(d)
    race = race[race.day.le(END)]
    f = context(v).loc[race.index]
    race["usePace"] = f.usePace
    if len(race)!=23461 or race.priorSelect.sum()!=819:
        raise ValueError("original cohort changed")
    switch_report(race,dest)
    f = f[~f.straight].copy()
    u = v[v.id.isin(f.index)].copy()
    u["won"] = u["着順"].eq(1)
    u["placed"] = u["着順"].le(3)
    u["yen"] = 100*u["単勝オッズ"]*u.won
    inv = 1/u["単勝オッズ"]
    u["market"] = inv/inv.groupby(u.id).transform("sum")
    u["led"] = u["初角"].eq(1).where(u["初角"].gt(0)).astype(float)
    u["frontFav"] = u.fav & u["初角"].gt(0) & (u["初角"]/u["頭数"]).le(.25)
    u["valid"] = ~u.fav | u["初角"].gt(0)
    team = u[u.fav].groupby("id")
    f["contest"] = team.frontFav.sum().ge(2).where(team.valid.all()).astype(float)
    f["favFail"] = (~team.won.any()).astype(float)
    f["favPlace"] = team.placed.mean()
    f["favMarket"] = team.market.sum()
    f["dogWin"] = u[u.dog].groupby("id").won.max().astype(float)
    f["dogMarket"] = u[u.dog].groupby("id").market.sum()
    f["dogGap"] = f.dogWin-f.dogMarket
    f["favGap"] = 1-f.favFail-f.favMarket
    rows = []
    for period,part in [("all",f),("early",f[f.day.dt.year.le(2021)]),
                        ("recent",f[f.day.dt.year.ge(2022)]),("2026",f[f.day.dt.year.eq(2026)])]:
        for flag,g in part.groupby("duel"):
            rows.append(dict(period=period,duel=flag,n=len(g),cornerN=g.contest.count(),
                    contest=g.contest.mean(),favFail=g.favFail.mean(),favPlace=g.favPlace.mean(),
                    favGap=g.favGap.mean(),dogWin=g.dogWin.mean(),market=g.dogMarket.mean(),gap=g.dogGap.mean()))
    save(rows,dest/"favorites.csv")
    leader = u[u.sprinter].sort_values(["lead","front","number"],ascending=[False,False,True])
    leader = leader.drop_duplicates("id").set_index("id").join(f[["lone","day"]])
    rows = []
    for label,part in [("any",leader),("dog",leader[leader.dog])]:
        for flag,g in part.groupby("lone"):
            rows.append(dict(group=label,lone=flag,n=len(g),cornerN=g.led.count(),leadPct=100*g.led.mean(),
                winPct=100*g.won.mean(),marketPct=100*g.market.mean(),placePct=100*g.placed.mean(),
                wins=g.won.sum(),roi=g.yen.mean()))
    save(rows,dest/"leader.csv")
    clock,info = lagged_clock(f,folder)
    # Additional check: how much does the running style add beyond race size and coverage?
    control,_ = lagged_clock(f,folder,["sizeField","coverage","short","turf"])
    if not control.index.equals(clock.index):
        raise ValueError("clock reference differs")
    y = clock.fast.astype(float)
    diagnostic = (y-clock.prob)**2-(y-control.prob)**2
    low,high = sample_ci(clock.day,diagnostic.to_numpy()[:,None])
    info.update(controlBrier=((y-control.prob)**2).mean(),vsControl=diagnostic.mean(),
                controlLo=low[0],controlHi=high[0])
    late = u[u.late & u.dog].merge(d[["id","number","prior"]], on=["id","number"],validate="one_to_one")
    late = late.sort_values(["prior","単勝オッズ","number"],ascending=[False,True,True]).drop_duplicates("id")
    clock = clock.join(late.set_index("id")[["won","placed","market","yen"]].astype(float))
    rows = []
    for field in ["expectedFast","fast","duel"]:
        for flag,g in clock.groupby(field):
            t = g.dropna(subset=["won"])
            rows.append(dict(test=field,yes=flag,n=len(g),fast=g.fast.mean(),meanProb=g.prob.mean(),
                closerN=len(t),wins=t.won.sum(),win=t.won.mean(),place=t.placed.mean(),market=t.market.mean(),
                gap=(t.won-t.market).mean(),roi=t.yen.mean()))
    save(rows,dest/"fast.csv")
    errors = (clock.fast.astype(float)-clock.prob)**2-(clock.fast.astype(float)-clock.normal)**2
    lo,hi = sample_ci(clock.day,errors.to_numpy()[:,None])
    info.update(brier=((clock.fast.astype(float)-clock.prob)**2).mean(),
                courseBrier=((clock.fast.astype(float)-clock.normal)**2).mean(),lo=lo[0],hi=hi[0])
    checks = []
    g = leader[leader.dog & leader.lone]
    for label,part,values in [
            ("loneWinGap",g,g.won.astype(float)-g.market),
            ("loneROI",g,g.yen),
            ("duelWinGap",f[f.duel],f.loc[f.duel,"dogGap"]),
            ("fastDifference",clock,clock.fast.astype(float)-clock.normal)]:
        ci = sample_ci(part.day,values.to_numpy()[:,None])
        checks.append(dict(measure=label,n=len(part),mean=values.mean(),lo=ci[0,0],hi=ci[1,0]))
    for flag in ["expectedFast","fast"]:
        part = clock.dropna(subset=["won"])
        for name in ["placed","won","yen"]:
            agg = part.groupby(["day",flag])[name].agg(["sum","size"]).unstack(fill_value=0)
            ix = np.random.default_rng(20261212).integers(len(agg),size=(3000,len(agg)))
            def group_mean(level):
                return (agg["sum"][level].to_numpy()[ix].sum(1)/
                        agg["size"][level].to_numpy()[ix].sum(1))
            diff = group_mean(True)-group_mean(False)
            est = part.loc[part[flag],name].mean()-part.loc[~part[flag],name].mean()
            low,high = np.quantile(diff,[.025,.975])
            checks.append(dict(measure=flag+"_"+name,n=len(part),mean=est,lo=low,hi=high))
    save(checks,dest/"diagnostics.csv")
    return info


def triple_signals(matrix):
    """In the very same horse order as the unordered top-three distribution."""
    _, triples, _ = combinations_for_field(len(matrix))
    alone, front, kick, fav = matrix.T
    a,b,c = triples.T

    def cross(x):
        return x[a]*x[b]+x[a]*x[c]+x[b]*x[c]

    return np.column_stack([alone[triples].sum(1),cross(front),kick[triples].sum(1),cross(fav)])


def by_race(v):
    w = v[v["日付"].dt.year.ge(2025) & v["単勝オッズ"].notna() & v["人気"].notna()].sort_values(["id","number"]).copy()
    # Remove scratched horses before calculating projected pressure.
    g = w.groupby("id")
    w["leadAlone"] = w.lead*np.exp(-(g.lead.transform("sum")-w.lead))
    w["finishPressure"] = (w.kick-.5)*(g.front.transform("sum")-w.front)
    w["favFront"] = w.front*w.fav
    names = ["leadAlone","front","finishPressure","favFront"]
    w.loc[w.straight,names] = 0.
    return {rid:(g.number.to_numpy(int),g[names].to_numpy(float)) for rid,g in w.groupby("id")}


def signals(pool, rid, numbers):
    ids, matrix = pool[rid]
    if not np.array_equal(numbers,ids):
        raise ValueError("wide field alignment "+rid)
    return triple_signals(matrix)


def inputs(args, pool, year):
    full = pd.read_parquet(args.cache/f"full{year}.parquet")
    source = pd.read_parquet(args.cache/f"pairs{year}.parquet")
    numbers = {str(k):np.sort(s.to_numpy(int)) for k,s in full.groupby("レースID")["馬番"]}
    for field in build_races(full,source):
        block = source.iloc[field.pair_rows]
        rid = block.raceID.iloc[0]
        if field.day.year!=2000+year or field.observed is None:
            raise ValueError("unexpected year or target")
        yield field,rid,signals(pool,rid,numbers[rid]),block


def learn_wide(args,pool,base):
    parts,logs,wins = [],[],[]
    for field,rid,x,block in inputs(args,pool,25):
        parts.append(x)
        logs.append(np.log(outcome_probabilities(field,base)))
        wins.append(field.observed)
    sizes = np.array([len(m) for m in logs])
    starts = np.r_[0,sizes.cumsum()[:-1]]
    x = np.concatenate(parts)
    scale = np.maximum(x.std(0),1e-8)
    x /= scale
    log = np.concatenate(logs)
    ix = starts+np.asarray(wins)
    observed = x[ix].mean(0)

    def cost(w):
        scores = log+x@w
        p,z = softmax_by_race(scores,starts,sizes)
        return ((z-scores[ix]).mean()+.005*(w@w),x.T@p/len(ix)-observed+.01*w)

    result = minimize(cost,np.zeros(x.shape[1]),method="L-BFGS-B",jac=True)
    if not result.success:
        raise ValueError(result.message)
    return result.x/scale,len(ix)


def cards(rid,day,field,x,numbers,truth,base,beta):
    p = outcome_probabilities(field,base)
    for name,m in [("baseline",p),("pace",softmax(np.log(p)+x@beta))]:
        if not np.isclose(m.sum(),1) or not np.isclose(pair_marginals(field,m).sum(),3):
            raise ValueError("invalid joint probability")
        q,ix,tickets = forecast(field,numbers,m)
        yield dict(raceID=rid,day=day,model=name,tickets=tickets,brier=((q-truth)**2).mean(),
                   hit2=int(truth[ix[:2]].any()),hit3=int(truth[ix].any()))


def replay(args,v,pool,base,beta,*,forecast_fn=None):
    later = v[v["日付"].gt(END)]
    audit = read(args.book/"AlignedPortfolioReview.json")
    if audit["projectionState"]!="verified" or not audit["aligned"]["countsAreCurrent"]:
        raise ValueError("unverified audit")
    records = {r["raceID"]:r for r in audit["races"] if r["resultState"]=="matched"}
    receipts = {x["raceID"]:x for x in read(args.receipts)}
    # Check identity, ties and every positive dividend before pricing the new cards.
    december(args.pilot, list(receipts.values()),base)
    rows = []
    for rid,g in later.groupby("id"):
        day = str(g["日付"].iloc[0].date())
        if rid in receipts:
            path, = [p for root in args.pilot if (p:=root/"reports/20261212/jra_wide_pilot"/rid/CAPTURE_NAME).exists()]
            race = validate_capture(read(path),day)["prediction"]
            saved = read(path_for(path.parents[4],day,rid))
            pay = {(a,b):n for a,b,n in receipts[rid]["pairs"]}
        else:
            raw = capture.load(args.book,day,rid)
            row = records[rid]
            if raw["fingerprint"]!=row["inputFingerprint"]:
                raise ValueError("fingerprint mismatch")
            race = raw["prediction"]
            saved = read(path_for(args.snapshots,day,rid))
            podium = official_podium(row["actualFinish"],[h["number"] for h in race["horses"]],3,rid)
            payout = wide_results(args.book,race,podium)
            if not payout:
                raise ValueError("missing dividend "+rid)
            pay = {(int(k[:2]),int(k[2:])):int(vv[1]) for k,vv in payout.items() if vv[1]>0}
        if not aligned_candidates(race,saved):
            raise ValueError("mismatched replay input "+rid)
        horses = sorted(race["horses"],key=lambda h:h["number"])
        outsider = odds_underdog([h["popularity"] for h in horses],[h["odds"] for h in horses])
        field,all_pairs = frozen_coherent_field(race,horses,outsider,saved)
        numbers = all_pairs[field.candidate_edges]
        truth = np.array([tuple(p) in pay for p in numbers])
        if forecast_fn is None:
            x = signals(pool,rid,[h["number"] for h in horses])
            plans = cards(rid,day,field,x,numbers,truth,base,beta)
        else:
            plans = forecast_fn(rid,day,field,numbers,truth,base,beta)
        for r in plans:
            for k in [2,3]:
                r[f"paid{k}"] = sum(pay.get(t,0) for t in r["tickets"][:k])
            rows.append(r)
    return pd.DataFrame(rows)


def wide_summary(label,frame):
    b,p = [frame[frame.model.eq(m)].set_index("raceID").sort_index() for m in ["baseline","pace"]]
    if not b.index.is_unique or not b.index.equals(p.index) or not b.day.equals(p.day):
        raise ValueError("not paired")
    rows = []
    for k in (2,3):
        key = f"hit{k}"
        paid = f"paid{k}"
        delta = p.brier-b.brier
        data = [delta,100*(p[key]-b[key])]
        if paid in p:
            data.append((p[paid]-b[paid])/k)
        lo,hi = sample_ci(b.day,np.column_stack(data))
        changed = sum(set(first[:k])!=set(second[:k]) for first,second in zip(b.tickets,p.tickets))
        item = dict(group=label,count=k,races=len(b),days=b.day.nunique(),changed=changed,
                    baseBrier=b.brier.mean(),paceBrier=p.brier.mean(),brierDelta=delta.mean(),
                    brierLo=lo[0],brierHi=hi[0],baseHits=b[key].sum(),paceHits=p[key].sum(),
                    baseHitPct=100*b[key].mean(),paceHitPct=100*p[key].mean(),hitLo=lo[1],hitHi=hi[1])
        if paid in p:
            item.update(baseROI=b[paid].mean()/k,paceROI=p[paid].mean()/k,
                        baseNet=b[paid].sum()-100*k*len(b),paceNet=p[paid].sum()-100*k*len(p),
                        payoutDelta=(p[paid]-b[paid]).sum(),roiLo=lo[2],roiHi=hi[2])
        rows.append(item)
    return rows


def wide(v,args):
    pool = by_race(v)
    base = frozen_models()["coherentV2"]
    beta,n = learn_wide(args,pool,base)
    rows = []
    for field,rid,x,block in inputs(args,pool,26):
        rows.extend(cards(rid,str(field.day.date()),field,x,block[["a","b"]].to_numpy(),
                     block.hit.to_numpy(bool),base,beta))
    frame = pd.DataFrame(rows)
    path = args.artifact/"longshot_wide_coherent/verified_payout_pairs_2026.csv"
    if sha(path)!=PAYOUT_SHA:
        raise ValueError("payout file changed")
    hist = attach_payouts(frame,pd.read_csv(path,dtype={"raceID":str}))
    fresh = replay(args,v,pool,base,beta)
    if (len(frame),len(hist),len(fresh))!=(2*2829,2*336,2*79) or set(hist.raceID)&set(fresh.raceID):
        raise ValueError("wide cohorts changed")
    summaries = []
    for label,part in [("history",frame),("payouts",hist),("saved",fresh)]:
        summaries.extend(wide_summary(label,part))
    save(summaries,args.report/"wide.csv")
    pd.concat([hist.assign(group="payouts"),fresh.assign(group="saved")]).drop(
        columns="brier").to_csv(args.report/"tickets.csv",index=False)
    return dict(training=n,weights=beta.tolist(),baseline=base)


def options():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("book","receipts","output","history","report","laps","cache","artifact","snapshots"):
        parser.add_argument("--"+key,type=Path,required=True)
    parser.add_argument("--pilot",type=Path,nargs="+",required=True)
    return parser.parse_args()


def run(h,d,args):
    args.report.mkdir(exist_ok=True,parents=True)
    v = styles(h)
    first = investigate(v,d,args.laps,args.report)
    second = wide(v,args)
    (args.report/"models.json").write_text(json.dumps(dict(clock=first,wide=second),indent=2)+"\n")


if __name__=="__main__":
    args = options()
    if hashlib.sha256(args.history.read_bytes()).hexdigest()!=HISTORY_SHA:
        raise ValueError("history changed")
    settled,races,entries = frozen_inputs(args)
    h = prior_features(pd.read_parquet(args.history),entries)
    run(h,predictions(h,settled,races),args)
