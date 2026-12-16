"""Inventory recorded official JRA interim quotes, without network or model changes."""
from pathlib import Path
from collections import Counter, defaultdict
from itertools import combinations
import json, re, math, sys, subprocess, hashlib
SNAP="c3984c40a6f512155e02e69747b7b6c44e4a9096"
def need(x,msg):
    if not x: raise ValueError(msg)
def unsigned(d,key):return {k:v for k,v in d.items() if k!=key}
def coverage(s,k):
    ns=s["horseNumbers"]
    need(ns==sorted(set(ns)) and len(ns)>=3 and all(type(n) is int and 1<=n<=18 for n in ns),"roster")
    rows=s["pairs" if k==2 else "triples"]
    keys=[(x["number1"],x["number2"]) if k==2 else tuple(x["numbers"]) for x in rows]
    need(len(keys)==len(set(keys)) and set(keys)==set(combinations(ns,k)),"incomplete table")
    need(s["pairCount" if k==2 else "tripleCount"]==len(rows),"count")
    for x in rows:
        a,b=(x["oddsLow"],x["oddsHigh"]) if k==2 else (x["odds"],x["odds"])
        need(all(type(v) in (int,float) and math.isfinite(v) for v in (a,b)) and 1<=a<=b,"invalid price")
    return len(rows)
