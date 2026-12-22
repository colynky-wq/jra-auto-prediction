"""Exploratory comparison only. Keep lagged and synchronized quotes in separate cohorts."""
from collections import Counter, defaultdict
from datetime import datetime
from functools import lru_cache
from itertools import combinations
from statistics import mean
import numpy as np
from sklearn.linear_model import Ridge
from decision_review_v2 import key, payouts
from decision_v2 import forecast, blend
from replay_decision_v2 import ROOT, read, cases


@lru_cache(None)
def results(d):
    return ({r["raceID"]:r for r in read(d/"ResultData.json")},
            {r["raceID"]:r for r in read(d/"WideValidation.json")["races"]})


def samples():
    for row in read(ROOT/"AlignedPortfolioReview.json")["races"]:
        if row["resultState"]!="matched" or not "2026-11-07"<=row["raceDate"]<="2026-12-06":
            continue
        rid = row["raceID"]
        d=ROOT/"reports"/row["raceDate"].replace("-","")
        record=read(d/"portfolio_live10"/(rid+".json"))
        p=record["prediction"]
        w=read(d/"wide_odds_live10"/(rid+".json"))
        assert rid==p["raceID"]==w["raceID"] and record["fingerprint"]==row["inputFingerprint"]
        result,valid=results(d)
        top,paid=payouts(p["horses"],result[rid],valid[rid])
        delay=(datetime.fromisoformat(w["capturedAtJST"])-datetime.fromisoformat(w["officialDatetime"])).total_seconds()
        assert delay>120
        f=forecast(p["horses"],w["pairs"])
        yield "lagged",d,rid,p,w,f,top,paid
    d=ROOT/"reports"/"20261205"
    pilot=read(d/"JRAWidePilotCapture.json")
    p,w=pilot["prediction"],pilot["officialWide"]
    rid=p["raceID"]
    now=datetime.fromisoformat(pilot["recordedAtJST"])
    evidence=[p["winOddsFreshness"],w["freshnessEvidence"]]
    assert len({e["sourceUpdatedAtJST"] for e in evidence})==1
    assert all(e["sourceProvider"]=="jra_official_web" and e["sourceRaceID"]==rid and
               0<=(now-datetime.fromisoformat(e["sourceUpdatedAtJST"])).total_seconds()<=120 for e in evidence)
    result,valid=results(d)
    top,paid=payouts(p["horses"],result[rid],valid[rid])
    yield "pilot05",d,rid,p,w,forecast(p["horses"],w["pairs"]),top,paid
    for case in cases(Counter()):
        yield ("known",*case)


def policies(f,w):
    prices={key(t["number1"],t["number2"]):t["oddsLow"] for t in w["pairs"]}
    ai=f["ai"]["wide"]
    proxy=blend(ai,w["pairs"])["wide-proxy"]
    for pct in (0,25,50,75,100):
        pr={t:((100-pct)*ai[t]+pct*proxy[t])/100 for t in ai}
        ranked=sorted((t for t in pr if pr[t]>=.05 and pr[t]*prices[t]>=1.10),key=lambda t:(-pr[t]*prices[t],t))
        yield str(pct),pr,ranked[:3]
        if pct==50:
            for size in (1,2):
                yield "half"+str(size),pr,ranked[:size]
            yield "halfNoLoss",pr,[t for t in ranked[:3] if prices[t]>=len(ranked[:3])]
            yield "halfStress",pr,[t for t in ranked[:3] if prices[t]*pr[t]*.85>=1.1]
    n=sorted(f["ai"]["top"],key=lambda i:(-f["ai"]["top"][i][2],i))
    flow=[key(n[0],j) for j in n[1:4]]
    box=[key(a,b) for a,b in combinations(n[:3],2)]
    yield "flow",ai,flow
    yield "box",ai,box
    yield "switch",ai,flow if f["market"]["top"][f["favorite"]][0]>=.3 else box


def study():
    out=defaultdict(Counter)
    daily=defaultdict(Counter)
    drift=[]
    wide_drift=[]
    ids=defaultdict(set)
    for cohort,d,rid,p,w,f,top,paid in samples():
        assert rid not in ids[cohort]
        ids[cohort].add(rid)
        for name,pr,tickets in policies(f,w):
            cost,pay=len(tickets)*100,sum(paid.get(t,0) for t in tickets)
            c=out[cohort,name]
            c.update(races=1,part=int(cost>0),cost=cost,pay=pay,hits=int(pay>0),small=int(0<pay<cost),
                     loss=mean((v-(k in paid))**2 for k,v in pr.items()))
            daily[cohort,name][d.name]+=pay-cost
        if cohort=="known":
            raw_win=read(d/"all_bet_v1"/"win"/(rid+".json"))
            stale=raw_win["odds"]
            cutoff=datetime.fromisoformat(read(d/"jra_wide_pilot"/rid/"JRAWidePilotCapture.json")["recordedAtJST"])
            assert datetime.fromisoformat(raw_win["receivedAtJST"]) <= cutoff
            final={h["number"]:h["finalOdds"] for h in results(d)[0][rid]["horses"]}
            old_wide=read(d/"wide_odds_live10"/(rid+".json"))
            assert datetime.fromisoformat(old_wide["capturedAtJST"]).replace(tzinfo=cutoff.tzinfo)<=cutoff
            early_wide={key(t["number1"],t["number2"]):t["oddsLow"] for t in old_wide["pairs"]}
            # Final payouts are observed only on winners. No use in ticket selection.
            for t in w["pairs"]:
                k=key(t["number1"],t["number2"])
                if k not in paid or k not in early_wide:
                    continue
                low=t["oddsLow"]
                wide_drift.append([int(d.name),np.log(low),np.log(low/early_wide[k]),
                                   np.log(t["oddsHigh"]/low),np.log(paid[k]/(100*low))])
            for h in p["horses"]:
                n=h["number"]
                early=stale[key(n)]["low"]
                price=h["odds"]
                if final[n] and early>0 and price>0:
                    drift.append([int(d.name),np.log(price),np.log(price/early),np.log(final[n]/price)])
    assert not ids["lagged"] & ids["known"] and not ids["pilot05"] & ids["known"]
    print("sets", {k:len(v) for k,v in ids.items()},"pilot05 overlaps lagged",len(ids["lagged"]&ids["pilot05"]))
    for (g,name),c in out.items():
        c["loss"]=round(c["loss"]/c["races"],7)
        print(g,name,*[c[k] for k in ("part","hits","cost","pay","small","loss")],
              round(100*c["pay"]/c["cost"],2) if c["cost"] else None, "positive days",sum(v>0 for v in daily[g,name].values()))
    for name,data in [("win",drift),("wide-hit",wide_drift)]:
        a=np.array(data)
        for day in sorted(set(a[:,0]))[1:]:
            past=a[a[:,0]<day]
            later=a[a[:,0]==day]
            cols=[1] if name=="win" else [1,3]
            price=Ridge(alpha=1).fit(past[:,cols],past[:,-1])
            fit=Ridge(alpha=1).fit(past[:,1:-1],past[:,-1])
            print(name,"log MAE",day,len(past),len(later),np.mean(abs(later[:,-1])),
                  np.mean(abs(price.predict(later[:,cols])-later[:,-1])),
                  np.mean(abs(fit.predict(later[:,1:-1])-later[:,-1])))


if __name__=="__main__":
    study()
