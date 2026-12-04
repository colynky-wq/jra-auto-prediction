"""Offline, same-race, same-window quote comparison. No network or production writes."""
import argparse
from collections import Counter
from datetime import timedelta
from itertools import combinations
import json
from math import isfinite
from pathlib import Path
from statistics import mean, median
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"production"))
from formal_portfolio_capture import digest, stamp
from odds_freshness_research import classify

def require(condition, reason):
    if not condition:
        raise ValueError(reason)

def price(value):
    require(type(value) in (float,int) and isfinite(value) and value>=1,"invalid price")
    return float(value)

def table(kind, payload, official):
    out={}
    if kind=="wide":
        for item in payload["pairs"]:
            key=(item["number1"],item["number2"])
            require(key not in out and all(type(n) is int for n in key) and 1<=key[0]<key[1]<=18,"invalid or duplicate pair")
            lo,hi=price(item["oddsLow"]),price(item["oddsHigh"])
            require(lo<=hi,"reversed wide interval")
            out[key]=(lo,hi)
        require(payload["pairCount"]==len(out),"pair count mismatch")
    else:
        items=((tuple(t["numbers"]),t["odds"]) for t in payload["triples"]) if official else ((tuple(int(k[i:i+2]) for i in (0,2,4)),v) for k,v in payload["odds"].items() if len(k)==6 and k.isdigit())
        for key,value in items:
            require(len(key)==3 and all(type(n) is int and 1<=n<=18 for n in key) and list(key)==sorted(set(key)) and key not in out,"invalid or duplicate trio")
            out[key]=(price(value),)
        require(len(out)==(payload["tripleCount"] if official else len(payload["odds"])),"trio count mismatch")
    return out

def pair(kind,day,s,net):
    rid=s["raceID"]
    pred=net if kind=="wide" else net["prediction"]
    require(s["sourceRaceID"]==rid==pred["raceID"] and s["sourceRaceDateJST"]==day and s["raceDate"]==pred["raceDate"]==day[:4]+"-"+day[4:6]+"-"+day[6:],"race/date mismatch")
    require(s.get("researchOnly") is True and s["sourceProvider"]=="jra_official_web" and s["status"]=="verified_interim","official quote not eligible")
    require(net["apiStatus"]=="middle","netkeiba not interim")
    require((net.get("frozenAtFirstSuccessfulCapture") is True and net.get("capturePolicy")=="formal live_10min: 12-to-8 minutes before post") if kind=="wide" else (net["status"]=="ready" and pred["captureQuality"]=="formal_10min" and pred["predictionTiming"]=="live_10min"),"netkeiba not formal")
    post=stamp(s["scheduledPostJST"])
    require(post==stamp(pred["raceDate"]+"T"+pred["startTime"]),"post mismatch")
    jr, nk=stamp(s["receivedAtJST"]),stamp(net["capturedAtJST"] if kind=="wide" else net["receivedAtJST"])
    require(all(timedelta(minutes=8)<=post-t<=timedelta(minutes=12) for t in (jr,nk)),"outside formal window")
    require(classify(s["freshnessEvidence"]["sourceUpdatedAtJST"],s["receivedAtJST"])["status"]=="fresh","official quote not fresh")
    n_age=classify(net.get("officialDatetime"),net["capturedAtJST"] if kind=="wide" else net["receivedAtJST"])
    require(n_age["status"] in {"stale","fresh"},"netkeiba timestamp unavailable")
    gap=abs((jr-nk).total_seconds())
    require(gap<=30,"receipt gap exceeds 30 seconds")
    nums=s["horseNumbers"]
    require(nums==sorted(set(nums)) and all(type(n) is int and 1<=n<=18 for n in nums) and len(nums)>=3,"invalid roster")
    j,k=table(kind,s,True),table(kind,net,False)
    expected=set(combinations(nums,2 if kind=="wide" else 3))
    require(set(j)==set(k)==expected,"incomplete or mismatched combination coverage")
    rows=[]
    for key in sorted(j):
        row={"numbers":list(key),"jra":list(j[key]),"netkeiba":list(k[key]),"lowAbsRelativeError":abs(k[key][0]/j[key][0]-1),"lowSignedRelativeError":k[key][0]/j[key][0]-1}
        if kind=="wide":
            row.update(highAbsRelativeError=abs(k[key][1]/j[key][1]-1),highSignedRelativeError=k[key][1]/j[key][1]-1,intervalsDisjoint=k[key][1]<j[key][0] or j[key][1]<k[key][0])
        rows.append(row)
    return {"raceID":rid,"date":day,"kind":kind,"receiptGapSeconds":gap,"netkeibaAgeSeconds":n_age["ageSeconds"],"rows":rows}

def summarize(rows,field):
    a=[r[field] for r in rows]
    return {"n":len(a),"meanAbsRelativeError":mean(a) if a else None,"medianAbsRelativeError":median(a) if a else None,"ge10pct":sum(v>=.1-1e-9 for v in a),"ge20pct":sum(v>=.2-1e-9 for v in a),"ge30pct":sum(v>=.3-1e-9 for v in a)} if a else {"n":0,"meanAbsRelativeError":None,"medianAbsRelativeError":None,"ge10pct":None,"ge20pct":None,"ge30pct":None}

