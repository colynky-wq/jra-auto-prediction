"""Inventory frozen formal features; presence is not proof of leakage-free provenance."""
from collections import Counter
from pathlib import Path
import argparse,json,math,subprocess
from model_comparison_v2 import load, window, need
from auto_research_engine import analyze

def present(value):
    return value is not None and value!="" and (not isinstance(value,float) or math.isfinite(value))

def inventory(root):
    head=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
    tracked=set(subprocess.check_output(["git","-C",str(root),"ls-tree","-r","--name-only",head],text=True).splitlines())
    def read(p):return json.loads(subprocess.check_output(["git","-C",str(root),"show",head+":"+p]))
    audit=read("AlignedPortfolioReview.json");daily=read("research/AlignedDailyResearch.json")
    analyze(audit,daily)
    racekeys=Counter();horsekeys=Counter();nr=nh=0;exclusions=[]
    for r in audit["races"]:
        if r["resultState"]!="matched":continue
        day,rid=r["raceDate"],r["raceID"]
        path=f"reports/{day.replace('-','')}/portfolio_live10/{rid}.json"
        try:
            need(path in tracked,"untracked capture")
            b=load(root,day,rid)
            need(all(p in tracked for p in b["sources"]),"untracked source")
            need(b["fingerprint"]==r["inputFingerprint"],"audit fingerprint mismatch")
            p=b["prediction"]
            need(p["captureQuality"]=="formal_10min" and p["predictionTiming"]=="live_10min","not formal")
            window(day,p["startTime"],p["capturedAtJST"])
            horses=p["horses"]
            need(isinstance(horses,list) and len(horses)>=3,"invalid roster")
            nr+=1; nh+=len(horses)
            racekeys.update(k for k,v in p.items() if k!="horses" and present(v))
            for h in horses: horsekeys.update(k for k,v in h.items() if present(v))
        except (ValueError,KeyError,TypeError,OSError) as e:
            exclusions.append({"date":day,"raceID":rid,"reason":str(e)})
    need(nr+len(exclusions)==audit["aligned"]["matchedResultRaces"],"cohort mismatch")
    return {"sourceCommit":head,"researchOnly":True,"promotionApproved":False,"matchedRaces":nr,"horseRows":nh,
            "qualityIssues":len(audit["quality"]["issues"]),"exclusions":exclusions,
            "raceFieldPresence":dict(sorted(racekeys.items())),"horseFieldPresence":dict(sorted(horsekeys.items())),
            "limitations":["Presence counts only in verified frozen portfolio prediction; other sources not surveyed.",
                           "No proof of historical provenance, leakage-free construction or suitability for modeling.",
                           "No model fitting or betting."]}

def main():
    p=argparse.ArgumentParser();p.add_argument("--root",type=Path,required=True);p.add_argument("--output",type=Path,required=True);a=p.parse_args()
    root=a.root.resolve();out=a.output.resolve()
    need(not out.is_relative_to(root) and not out.exists(),"external new output required")
    subprocess.run(["git","-C",str(root),"diff","--quiet","HEAD","--"],check=True)
    data=inventory(root)
    out.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print("FEATURE_INVENTORY",json.dumps(data,ensure_ascii=False,allow_nan=False))

if __name__=="__main__":main()
