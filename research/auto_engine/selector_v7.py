"""Evidence-driven next-task selector. Static policy, not an LLM or arbitrary code execution."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import subprocess
from queue_v3 import JOBS, checkpoint, verified, require, save
from snapshot_gate_v5 import snapshot
from feature_inventory_v3 import present
from model_comparison_v2 import load, window
from auto_research_engine import analyze

VERSION="research-selector-v7-20261216"
SOURCE="36600f5f639b91123a0790506b97ada702d330eb"
HORSE_FIELDS=("bodyWeight","bodyWeightChange")
RACE_FIELDS=("winOddsFreshness",)
NEXT_TASK="frozen_feature_missingness_v1"

def proposals(inv):
    n,h=inv["matchedRaces"],inv["horseRows"]
    require(type(n) is int and type(h) is int and n>0 and h>=n*3,"invalid inventory counts")
    counts={}
    for key,den,section in [(k,h,"horseFieldPresence") for k in HORSE_FIELDS]+[(k,n,"raceFieldPresence") for k in RACE_FIELDS]:
        value=inv[section].get(key,0)
        require(type(value) is int and 0<=value<=den,"invalid field coverage")
        counts[key]={"present":value,"total":den,"missing":den-value}
    items=[]
    if any(v["missing"] for v in counts.values()):
        items.append({"id":NEXT_TASK,"status":"ready","reason":"frozen feature availability is incomplete","evidence":counts})
    pacefields={"runningStyle","paceForecast","expectedPace","runningPosition"}
    observed=set(inv["horseFieldPresence"])|set(inv["raceFieldPresence"])
    if not pacefields&observed:
        items.append({"id":"pace_provenance_v1","status":"needs_separate_source_review","reason":"named pace/style fields absent from formal inventory; other archives not assessed"})
    issues=inv["qualityIssues"]
    require(type(issues) is int and issues>=0,"invalid quality issues")
    if issues:
        items.append({"id":"audit_integrity_v1","status":"blocked_for_confirmation","reason":"unresolved upstream audit issues","evidence":{"issueCount":issues}})
    items.append({"id":"independent_validation_v1","status":"needs_new_verified_records","reason":"prior records are exploratory, not untouched validation"})
    return items

def empty():
    return {"races":0,"horseRows":0,"missingBodyWeight":0,"missingBodyWeightChange":0,"missingWinOddsFreshness":0}

def missingness(rows):
    total=empty()
    dates=defaultdict(empty)
    for day,pred in rows:
        hs=pred["horses"]
        require(isinstance(hs,list) and len(hs)>=3,"invalid horse roster")
        row={"races":1,"horseRows":len(hs),
             "missingBodyWeight":sum(not present(h.get("bodyWeight")) for h in hs),
             "missingBodyWeightChange":sum(not present(h.get("bodyWeightChange")) for h in hs),
             "missingWinOddsFreshness":int(not present(pred.get("winOddsFreshness")))}
        for k,v in row.items():
            total[k]+=v;dates[day][k]+=v
    return {"total":total,"byDate":dict(sorted(dates.items())),
            "limitations":["Field presence, not measurement validity or price age.",
                           "No imputation, causal inference, model fitting or ticket selection."]}

def research(root,inv):
    raw=lambda p:json.loads(subprocess.check_output(["git","-C",str(root),"show","HEAD:"+p]))
    audit=raw("AlignedPortfolioReview.json");daily=raw("research/AlignedDailyResearch.json")
    analyze(audit,daily)
    tracked=set(subprocess.check_output(["git","-C",str(root),"ls-tree","-r","--name-only","HEAD"],text=True).splitlines())
    rows=[]
    for r in audit["races"]:
        if r["resultState"]!="matched":continue
        day,rid=r["raceDate"],r["raceID"]
        require(f"reports/{day.replace('-','')}/portfolio_live10/{rid}.json" in tracked,"capture not tracked")
        bundle=load(root,day,rid)
        require(bundle["fingerprint"]==r["inputFingerprint"] and all(p in tracked for p in bundle["sources"]),"capture identity mismatch")
        pred=bundle["prediction"]
        require(pred["captureQuality"]=="formal_10min" and pred["predictionTiming"]=="live_10min","not formal capture")
        window(day,pred["startTime"],pred["capturedAtJST"])
        rows.append((day,pred))
    data=missingness(rows);t=data["total"]
    require(t["races"]==inv["matchedRaces"] and t["horseRows"]==inv["horseRows"],"inventory cohort mismatch")
    for field,key in [("bodyWeight","missingBodyWeight"),("bodyWeightChange","missingBodyWeightChange")]:
        require(t[key]==t["horseRows"]-inv["horseFieldPresence"].get(field,0),"horse inventory mismatch")
    require(t["missingWinOddsFreshness"]==t["races"]-inv["raceFieldPresence"].get("winOddsFreshness",0),"race inventory mismatch")
    return data

def main():
    p=argparse.ArgumentParser();p.add_argument("--root",type=Path,required=True);p.add_argument("--checkpoint",type=Path,required=True);p.add_argument("--output",type=Path,required=True);a=p.parse_args()
    root=a.root.resolve();prior=a.checkpoint.resolve();out=a.output.resolve()
    require(not out.is_relative_to(root) and not out.exists(),"new external output directory required")
    require(snapshot(root)["commit"]==SOURCE,"unexpected prior source")
    require(snapshot(Path(__file__).resolve().parents[2])["key"]==snapshot(root)["key"],"research input trees differ")
    q=checkpoint(prior,SOURCE)
    require(q.get("status")=="registered_jobs_complete" and q.get("researchOnly") is True and q.get("promotionApproved") is False and q.get("autoBetEnabled") is False and all(verified(prior,j,q["jobs"][j]) for j in JOBS),"prior checkpoint invalid")
    inv=json.loads((prior/"feature_inventory.json").read_text())
    require(inv["sourceCommit"]==SOURCE and inv["researchOnly"] is True and inv["promotionApproved"] is False and not inv["exclusions"],"inventory invalid or incomplete")
    items=proposals(inv)
    ready=[x for x in items if x["status"]=="ready"]
    require(len(ready)<=1 and all(x["id"]==NEXT_TASK for x in ready),"unexpected ready task")
    result={"version":VERSION,"sourceCommit":SOURCE,"researchOnly":True,"promotionApproved":False,"autoBetEnabled":False,
            "checkpointSHA256":hashlib.sha256((prior/"queue.json").read_bytes()).hexdigest(),
            "proposals":items,"dispatchLimit":1,"dispatched":0,
            "limitations":["Deterministic rule-based selector, no AI-generated code or arbitrary commands.",
                           "No new forward evaluation, schedule, agent integration or production changes."]}
    out.mkdir(parents=True)
    save(out/"research_plan.json",result)
    if ready:
        report=research(root,inv)
        save(out/"missingness.json",report)
        ready[0]["status"]="completed";result["dispatched"]=1
        print("V7_MISSINGNESS",json.dumps(report))
    save(out/"research_plan.json",result)
    print("V7_PLAN",json.dumps({"dispatched":result["dispatched"],"proposals":items}))
if __name__=="__main__":main()
