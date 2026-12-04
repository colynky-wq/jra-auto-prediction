"""Exploratory frozen T10 top3 residual analysis, never a model/selection rule."""
import argparse,json,sys,math,re
from collections import defaultdict,Counter
from pathlib import Path
from statistics import mean
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"production"))
import formal_portfolio_capture as cap
from inspect_frozen_win_probabilities import official_podium,paired_race_uncertainty
from odds_freshness_research import classify

def require(ok,reason):
    if not ok:raise ValueError(reason)

def validprob(x):
    require(type(x) in (float,int) and math.isfinite(x) and 0<=x<=100,"invalid probability")
    return x/100

def group_stats(rs):
    races=defaultdict(list)
    for r in rs:races[r["raceID"]].append(r)
    ds=[mean((r["ai"]-r["y"])**2-(r["market"]-r["y"])**2 for r in x) for x in races.values()]
    n=len(rs)
    return {"horses":n,"races":len(races),"days":len({r["date"] for r in rs}),"hits":sum(r["y"] for r in rs),
        "meanMarket":mean(r["market"] for r in rs),"meanAI":mean(r["ai"] for r in rs),
        "observed":mean(r["y"] for r in rs),
        "marketBrier":mean(mean((r["market"]-r["y"])**2 for r in x) for x in races.values()),
        "aiBrier":mean(mean((r["ai"]-r["y"])**2 for r in x) for x in races.values()),
        "pairedAIminusMarket":paired_race_uncertainty(ds)}

def run(root):
    root=Path(root)
    a=json.loads((root/"AlignedPortfolioReview.json").read_text())
    require(a.get("projectionState")=="verified" and a["aligned"]["countsAreCurrent"] is True and a.get("cohortLockRecoveryRequired") is not True,"audit gate")
    require(a.get("version")=="aligned-portfolio-review-v1" and a.get("inputPolicy")=="formal-portfolio-inputs-v1" and a.get("startDate")=="2026-11-03" and a["quality"]["fullInputEvidenceRequired"] is True,"audit contract")
    require(len(a["races"])==a["aligned"]["racesObserved"],"audit size")
    exclude={(r["raceDate"],r["raceID"]) for r in a["quality"]["resultExclusions"]}
    rows=[];sources=Counter();skips=[];seen=set()
    for r in a["races"]:
        day,rid=r["raceDate"],r["raceID"]
        require((day,rid) not in seen,"duplicate race");seen.add((day,rid))
        if r["resultState"]!="matched" or (day,rid) in exclude:continue
        b=cap.load(root,day,rid);p=b["prediction"]
        require(b["fingerprint"]==r["inputFingerprint"] and p["predictionTiming"]=="live_10min" and p["captureQuality"]=="formal_10min","formal source mismatch")
        h=p["horses"];nums=[x["number"] for x in h]
        require(len(nums)==len(set(nums)) and len(nums)>=3,"invalid roster")
        podium=official_podium(r["actualFinish"],nums,3,rid)
        if podium is None:skips.append(rid);continue
        e=p.get("winOddsFreshness") or {}
        fresh=(e.get("sourceProvider")=="jra_official_web" and e.get("sourceRaceID")==rid and e.get("sourceRaceDateJST")==day.replace("-","") and e.get("freshnessStatus")=="verified_within_30m" and e.get("publicationFreshnessStatus")=="verified_within_30m" and classify(e.get("sourceUpdatedAtJST"),e.get("receivedAtJST"))["status"]=="fresh")
        source="verifiedJRA" if fresh else "otherOrUnverified";sources[source]+=1
        c=p["course"];m=re.search(r"(\d{3,4})m",c);dist=int(m[1]) if m else 0
        surface="turf" if c.startswith("芝") else "dirt" if c.startswith("ダ") else "unknown"
        name=p["raceName"];cls="maiden" if "未勝利" in name else "debut" if "新馬" in name else "other"
        for x in h:
            if x["odds"]<10:continue
            ai=validprob(x["aiTop3Probability"]);mk=validprob(x["marketTop3Probability"])
            edge=ai-mk
            rows.append({"raceID":rid,"date":day,"source":source,"y":int(x["number"] in podium),"ai":ai,"market":mk,
                "odds":x["odds"],"oddsBand":"10to20" if x["odds"]<20 else "20to50" if x["odds"]<50 else "50plus",
                "edge":"up" if edge>0 else "down" if edge<0 else "equal",
                "marketBand":"0to5" if mk<.05 else "5to10" if mk<.1 else "10to20" if mk<.2 else "20plus",
                "surface":surface,"distance":"short" if 0<dist<=1400 else "middle" if dist<=2000 and dist>0 else "long" if dist>2000 else "unknown",
                "class":cls,"field":"upTo12" if len(h)<=12 else "13plus",
                "chaos":"1to2" if r["chaosLevel"]<=2 else "3to5"})
    groups=defaultdict(list);match=defaultdict(list)
    for x in rows:
        for src in ("allSources",x["source"]):
            groups[src,"overall","all"].append(x)
            for dim in ("oddsBand","edge","surface","distance","class","field","chaos"):
                groups[src,dim,x[dim]].append(x)
            groups[src,"oddsByEdge",x["oddsBand"]+":"+x["edge"]].append(x)
            match[src,x["raceID"],x["marketBand"]].append(x)
    contrasts=defaultdict(list)
    for (src,rid,band),xs in match.items():
        up=[r for r in xs if r["edge"]=="up"];down=[r for r in xs if r["edge"]=="down"]
        if up and down:
            contrasts[src].append({"raceID":rid,"band":band,"date":xs[0]["date"],"up":len(up),"down":len(down),
                "upHits":sum(r["y"] for r in up),"downHits":sum(r["y"] for r in down),
                "residualContrast":mean(r["y"]-r["market"] for r in up)-mean(r["y"]-r["market"] for r in down)})
    matched={}
    for src,cs in contrasts.items():
        by=defaultdict(list)
        for x in cs:by[x["raceID"]].append(x["residualContrast"])
        vals=[mean(x) for x in by.values()]
        matched[src]={"strata":len(cs),"races":len(by),"days":len({x["date"] for x in cs}),"upHorses":sum(x["up"] for x in cs),"downHorses":sum(x["down"] for x in cs),"upHits":sum(x["upHits"] for x in cs),"downHits":sum(x["downHits"] for x in cs),"meanResidualContrast":mean(vals),"uncertainty":paired_race_uncertainty(vals)}
    return {"researchOnly":True,"scope":"exploratory groups of odds>=10 in audited frozen T10 records; provider strata are not causal; no multiple-comparison correction or holdout confirmation; no model selection",
      "auditDate":a["generatedAtJST"],"qualityIssues":len(a["quality"]["issues"]),"sources":dict(sources),"podiumMissing":skips,
      "summary":[{"source":k[0],"dimension":k[1],"group":k[2],**group_stats(v)} for k,v in sorted(groups.items())],"withinRaceMarketBandContrast":matched}
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--root",type=Path,default=ROOT);p.add_argument("--output",type=Path,required=True);x=p.parse_args()
    d=run(x.root);x.output.write_text(json.dumps(d,ensure_ascii=False,indent=2,allow_nan=False))
    print("LONGSHOT_RESIDUAL_RESEARCH",json.dumps(d,ensure_ascii=False,allow_nan=False))
