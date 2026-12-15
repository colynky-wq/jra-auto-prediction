"""Historical chronological calibration and race-type diagnostics; probability research only."""
from collections import defaultdict
from itertools import product
from pathlib import Path
import argparse, json, math, statistics, subprocess
from trio_concentration_audit import read, key, mean, coverage, load, stamp, window, digest, need, targets, distributions, shadow_tables, normalize, analyze, validate, combinations

VERSION="trio-market-calibration-v1-20261216"
CUTOFF="2026-11-23"
ALPHAS=(.75,.85,.95,1.,1.05,1.15,1.25)
MIXES=(0.,.1,.25,.5,1.)

def mix(m,a,alpha=1.,weight=0.):
    need(set(m)==set(a) and all(x>0 for x in m.values()) and all(x>0 for x in a.values()),"invalid distribution")
    logs={k:alpha*((1-weight)*math.log(m[k])+weight*math.log(a[k])) for k in m}
    top=max(logs.values())
    return normalize_any({k:math.exp(v-top) for k,v in logs.items()})

def normalize_any(x):
    total=math.fsum(x.values())
    return {k:v/total for k,v in x.items()}

def marginal(tab,ns):
    return {n:math.fsum(v for k,v in tab.items() if n in k) for n in ns}

def classify(m,a,ns,popular):
    mm,aa=marginal(m,ns),marginal(a,ns)
    sortedm=sorted(mm.values(),reverse=True)
    if any(mm[n]-aa[n]>=.10 for n in popular[:2]):
        typ="favorite_disagreement"
    elif sortedm[0]>=.70 and sortedm[0]-sortedm[1]>=.15:
        typ="stable_anchor"
    elif len(sortedm)>=4 and sortedm[3]>=.40 and sortedm[0]-sortedm[3]<=.25:
        typ="upper_cluster"
    else:
        typ="other_diffuse"
    return typ,mm,aa

def loss(tab,truth):
    return -math.log(max(tab[truth],1e-15))

def calibrate(train,grid):
    # Fit only earlier races; equal race weighting, deterministic ties favor unmodified market.
    scored=[(mean([loss(mix(r["market"],r["ai"],a,w),r["truth"]) for r in train]),abs(a-1)+w,a,w) for a,w in grid]
    nll,_,a,w=min(scored)
    return {"alpha":a,"weightAI":w,"trainingNLL":nll}

def model_probs(r,params):
    return {"direct_market":r["market"],"coherent_ai":r["ai"],
            "temperature":mix(r["market"],r["ai"],params["temperature"]["alpha"],0),
            "residual_blend":mix(r["market"],r["ai"],params["residual_blend"]["alpha"],params["residual_blend"]["weightAI"])}

def bootstrap_day(rows):
    # Exact resampling of up to five later race days; paired, not independent tickets.
    days=sorted({r[0] for r in rows})
    if not days or len(days)>6: return None
    agg=[(sum(v for d,v in rows if d==day),sum(d==day for d,v in rows)) for day in days]
    draws=[]
    for choices in product(range(len(days)),repeat=len(days)):
        total=sum(agg[i][0] for i in choices)
        n=sum(agg[i][1] for i in choices)
        if n: draws.append(total/n)
    draws.sort()
    return [draws[int((len(draws)-1)*.025)],draws[int((len(draws)-1)*.975)]]

def summarize(rows,params):
    if not rows: return {"n":0}
    names=("direct_market","coherent_ai","temperature","residual_blend")
    measures={m:[] for m in names}
    bins={m:[{"n":0,"expected":0.,"hits":0} for _ in range(6)] for m in names}
    for r in rows:
        tables=model_probs(r,params)
        base=loss(r["market"],r["truth"])
        for m,t in tables.items():
            ll=loss(t,r["truth"])
            measures[m].append({"day":r["day"],"loss":ll,"delta":ll-base,"brier":mean([(v-(k==r["truth"]))**2 for k,v in t.items()])})
            for k,v in t.items():
                idx=sum(v>=c for c in (.005,.01,.02,.05,.10))
                z=bins[m][idx];z["n"]+=1;z["expected"]+=v;z["hits"]+=int(k==r["truth"])
    n=len(rows)
    return {"n":n,"days":len({r["day"] for r in rows}),
            "models":{m:{"nll":mean([x["loss"] for x in a]),"brier":mean([x["brier"] for x in a]),
                        "nllDeltaVsDirect":mean([x["delta"] for x in a]),
                        "dayBootstrap95":bootstrap_day([(x["day"],x["delta"]) for x in a]),
                        "betterRaces":sum(x["delta"]< -1e-12 for x in a),
                        "dailyDelta":{day:mean([x["delta"] for x in a if x["day"]==day]) for day in sorted({x["day"] for x in a})},
                        "calibrationBins":bins[m]} for m,a in measures.items()},
            "bothFavoritesOut":{"actual":sum(r["bothOut"] for r in rows),
                                "marketExpected":sum(r["marketBothOut"] for r in rows),
                                "aiExpected":sum(r["aiBothOut"] for r in rows)}}

