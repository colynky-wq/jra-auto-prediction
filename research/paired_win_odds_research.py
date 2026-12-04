"""Compare independently saved paired single-win quotes; no network or production writes."""
import argparse
from collections import Counter
from datetime import timedelta
from math import log, isfinite
from pathlib import Path
from statistics import mean, median
import json
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"production"))
from odds_freshness_research import classify
from win_odds_freshness import parse_official_datetime

def finite_price(x):
    v=float(x)
    if not isfinite(v) or v<=0: raise ValueError("invalid odds")
    return v

def normalize(odds):
    z=sum(1/v for v in odds.values())
    return {k:1/v/z for k,v in odds.items()}

def summary(rows):
    return {"n":len(rows),"equal":sum(x["netkeiba"]==x["jra"] for x in rows),
            "netkeibaLower":sum(x["netkeiba"]<x["jra"] for x in rows),
            "meanAbsRelativeError":mean(x["absRelativeError"] for x in rows) if rows else None,
            "medianAbsRelativeError":median(x["absRelativeError"] for x in rows) if rows else None,
            "ge10pct":sum(x["absRelativeError"]>=0.1-1e-9 for x in rows),
            "ge20pct":sum(x["absRelativeError"]>=0.2-1e-9 for x in rows),
            "ge30pct":sum(x["absRelativeError"]>=0.3-1e-9 for x in rows)}

def paired(root):
    rows=[]; races=[]; excluded=[]; scored=[]
    for path in sorted((Path(root)/"reports").glob("*/all_bet_v1/win/*.json")):
        d=json.loads(path.read_text())
        p=d.get("prediction",{}); e=p.get("winOddsFreshness") or {}
        if e.get("sourceProvider")!="jra_official_web": continue
        day=path.parents[2]; rid=path.stem
        try:
            if d.get("status")!="ready" or p["raceID"]!=rid or e["sourceRaceID"]!=rid: raise ValueError("identity or status")
            if e["sourceRaceDateJST"]!=day.name or p["raceDate"].replace("-","")!=day.name: raise ValueError("date")
            if p["captureQuality"]!="formal_10min" or p["predictionTiming"]!="live_10min": raise ValueError("not formal")
            if e.get("freshnessStatus")!="verified_within_30m" or classify(e["sourceUpdatedAtJST"],e["receivedAtJST"])["status"]!="fresh": raise ValueError("JRA freshness")
            gap=(parse_official_datetime(d["receivedAtJST"])-parse_official_datetime(e["receivedAtJST"])).total_seconds()
            if not 0<=gap<=30: raise ValueError("receipt gap exceeds 30 seconds")
            j={int(h["number"]):finite_price(h["odds"]) for h in p["horses"]}
            k={int(n):finite_price(v["low"]) for n,v in d["odds"].items()}
            if len(j)!=len(p["horses"]) or set(j)!=set(k): raise ValueError("roster")
            jp,kp=normalize(j),normalize(k)
            own=[{"raceID":rid,"date":day.name,"horseNumber":n,"jra":j[n],"netkeiba":k[n],
                  "absRelativeError":abs(k[n]/j[n]-1),"signedRelativeError":k[n]/j[n]-1} for n in sorted(j)]
            rows.extend(own)
            races.append({"raceID":rid,"date":day.name,"receiptGapSeconds":gap,
                          "marketTotalVariation":0.5*sum(abs(jp[n]-kp[n]) for n in j),
                          "jraTop":min(j,key=lambda n:(j[n],n)),"netkeibaTop":min(k,key=lambda n:(k[n],n)),**summary(own)})
            # Outcomes are used only for descriptive retrospective evaluation.
            # A changed roster, unresolved finish or tied winner is excluded.
            try:
                actual=[r for r in json.loads((day/"ResultData.json").read_text()) if r["raceID"]==rid and r["raceDate"]==p["raceDate"]]
                if len(actual)!=1: raise ValueError("result missing/duplicate")
                horses=actual[0]["horses"]
                names={int(h["number"]):h["name"] for h in horses}
                if names!={int(h["number"]):h["name"] for h in p["horses"]}: raise ValueError("changed roster")
                if any(h.get("resultStatus")!="確定" for h in horses): raise ValueError("nonfinal")
                winners=[int(h["number"]) for h in horses if h.get("finishPosition")==1]
                if len(winners)!=1: raise ValueError("nonunique winner")
                n=winners[0]
                scored.append({"raceID":rid,"winner":n,"jraLogLoss":-log(jp[n]),"netkeibaLogLoss":-log(kp[n]),
                               "jraBrier":sum((jp[i]-(i==n))**2 for i in j),"netkeibaBrier":sum((kp[i]-(i==n))**2 for i in j)})
            except (OSError,ValueError,KeyError,TypeError) as exc:
                excluded.append({"raceID":rid,"stage":"result","reason":str(exc)})
        except (ValueError,KeyError,TypeError) as exc:
            excluded.append({"raceID":rid,"stage":"pair","reason":str(exc)})
    return {"researchOnly":True,"scope":"current canonical win records, fresh verified JRA prediction odds and netkeiba sidecar within 30 seconds; not a betting rule or causal test",
            "overall":summary(rows),"byJraOdds":{"below5":summary([r for r in rows if r["jra"]<5]),"5to20":summary([r for r in rows if 5<=r["jra"]<20]),"20plus":summary([r for r in rows if r["jra"]>=20])},
            "races":races,"rows":rows,"exclusions":excluded,"resultScores":scored,
            "scoreMeans":{k:mean(x[k] for x in scored) if scored else None for k in ("jraLogLoss","netkeibaLogLoss","jraBrier","netkeibaBrier")}}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--root",type=Path,default=ROOT)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    d=paired(a.root)
    a.output.write_text(json.dumps(d,ensure_ascii=False,indent=2,allow_nan=False))
    print("PAIRED_ODDS_RESEARCH",json.dumps({k:v for k,v in d.items() if k!="rows"},ensure_ascii=False,allow_nan=False))