def main():
    root=Path(sys.argv[1]).resolve();out=Path(sys.argv[2]).resolve()
    need(not out.is_relative_to(root) and not out.exists(),"external new output")
    need(subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()==SNAP,"wrong snapshot")
    sys.path[:0]=[str(root/"production"),str(root/"research/auto_engine")]
    from formal_portfolio_capture import digest,stamp,window,load
    from win_odds_freshness import validate_win_odds_freshness
    from auto_research_engine import analyze
    audit=json.loads((root/"AlignedPortfolioReview.json").read_text());analyze(audit,json.loads((root/"research/AlignedDailyResearch.json").read_text()))
    matched={(r["raceDate"],r["raceID"]):r for r in audit["races"] if r["resultState"]=="matched"}
    tracked=subprocess.check_output(["git","-C",str(root),"ls-tree","-r","--name-only",SNAP],text=True).splitlines()
    paths=[p for p in tracked if p.startswith("reports/") and p.endswith(".json") and ("/jra_trio_research/" in p or p.endswith("/JRAWidePilotCapture.json") or "/jra_wide_research/" in p)]
    other_paths=[p for p in tracked if re.search(r"jra.*(?:wide|trio)|(?:wide|trio).*jra",p,re.I) and p.endswith(".json") and p not in paths and p.startswith("reports/")]
    rows=[];attempts=[]
    for path in paths:
        kind="trio" if "/jra_trio_research/" in path else "wide"
        try:
            d=json.loads((root/path).read_text())
            pilot=path.endswith("/JRAWidePilotCapture.json")
            key="fingerprint" if pilot else "recordFingerprint"
            need(d.get(key)==digest(unsigned(d,key)),"archive fingerprint")
            if pilot:
                s=d["officialWide"]
                if s is None:
                    rows.append({"path":path,"kind":kind,"state":"no_quote","reason":d.get("quoteStatus"),"date":d["prediction"]["raceDate"],"raceID":d["prediction"]["raceID"]});continue
                need(d["quoteStatus"]=="verifiedAtDecision","quote state")
                need(d["sourcePredictionSha256"]==digest(d["prediction"]),"pilot prediction fingerprint")
            else:s=d["snapshot"]
            day,rid=s["raceDate"],s["raceID"]
            need(s["researchOnly"] is True and s["schemaVersion"]==1 and s["status"]=="verified_interim" and s["sourceProvider"]=="jra_official_web","status")
            need(s["sourceRaceID"]==rid and s["sourceRaceDateJST"]==day.replace("-","") and path.split("/")[1]==day.replace("-",""),"identity")
            if not pilot:need(Path(path).stem==rid,"path race")
            elif "/jra_wide_pilot/" in path:need(Path(path).parent.name==rid,"pilot path race")
            post=stamp(s["scheduledPostJST"]);start=post.strftime("%H:%M")
            need(post.date().isoformat()==day and post.second==0 and post.microsecond==0,"post identity")
            recv=window(day,start,s["receivedAtJST"]);rec=window(day,start,d["recordedAtJST"])
            e=s["freshnessEvidence"];origin=stamp(e["sourceUpdatedAtJST"])
            need(e==validate_win_odds_freshness({**s,"sourceTimePrecision":e["sourceTimePrecision"],"data":{"official_datetime":e["sourceUpdatedAtJST"]}},recv),"freshness evidence")
            need(origin<=recv<=rec and (rec-origin).total_seconds()<=1800,"decision freshness")
            need(re.fullmatch("[0-9a-f]{64}",s["sourceEntryPageSha256"]) is not None,"entry source hash")
            n=coverage(s,2 if kind=="wide" else 3)
            same=False
            if (day,rid) in matched:
                b=load(root,day,rid);p=b["prediction"]
                need(b["fingerprint"]==matched[(day,rid)]["inputFingerprint"],"bundle fingerprint")
                need(set(s["horseNumbers"])=={h["number"] for h in p["horses"]} and stamp(day+"T"+p["startTime"]+":00")==post,"formal roster/post mismatch")
                if pilot:need(digest(d["prediction"])==digest(p),"pilot/formal mismatch")
                same=True
            rows.append({"path":path,"kind":kind,"state":"validated","date":day,"raceID":rid,"quotes":n,"matchedFormal":same,"ageAtReceiptSeconds":(recv-origin).total_seconds(),"sourceBeforePostMinutes":(post-origin).total_seconds()/60,"postRelativeFresh":(post-origin).total_seconds()<=1800})
        except (ValueError,KeyError,TypeError,OSError) as exc:rows.append({"path":path,"kind":kind,"state":"invalid","reason":str(exc)})
    for path in tracked:
        if path.startswith("reports/") and path.endswith(("/JRATrioPilotAttempt.json","/JRATrioPilotOutcome.json")):
            d=json.loads((root/path).read_text())
            attempts.append({"path":path,"raceID":d.get("raceID"),"date":d.get("raceDate"),"status":d.get("status"),"reason":d.get("reason"),"fingerprintValid":d.get("recordFingerprint")==digest(unsigned(d,"recordFingerprint"))})
    summary={}
    for k in ("wide","trio"):
        rr=[x for x in rows if x["kind"]==k];vv=[x for x in rr if x["state"]=="validated"]
        ids={(x["date"],x["raceID"]) for x in vv}
        common={(x["date"],x["raceID"]) for x in vv if x["matchedFormal"]}
        fresh={(x["date"],x["raceID"]) for x in vv if x["matchedFormal"] and x["postRelativeFresh"]}
        summary[k]={"files":len(rr),"states":dict(Counter(x["state"] for x in rr)),"uniqueRaces":len(ids),"days":len({d for d,r in ids}),"matchedFormal":len(common),"matchedFreshBeforePost30":len(fresh),"dates":sorted({d for d,r in ids}),"invalidReasons":dict(Counter(x.get("reason","") for x in rr if x["state"]!="validated"))}
    result={"sourceCommit":SNAP,"matchedFormal":len(matched),"qualityIssues":len(audit["quality"]["issues"]),"summary":summary,"otherCandidatePaths":other_paths,"attempts":attempts,"rows":rows,"limitations":["Stored evidence only; no raw source HTML verification or new requests.","Coverage audit only, no model fitting, performance estimate, or independent evaluation."]}
    out.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+"\n")
    print("JRA_COVERAGE",json.dumps({k:v for k,v in result.items() if k!="rows"},ensure_ascii=False))
if __name__=="__main__":main()
