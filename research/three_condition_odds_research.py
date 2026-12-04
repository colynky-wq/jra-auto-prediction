"""Read-only paired provider-market and frozen challenger comparison.
A/B market-only use the same Plackett-Luce transformation; B formal AI is separate.
No refit, prediction backfill, auto-bet, or production writes.
"""
import argparse
from collections import Counter,defaultdict
from datetime import timedelta
from itertools import permutations
from math import log, isfinite
from pathlib import Path
from statistics import mean
import json,sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"production"))
import formal_portfolio_capture as cap
from odds_freshness_research import classify
from inspect_frozen_win_probabilities import official_podium,paired_race_uncertainty

def require(ok,why):
    if not ok: raise ValueError(why)

def prob(v):
    require(type(v) in (int,float) and isfinite(v) and 0<=v<=100,"invalid stored probability")
    return v/100

def pl(odds):
    require(len(odds)>=3 and all(type(v) in (int,float) and isfinite(v) and v>=1 for v in odds.values()),"invalid odds")
    z=sum(1/v for v in odds.values())
    q={n:1/v/z for n,v in odds.items()}
    p2=dict(q);p3=dict(q)
    for i,j in permutations(q,2):
        p=q[i]*q[j]/(1-q[i])
        p2[j]+=p;p3[j]+=p
        for k in q:
            if k!=i and k!=j:
                p3[k]+=p*q[k]/(1-q[i]-q[j])
    return {"win":q,"top2":p2,"top3":p3}

def score(probs,podium,numbers):
    if not numbers:return None
    ps=[(min(1-1e-9,max(1e-9,probs[n])),int(n in podium)) for n in numbers]
    return {"brier":mean((p-y)**2 for p,y in ps),"logloss":mean(-y*log(p)-(1-y)*log(1-p) for p,y in ps)}