def run(root):
    audit=read(root/"AlignedPortfolioReview.json")
    daily=read(root/"research/AlignedDailyResearch.json")
    analyze(audit,daily)
    rows=[]; exclusions=[]
    for r in audit["races"]:
        if r["resultState"]!="matched": continue
        day,rid=r["raceDate"],r["raceID"]
        folder=root/"reports"/day.replace("-","")
        try:
            b=load(root,day,rid); need(b["fingerprint"]==r["inputFingerprint"],"audit binding")
            p=b["prediction"]; ns=[h["number"] for h in p["horses"]]
            truth=next(iter(targets(r["actualFinish"],ns)["trio"]))
            t=validate(read(folder/"triple_v1"/"trio"/(rid+".json")))
            need(t["status"]=="ready" and t["prediction"]==p,"quote prediction mismatch")
            window(day,p["startTime"],t["recordedAtJST"])
            payout=read(folder/"triple_payouts_v1"/"trio"/(rid+".json"))
            finger=payout.pop("fingerprint")
            need(digest(payout)==finger and payout["recordFingerprint"]==t["recordFingerprint"],"payout binding")
            need(stamp(day+"T"+p["startTime"])<=stamp(payout["retrievedAtJST"]),"payout before race")
            need(set(payout["payouts"])=={key(truth)},"payout result mismatch")
            pay=payout["payouts"][key(truth)]
            need(type(pay) is int and pay>0,"invalid payout")
            odds={x:float(t["odds"][key(x)]) for x in combinations(sorted(ns),3)}
            need(all(math.isfinite(v) and v>=1 for v in odds.values()),"bad odds")
            inv={x:1/v for x,v in odds.items()}
            direct={x:v/sum(inv.values()) for x,v in inv.items()}
            identity, st=shadow_tables(read(folder/"ticket_shadow_v1"/"prediction"/(rid+".json")),p)
            tables={"market_win_pl":distributions({h["number"]:h["marketProbability"] for h in p["horses"]})["trio"],
                    "formal_ai_pl":distributions({h["number"]:h["aiProbability"] for h in p["horses"]})["trio"],
                    "market_trio_direct":direct,"frozen_coherent":st["trio"]}
            market,ai=tables["market_trio_direct"],tables["frozen_coherent"]
            popular=sorted(ns,key=lambda n:(-next(h["marketProbability"] for h in p["horses"] if h["number"]==n),n))
            typ,mm,aa=classify(market,ai,ns,popular)
            fav=set(popular[:2])
            rows.append({"day":day,"id":rid,"type":typ,"chaos":r["chaosLevel"],"market":market,"ai":ai,
                         "truth":truth,"shadowIdentity":identity,"bothOut":int(not fav.intersection(truth)),
                         "marketBothOut":sum(v for k,v in market.items() if not fav.intersection(k)),
                         "aiBothOut":sum(v for k,v in ai.items() if not fav.intersection(k))})
        except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as e:
            exclusions.append({"day":day,"id":rid,"reason":str(e)})
    need(len(rows)+len(exclusions)==audit["aligned"]["matchedResultRaces"],"cohort count mismatch")
    need(len({r["shadowIdentity"] for r in rows})==1,"multiple model identities")
    train=[r for r in rows if r["day"]<=CUTOFF]
    test=[r for r in rows if r["day"]>CUTOFF]
    need(bool(train) and bool(test),"empty chronological split")
    params={"temperature":calibrate(train,[(a,0) for a in ALPHAS]),
            "residual_blend":calibrate(train,list(product(ALPHAS,MIXES)))}
    types=("favorite_disagreement","stable_anchor","upper_cluster","other_diffuse")
    return {"version":VERSION,"researchOnly":True,"autoBetEnabled":False,"promotionApproved":False,
            "cutoff":CUTOFF,"sourceCommit":subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip(),
            "qualityIssues":len(audit["quality"]["issues"]),"params":params,"exclusions":exclusions,
            "train":summarize(train,params),"later":summarize(test,params),
            "laterByType":{t:summarize([r for r in test if r["type"]==t],params) for t in types},
            "allByType":{t:summarize([r for r in rows if r["type"]==t],params) for t in types},
            "limitations":["Already examined historical data: later chronological split is not untouched prospective holdout.",
                           "Small number of race days; exact day resampling descriptive only; no multiple testing adjustment.",
                           "Types are illustrative and mutually exclusive with priority disagreement, anchor, cluster, other.",
                           "Calibration bins are ticket counts; correlated outcomes within each race.",
                           "No live ticket selection, staking, ROI or production changes."]}

def main():
    p=argparse.ArgumentParser();p.add_argument("--output",type=Path,required=True);a=p.parse_args()
    root=Path(__file__).resolve().parents[2]
    need(not a.output.resolve().is_relative_to(root) and not a.output.exists(),"external new output only")
    subprocess.run(["git","-C",str(root),"diff","--quiet","HEAD","--"],check=True)
    result=run(root)
    a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+"\n")
    # Emit compact summaries for CI log retrieval.
    def compact(s):
        return {**s,"models":{m:{k:v for k,v in x.items() if k!="calibrationBins"} for m,x in s.get("models",{}).items()}}
    small={**result,"train":compact(result["train"]),"later":compact(result["later"]),
           "laterByType":{k:compact(v) for k,v in result["laterByType"].items()},
           "allByType":{k:compact(v) for k,v in result["allByType"].items()},
           "laterBins":{m:v["calibrationBins"] for m,v in result["later"]["models"].items()}}
    print("TRIO_CALIBRATION_RESULT "+json.dumps(small,ensure_ascii=False,allow_nan=False))

if __name__=="__main__": main()