def run(root):
    paths=Path(root)/"reports"
    pairs=[]; exclusions=[]; inventory=Counter()
    for day in sorted(paths.glob("[0-9]"*8)):
        inventory["netkeibaWideFiles"]+=len(list((day/"wide_odds_live10").glob("*.json")))
        inventory["netkeibaTrioFiles"]+=len(list((day/"triple_v1/trio").glob("*.json")))
        candidates=[(day/"JRAWidePilotCapture.json","wide"),*((p,"trio") for p in (day/"jra_trio_research").glob("*.json"))]
        for path,kind in candidates:
            if not path.is_file(): continue
            inventory["official"+kind.title()+"Files"]+=1
            try:
                d=json.loads(path.read_text())
                fp="fingerprint" if kind=="wide" else "recordFingerprint"
                require(d[fp]==digest({k:v for k,v in d.items() if k!=fp}),"official record fingerprint mismatch")
                s=d.get("officialWide") if kind=="wide" else d["snapshot"]
                require(s is not None,"official quote missing")
                if kind=="wide": require(d["quoteStatus"]=="verifiedAtDecision","wide not verified at decision")
                require(s["raceID"].isdigit() and len(s["raceID"])==12,"invalid race identity")
                p=day/("wide_odds_live10" if kind=="wide" else "triple_v1/trio")/(s["raceID"]+".json")
                require(p.is_file(),"matched netkeiba record missing")
                pairs.append(pair(kind,day.name,s,json.loads(p.read_text())))
            except (OSError,KeyError,ValueError,TypeError,AttributeError) as exc:
                exclusions.append({"path":str(path.relative_to(paths)),"reason":str(exc)})
    summary={}
    for kind in ("wide","trio"):
        selected=[p for p in pairs if p["kind"]==kind]
        rows=[r for p in selected for r in p["rows"]]
        summary[kind]={"matchedRaces":len(selected),"lowOrPoint":summarize(rows,"lowAbsRelativeError")}
        if kind=="wide":
            summary[kind].update(high=summarize(rows,"highAbsRelativeError"),disjointIntervals=sum(r["intervalsDisjoint"] for r in rows) if rows else None)
    return {"researchOnly":True,"scope":"frozen netkeiba and official interim records, full matching roster and receipt gap <=30s; no final odds, no inference from missing values","inventory":dict(inventory),"summary":summary,"exclusions":exclusions,"pairs":pairs}

def self_test():
    import copy
    day="20261205"; rid="202606010101"
    s={"raceID":rid,"sourceRaceID":rid,"raceDate":"2026-12-05","sourceRaceDateJST":day,"researchOnly":True,"sourceProvider":"jra_official_web","status":"verified_interim","scheduledPostJST":"2026-12-05T10:00:00+09:00","receivedAtJST":"2026-12-05T09:50:10+09:00","freshnessEvidence":{"sourceUpdatedAtJST":"2026-12-05T09:49:00+09:00"},"horseNumbers":[1,2,3],"pairCount":3,"pairs":[{"number1":a,"number2":b,"oddsLow":10,"oddsHigh":12} for a,b in combinations([1,2,3],2)],"tripleCount":1,"triples":[{"numbers":[1,2,3],"odds":20}]}
    n={"raceID":rid,"raceDate":"2026-12-05","startTime":"10:00","apiStatus":"middle","officialDatetime":"2026-12-05 08:57:00","capturedAtJST":"2026-12-05 09:50:00","receivedAtJST":"2026-12-05T09:50:00+09:00","frozenAtFirstSuccessfulCapture":True,"capturePolicy":"formal live_10min: 12-to-8 minutes before post","pairCount":3,"pairs":[{"number1":a,"number2":b,"oddsLow":5,"oddsHigh":6} for a,b in combinations([1,2,3],2)],"prediction":{"raceID":rid,"raceDate":"2026-12-05","startTime":"10:00","captureQuality":"formal_10min","predictionTiming":"live_10min"},"status":"ready","odds":{"010203":10}}
    assert pair("wide",day,s,n)["rows"][0]["lowAbsRelativeError"]==0.5
    assert pair("wide",day,s,n)["rows"][0]["intervalsDisjoint"]
    assert pair("trio",day,s,n)["rows"][0]["lowAbsRelativeError"]==0.5
    for patch in ({"receivedAtJST":"2026-12-05T09:51:00+09:00"},{"status":"final_inspection"},{"horseNumbers":[1,2,3,4]}):
        try: pair("wide",day,{**s,**patch},n)
        except ValueError: pass
        else: raise AssertionError("invalid sample accepted")
    assert summarize([],"lowAbsRelativeError")["meanAbsRelativeError"] is None
    print("PAIRED_POOL_SYNTHETIC_TESTS_OK")

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--root",type=Path,default=ROOT)
    parser.add_argument("--output",type=Path,required=True)
    a=parser.parse_args()
    self_test()
    d=run(a.root)
    a.output.write_text(json.dumps(d,ensure_ascii=False,indent=2,allow_nan=False))
    print("PAIRED_POOL_RESEARCH",json.dumps({k:v for k,v in d.items() if k!="pairs"},ensure_ascii=False,allow_nan=False))