def compare(root):
    root=Path(root)
    a=json.loads((root/"AlignedPortfolioReview.json").read_text())
    require(a.get("projectionState")=="verified" and a.get("aligned",{}).get("countsAreCurrent") is True and a.get("cohortLockRecoveryRequired") is not True,"audit gate blocked")
    require(a.get("version")=="aligned-portfolio-review-v1" and a.get("inputPolicy")=="formal-portfolio-inputs-v1" and a.get("startDate")=="2026-11-03" and a["quality"]["fullInputEvidenceRequired"] is True,"audit policy")
    require(len(a["races"])==a["aligned"]["racesObserved"],"audit cohort size")
    excluded={(r["raceDate"],r["raceID"]) for r in a["quality"]["resultExclusions"]}
    scores=[];skips=[];paired=0;candidate_hashes=set()
    for row in a["races"]:
        day,rid=row["raceDate"],row["raceID"]
        folder=root/"reports"/day.replace("-","")
        shadow=folder/"no_current_odds_v1"/(rid+".json")
        if not shadow.is_file():continue
        try:
            b=cap.load(root,day,rid)
            require(b["fingerprint"]==row["inputFingerprint"],"audit fingerprint mismatch")
            p=b["prediction"];e=p.get("winOddsFreshness") or {}
            if e.get("sourceProvider")!="jra_official_web":continue
            require(row.get("resultState")=="matched" and (day,rid) not in excluded,"result not matched")
            require(p["predictionTiming"]=="live_10min" and p["captureQuality"]=="formal_10min","nonformal")
            n=json.loads((folder/"all_bet_v1/win"/(rid+".json")).read_text())
            require(n["status"]=="ready" and cap.digest(n["prediction"])==cap.digest(p),"netkeiba binding")
            require(e["sourceRaceID"]==rid and e["sourceRaceDateJST"]==day.replace("-","") and e.get("freshnessStatus")=="verified_within_30m" and classify(e["sourceUpdatedAtJST"],e["receivedAtJST"])["status"]=="fresh","JRA freshness")
            gap=(cap.stamp(n["receivedAtJST"])-cap.stamp(e["receivedAtJST"])).total_seconds()
            require(0<=gap<=30,"receipt gap")
            cap.window(day,p["startTime"],n["receivedAtJST"])
            s=json.loads(shadow.read_text())
            require(s["recordFingerprint"]==cap.digest({k:v for k,v in s.items() if k!="recordFingerprint"}),"shadow fingerprint")
            require(s["sourcePredictionSha256"]==cap.digest(p) and s["capturedAtJST"]==p["capturedAtJST"] and s["raceID"]==rid and s["raceDate"]==day,"shadow binding")
            require(s["version"]=="no-current-odds-first-T10-shadow-v1-20261122" and s["modelVersion"]=="no-current-odds-challenger-v1-20261122" and s["researchOnly"] is True and s["candidatePromotionApproved"] is False and s["formalPredictionAIChanged"] is False and s["formalRecommendationsEnabled"] is False and s["autoBetEnabled"] is False,"shadow policy")
            require(cap.window(day,p["startTime"],s["capturedAtJST"])<=cap.window(day,p["startTime"],s["recordedAtJST"]),"shadow chronology")
            h=p["horses"];nums=[x["number"] for x in h]
            require(len(set(nums))==len(nums) and [x["number"] for x in s["candidateHorses"]]==nums,"shadow roster")
            j={x["number"]:x["odds"] for x in h};k={int(i):v["low"] for i,v in n["odds"].items()}
            require(set(j)==set(k),"quote roster")
            sources={"A_netkeibaMarket":pl(k),"B_jraMarket":pl(j),
                "B_jraFormalAI":{ev:{x["number"]:prob(x[field]) for x in h} for ev,field in (("win","aiProbability"),("top2","aiTop2Probability"),("top3","aiTop3Probability"))},
                "C_noCurrentOddsAI":{ev:{x["number"]:prob(x[field]) for x in s["candidateHorses"]} for ev,field in (("win","winPct"),("top2","top2Pct"),("top3","top3Pct"))}}
            candidate_hashes.add(s["modelSha256"])
            paired+=1
            for ev,count in (("win",1),("top2",2),("top3",3)):
                podium=official_podium(row["actualFinish"],nums,count,rid)
                if podium is None:continue
                for group,subset in (("all",nums),("jra20plus",[i for i in nums if j[i]>=20])):
                    if not subset:continue
                    scores.append({"raceID":rid,"raceDate":day,"event":ev,"group":group,"horses":len(subset),
                        "scores":{name:score(v[ev],podium,subset) for name,v in sources.items()}})
        except (ValueError,KeyError,TypeError,OSError) as exc:
            skips.append({"raceDate":day,"raceID":rid,"reason":str(exc)})
    require(len(candidate_hashes)<=1,"mixed shadow model hashes")
    summary={}
    for group in ("all","jra20plus"):
        summary[group]={}
        for ev in ("win","top2","top3"):
            subset=[r for r in scores if r["group"]==group and r["event"]==ev]
            names=("A_netkeibaMarket","B_jraMarket","B_jraFormalAI","C_noCurrentOddsAI")
            summary[group][ev]={"races":len(subset),"horses":sum(r["horses"] for r in subset),
                "means":{name:{metric:mean(r["scores"][name][metric] for r in subset) if subset else None for metric in ("brier","logloss")} for name in names},
                "pairedDeltaBrierVsBMarket":{name:paired_race_uncertainty([r["scores"][name]["brier"]-r["scores"]["B_jraMarket"]["brier"] for r in subset]) for name in names if name!="B_jraMarket"}}
    return {"researchOnly":True,"scope":"audit-bound historical descriptive comparison; A and B market-only isolate odds transformation, B formal AI vs C different models; A formal AI unavailable without frozen full feature matrix",
        "auditGeneratedAtJST":a["generatedAtJST"],"auditQualityIssueCount":len(a["quality"]["issues"]),"pairedRaces":paired,"candidateModelHashes":sorted(candidate_hashes),"summary":summary,"exclusions":skips,"scores":scores}
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--root",type=Path,default=ROOT);p.add_argument("--output",type=Path,required=True);x=p.parse_args()
    # Uniform 3 runners must produce top3=1, top2=2/3, win=1/3.
    t=pl({1:3,2:3,3:3})
    assert abs(t["top3"][1]-1)<1e-9 and abs(t["top2"][1]-2/3)<1e-9
    result=compare(x.root)
    x.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    print("THREE_CONDITION_RESEARCH",json.dumps({k:v for k,v in result.items() if k!="scores"},ensure_ascii=False,allow_nan=False))
