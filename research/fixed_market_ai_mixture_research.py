"""Evaluate fixed pre-frozen market/AI weights, grouped by source and odds band.
No coefficient fitting, historical shadow reconstruction, or production writes.
"""
import argparse
from collections import defaultdict,Counter
from pathlib import Path
from statistics import mean
from math import log,isclose
import json,sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"production"))
import formal_portfolio_capture as cap
from evaluate_market_shrink_shadow import _read_shadow, expected_window, evaluate
from market_shrink_shadow import AI_WEIGHTS,FIELDS,fingerprint
from inspect_frozen_win_probabilities import official_podium,paired_race_uncertainty
from odds_freshness_research import classify

def require(ok,reason):
    if not ok:raise ValueError(reason)

def run(root):
    root=Path(root)
    audit=json.loads((root/"AlignedPortfolioReview.json").read_text())
    require(audit.get("version")=="aligned-portfolio-review-v1" and audit.get("inputPolicy")=="formal-portfolio-inputs-v1" and audit.get("startDate")=="2026-11-03" and audit["quality"]["fullInputEvidenceRequired"] is True,"audit contract")
    baseline=evaluate(root,audit) # strict validation of every frozen shadow, source hashes and arithmetic
    excluded={(r["raceDate"],r["raceID"]) for r in audit["quality"]["resultExclusions"]}
    rows=defaultdict(list);sources=Counter();all_dates=set();source_dates=defaultdict(set)
    for row in audit["races"]:
        day,rid=row["raceDate"],row["raceID"]
        path=root/"reports"/day.replace("-","")/"market_shrink_shadow_v1"/(rid+".json")
        if not path.is_file() or row["resultState"]!="matched" or (day,rid) in excluded:continue
        b=cap.load(root,day,rid);p=b["prediction"];s=_read_shadow(path)
        require(b["fingerprint"]==row["inputFingerprint"] and s["sourcePredictionSha256"]==fingerprint(p),"input binding")
        expected_window(p,s)
        evidence=p.get("winOddsFreshness") or {}
        provider=evidence.get("sourceProvider")
        if provider=="jra_official_web" and evidence.get("freshnessStatus")=="verified_within_30m" and classify(evidence.get("sourceUpdatedAtJST"),evidence.get("receivedAtJST"))["status"]=="fresh": group="verifiedJRA"
        elif provider=="netkeiba_api":group="netkeiba"
        else:group="otherOrUnverified"
        sources[group]+=1;all_dates.add(day);source_dates[group].add(day)
        horses=p["horses"];nums=[h["number"] for h in horses]
        bands={"all":nums,"20plus":[h["number"] for h in horses if h["odds"]>=20],
               "10to50":[h["number"] for h in horses if 10<=h["odds"]<50]}
        for event,k in (("win",1),("top2",2),("top3",3)):
            podium=official_podium(row["actualFinish"],nums,k,rid)
            if podium is None:continue
            for band,ns in bands.items():
                if not ns:continue
                hs=[h for h in s["horses"] if h["number"] in ns]
                scores={}
                for name in AI_WEIGHTS:
                    pairs=[(h["probabilitiesPct"][event][name]/100,int(h["number"] in podium)) for h in hs]
                    scores[name]={"brier":mean((v-y)**2 for v,y in pairs),"logloss":mean(-y*log(max(1e-9,v))-(1-y)*log(max(1e-9,1-v)) for v,y in pairs)}
                r={"date":day,"raceID":rid,"horses":len(ns),"hits":len(set(ns)&podium),"scores":scores}
                for g in ("allSources",group):rows[g,band,event].append(r)
    summary=[]
    for (source,band,event),rs in sorted(rows.items()):
        summary.append({"source":source,"band":band,"event":event,"races":len(rs),"days":len({r["date"] for r in rs}),"horses":sum(r["horses"] for r in rs),"hits":sum(r["hits"] for r in rs),
            "means":{name:{m:mean(r["scores"][name][m] for r in rs) for m in ("brier","logloss")} for name in AI_WEIGHTS},
            "deltas":{name:paired_race_uncertainty([r["scores"][name]["brier"]-r["scores"]["marketOnly"]["brier"] for r in rs]) for name in AI_WEIGHTS if name!="marketOnly"}})
    return {"researchOnly":True,"scope":"pre-registered fixed weights only, first frozen shadows and audit matched results; no selection or promotion; small subgroup results descriptive",
            "auditGeneratedAtJST":audit["generatedAtJST"],"qualityIssues":len(audit["quality"]["issues"]),"counts":baseline["counts"],"sourceCounts":dict(sources),"days":sorted(all_dates),"sourceDates":{k:sorted(v) for k,v in source_dates.items()},"summary":summary}
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--root",type=Path,default=ROOT);p.add_argument("--output",type=Path,required=True);a=p.parse_args()
    result=run(a.root)
    a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    print("MIXTURE_RESEARCH",json.dumps(result,ensure_ascii=False,allow_nan=False))
