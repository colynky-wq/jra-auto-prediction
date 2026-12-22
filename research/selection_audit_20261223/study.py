"""Offline diagnostic. No live prediction, threshold or ledger changes."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from itertools import combinations
from pathlib import Path
import csv
import json
import sys

import numpy as np
from scipy.optimize import linear_sum_assignment, minimize_scalar
from scipy.special import softmax
from attribution import horse_probability, profile, comparison, same_budget, selection_bridge, gate_ablation

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "production"))
from decision_price_study import results
from decision_review_v2 import key, payouts
from decision_v2 import forecast, distribution, blend
from replay_decision_v2 import cases, ROOT, read

JST = timezone(timedelta(hours=9))


def inputs(excluded):
    # Expand development only, never count a race twice across regimes.
    matched = {x["raceID"]:x for x in read(ROOT/"AlignedPortfolioReview.json")["races"]
               if x["resultState"]=="matched"}
    for d in sorted((ROOT/"reports").glob("2026????")):
        if not "20261017" <= d.name <= "20261206":
            continue
        for file in sorted((d/"all_bet_v1"/"win").glob("*.json")):
            rid = file.stem
            a = read(file)
            if a["status"]!="ready":
                excluded["not_ready"] += 1
                continue
            p = a["prediction"]
            if d.name >= "20261107":
                if rid not in matched:
                    excluded["not_matched"] += 1
                    continue
                stored = read(d/"portfolio_live10"/file.name)
                assert stored["fingerprint"] == matched[rid]["inputFingerprint"]
                p = stored["prediction"]
            path = d/"wide_odds_live10"/file.name
            w = read(path if path.exists() else d/"wide_odds"/file.name)
            assert rid == p["raceID"] == w["raceID"] == a["prediction"]["raceID"]
            assert p["raceDate"] == w["raceDate"] and p["raceDate"].replace("-","") == d.name
            post = datetime.fromisoformat(p["raceDate"]+"T"+p["startTime"]).replace(tzinfo=JST)
            receipt = datetime.fromisoformat(w["capturedAtJST"]).replace(tzinfo=JST)
            recorded = datetime.fromisoformat(a["recordedAtJST"])
            if (not 480 <= (post-receipt).total_seconds() <= 720 or recorded>=post
                    or w["officialDatetime"]!=a["officialDatetime"]):
                excluded["timing"] += 1
                continue
            same = all(h["odds"] == a["odds"][key(h["number"])]["low"] for h in p["horses"])
            if not same:
                assert p["winOddsFreshness"]["sourceProvider"] == "jra_official_web"
            cohort = "old" if same else "mixed"
            assert (cohort=="old")== (d.name < "20261130")
            finish, validation = results(d)
            if rid not in finish or rid not in validation:
                excluded["missing_result"] += 1
                continue
            try:
                top, paid = payouts(p["horses"],finish[rid],validation[rid])
                f = forecast(p["horses"],w["pairs"])
            except ValueError as e:
                excluded[str(e)] += 1
                continue
            yield cohort,d,rid,p,w,f,top,paid
    reasons = Counter()
    for item in cases(reasons):
        yield "sync",*item
    excluded.update(reasons)


class Race:
    def __init__(self, cohort, d, rid, p, w, f, top, paid):
        self.group, self.day, self.rid = cohort,d.name,rid
        if cohort!="forward":
            receipt=results(d)[0][rid]
            assert receipt["resultUpdatedAtJST"][:10].replace("-","")==self.day
        assert p["raceID"]==w["raceID"]==rid
        self.keys = sorted(f["ai"]["wide"])
        self.ai = np.array([f["ai"]["wide"][k] for k in self.keys])
        self.market = np.array([f["market"]["wide"][k] for k in self.keys])
        proxy = blend(f["ai"]["wide"],w["pairs"])["wide-proxy"]
        self.proxy = np.array([proxy[k] for k in self.keys])
        price = {key(x["number1"],x["number2"]):x["oddsLow"] for x in w["pairs"]}
        self.low = np.array([price[k] for k in self.keys])
        self.pay = np.array([paid.get(k,0) for k in self.keys])
        self.y = (self.pay>0).astype(int)
        self.top = top
        self.odds = {h["number"]:h["odds"] for h in p["horses"]}
        self.base_top = {n:v[2] for n,v in f["ai"]["top"].items()}
        self.picks = self.choose(self.ai)
        assert [self.keys[i] for i in self.picks] == f["ai"]["virtualWide"]
        # Enumerate a coherent distribution over the three finishers.
        raw = defaultdict(float)
        for order,mass in distribution({h["number"]:h["aiProbability"] for h in p["horses"]}):
            raw[tuple(sorted(order))] += mass
        triples = sorted(raw)
        idx = {t:i for i,t in enumerate(self.keys)}
        self.links = np.array([[idx[key(a,b)] for a,b in combinations(t,2)] for t in triples])
        self.offset = np.log([raw[t] for t in triples])
        self.feature = np.log(self.proxy/self.ai)[self.links].sum(axis=1)
        horse_proxy=horse_probability(self,self.proxy)
        h={n:np.log(horse_proxy[n]/v) for n,v in self.base_top.items()}
        self.horse_feature = np.array([sum(h[n] for n in t) for t in triples])
        self.observed = triples.index(tuple(sorted(top)))
        assert np.allclose(self.marginals(self.mass(0)),self.ai)
        assert set(self.links[self.observed])==set(np.flatnonzero(self.y))
        self.post_match = True
        if cohort=="sync":
            plan = read(d/"PaceRecordingSchedule.json")["races"]
            self.post_match = next(r["scheduledPostJST"] for r in plan if r["raceID"]==rid)==w["scheduledPostJST"]
            assert w["status"]=="verified_interim" and w["raceID"]==rid
            for evidence in (p["winOddsFreshness"],w["freshnessEvidence"]):
                assert evidence["sourceRaceID"]==rid and evidence["sourceProvider"]=="jra_official_web"

    def choose(self, pr):
        eligible = np.flatnonzero((pr>=.05)&(pr*self.low>=1.10))
        return sorted(eligible,key=lambda i:(-pr[i]*self.low[i],i))[:3]

    def mass(self,b,horse=False):
        return softmax(self.offset+b*(self.horse_feature if horse else self.feature))

    def marginals(self,q):
        return np.bincount(self.links.ravel(), weights=np.repeat(q,3), minlength=len(self.keys))

    def pmf(self,q,picks):
        count = np.isin(self.links,picks).sum(axis=1)
        return np.bincount(count,weights=q,minlength=4)


def fit(rows, day, horse=False):
    if not rows or max(r.day for r in rows)>=day:
        raise ValueError("prior dates only")
    def loss(b):
        total = 0.
        for r in rows:
            x = r.offset+b*(r.horse_feature if horse else r.feature)
            total += np.logaddexp.reduce(x)-x[r.observed]
        return total
    result = minimize_scalar(loss,bounds=(0,1),method="bounded",options={"xatol":1e-6})
    if not result.success:
        raise ValueError(result.message)
    return float(result.x)


def matched(r):
    # Match within race on AI probability. Do not consult outcomes or odds of winners.
    selected = r.picks
    controls = [i for i in range(len(r.keys)) if i not in selected]
    if not selected or not controls:
        return [],[]
    distance = abs(r.ai[selected,None] - r.ai[None,controls])
    a,b = linear_sum_assignment(distance)
    pairs = [(selected[i],controls[j]) for i,j in zip(a,b) if distance[i,j] <= .01]
    return [x for x,_ in pairs],[y for _,y in pairs]


def diagnostics(rows):
    buckets = defaultdict(Counter)
    for r in rows:
        a,b = matched(r)
        qualifying = np.flatnonzero(r.ai>=.05)
        sets = {"all":range(len(r.keys)), "p5":qualifying, "chosen":r.picks,
                "matched":a, "control":b, "first":r.picks[:1], "rest":r.picks[1:]}
        for i in r.picks:
            label = "low<10" if r.low[i]<10 else "low10-20" if r.low[i]<20 else "low20+"
            sets.setdefault(label,[]).append(i)
        for group,indices in sets.items():
            for i in indices:
                k=r.keys[i]
                x,y = sorted((int(k[:2]),int(k[2:])),key=lambda n:(r.odds[n],n))
                buckets[group].update(n=1,ai=r.ai[i],market=r.market[i],proxy=r.proxy[i],
                    hit=r.y[i],pay=r.pay[i],priceAtHit=round(100*r.low[i])*r.y[i],
                    shortExp=r.base_top[x],shortActual=int(x in r.top),
                    longExp=r.base_top[y],longActual=int(y in r.top),
                    conditionalExp=r.ai[i]/r.base_top[x]*int(x in r.top))
    return buckets


def summarize(rows, model):
    c = Counter()
    dist = np.array([1.])
    days = Counter()
    for r in rows:
        q = r.mass(r.hb,True) if model=="horse" else r.mass(r.b if model=="joint" else 0)
        pr = {"ai":r.ai,"half":(r.ai+r.proxy)/2,"joint":r.marginals(q),"horse":r.marginals(q),
              "proxy":r.proxy,"market":r.market}[model]
        picks=r.choose(pr)
        c.update(races=1,brier=float(np.mean((pr-r.y)**2)),frozenExpected=pr[r.picks].sum(),
                 entered=int(bool(picks)),tickets=len(picks),payout=r.pay[picks].sum(),
                 expected=pr[picks].sum(),hit=r.y[picks].sum())
        days[r.day]+=int(r.pay[picks].sum()-100*len(picks))
        if model in ("ai","joint","horse"):
            c["tripleLogLoss"]-=np.log(q[r.observed])
            dist=np.convolve(dist,r.pmf(q,r.picks))
    c["brier"]/=len(rows)
    if model in ("ai","joint","horse"):
        c["tripleLogLoss"]/=len(rows)
        observed=sum(r.y[r.picks].sum() for r in rows)
        assert np.isclose(dist.sum(),1.) and np.isclose(dist @ np.arange(len(dist)),c["frozenExpected"])
        c["frozenLowerTail"]=dist[:int(observed)+1].sum()
    c["positiveDays"]=sum(x>0 for x in days.values())
    c["days"]=len(days)
    return c


def write(name, table, output):
    fields=list(dict.fromkeys(k for r in table for k in r))
    with (output/name).open("w",encoding="utf8",newline="") as file:
        writer=csv.DictWriter(file,fieldnames=fields,lineterminator="\n")
        writer.writeheader()
        for row in table:
            writer.writerow({k:round(float(v),8) if isinstance(v,(float,np.floating)) else v for k,v in row.items()})


def main(output):
    output.mkdir(parents=True,exist_ok=True)
    excluded=Counter()
    rows=[Race(*item) for item in inputs(excluded)]
    write("exclusions.csv",[dict(reason=k,count=v) for k,v in sorted(excluded.items())],output)
    assert len(set(r.rid for r in rows))==len(rows)
    print("included",Counter(r.group for r in rows),"excluded",excluded)
    byday=defaultdict(list)
    for r in rows:
        byday[r.day].append(r)
    past=[]
    folds=[]
    for day,items in sorted(byday.items()):
        beta=fit(past,day) if day>="20261107" else None
        hb=fit(past,day,True) if beta is not None else None
        assert len({r.group for r in items})==1
        for r in items:
            r.b=beta
            r.hb=hb
        folds.append(dict(day=day,group=items[0].group,races=len(items),trained=len(past),
                          lastDay=past[-1].day if past else None,beta=beta,horseBeta=hb))
        past+=items
    sets={"old":[r for r in rows if r.group=="old" and r.b is not None],
          "mixed":[r for r in rows if r.group=="mixed"],
          "sync":[r for r in rows if r.group=="sync"]}
    sets["syncSamePost"]=[r for r in sets["sync"] if r.post_match]
    sets["syncLater"]=[r for r in sets["sync"] if r.day>"20261212"]
    for day in sorted({r.day for r in sets["syncLater"]}):
        same=[r for r in sets["sync"] if r.day<day]
        beta=fit(same,day)
        hbeta=fit(same,day,True)
        print("sync only",day,len(same),beta,hbeta)
        folds.append(dict(day=day,group="syncLater",races=sum(r.day==day for r in sets["syncLater"]),
                          trained=len(same),lastDay=same[-1].day,beta=beta,horseBeta=hbeta))
        for r in sets["syncLater"]:
            if r.day==day:
                r.same_beta=beta
                r.same_hbeta=hbeta
    write("folds.csv",folds,output)
    scores,calibration,daywise=[],[],[]
    horses,controls,budget,bridge,gates=[],[],[],[],[]
    for name,items in sets.items():
        if name=="syncLater":
            for r in items:
                r.b=r.same_beta
                r.hb=r.same_hbeta
        horses.extend(dict(cohort=name,**v) for v in profile(items))
        controls.append(dict(cohort=name,**comparison(items,matched)))
        budget.extend(dict(cohort=name,**v) for v in same_budget(items))
        gates.extend(dict(cohort=name,**v) for v in gate_ablation(items))
        if name in ("old","mixed","sync"):
            bridge.extend(dict(cohort=name,**v) for v in selection_bridge(items))
        for model in ("market","ai","proxy","half","horse","joint"):
            scores.append(dict(cohort=name,model=model,**summarize(items,model)))
        for group,values in diagnostics(items).items():
            calibration.append(dict(cohort=name,group=group,**values))
        for day in sorted({r.day for r in items}):
            sample=[r for r in items if r.day==day]
            for model in ("ai","half","joint"):
                daywise.append(dict(cohort=name,day=day,model=model,**summarize(sample,model)))
    write("bridge.csv",bridge,output)
    write("gates.csv",gates,output)
    write("budget.csv",budget,output)
    write("horses.csv",horses,output)
    write("controls.csv",controls,output)
    write("models.csv",scores,output)
    write("selection.csv",calibration,output)
    write("days.csv",daywise,output)


if __name__=="__main__":
    main(Path(sys.argv[1]) if len(sys.argv)>1 else HERE)
