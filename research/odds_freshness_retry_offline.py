"""Offline historical freshness inventory and counterfactual retry timing.
No model, provider requests, frozen inputs or production output changes.
"""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
import json
from statistics import median
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"production"))
from odds_freshness_research import report, NETKEIBA

def aggregate(root):
    root=Path(root)
    days=sorted(p for p in (root/"reports").glob("[0-9]"*8) if p.is_dir())
    combined=defaultdict(list)
    by_day=[]
    unreadable=[]
    for day in days:
        data=report(root,day.name)
        unreadable.extend(data["unreadable"])
        rows=data["rows"]
        formal_ids={p.stem for p in (day/"portfolio_live10").glob("*.json")}
        counts=Counter((r["provider"],r["betType"],r["status"]) for r in rows)
        for r in rows:
            combined[(r["provider"],r["betType"])].append(r)
        net={r["raceID"] for r in rows if r["provider"]=="netkeiba_api"}
        if rows or formal_ids:
            by_day.append({"date":day.name,"formalFileCount":len(formal_ids),
                "netkeibaDistinctRaceIDs":len(net),
                "counts":[{"provider":p,"betType":b,"status":s,"count":n} for (p,b,s),n in sorted(counts.items())],
                "netkeibaFormalMissingByType":{b:len(formal_ids-{r["raceID"] for r in rows if r["provider"]=="netkeiba_api" and r["betType"]==b}) for b in NETKEIBA}})
    summary=[]
    for (p,b),rows in sorted(combined.items()):
        ages=[r["ageSeconds"] for r in rows if r["status"] in ("fresh","stale")]
        summary.append({"provider":p,"betType":b,"records":len(rows),
            "statusCounts":dict(Counter(r["status"] for r in rows)),
            "minAgeSeconds":min(ages) if ages else None,
            "medianAgeSeconds":median(ages) if ages else None,
            "maxAgeSeconds":max(ages) if ages else None})
    return {"researchOnly":True,"scope":"all existing date folders and current canonical eight-pool files; legacy formats not included; timestamps reported by provider, not independent verification; formal file presence is not audit eligibility",
            "dateDirectories":len(days),"daysWithEvidence":len(by_day),"summary":summary,"byDate":by_day,"unreadable":unreadable}

def timing():
    schedules={"fixed10":list(range(0,240,10)),
               "fixed20":list(range(0,240,20))+[230],
               "fixed30":list(range(0,240,30))+[230],
               "adaptive":[0,10,30,60,90,120,150,180,210,230]}
    result=[]
    for name,slots in schedules.items():
        scenarios=[]
        for duration in (3,8,20):
            starts=[t for t in slots if t+duration<=240]
            # Counterfactual: source recovers once at a uniformly sampled second
            # and stays fresh, each request takes fixed duration; no concurrency.
            starts=[t for i,t in enumerate(starts) if i==0 or t>=starts[i-1]+duration] if duration<=10 else [t for t in starts if t==0 or t>=duration]
            actual=[]
            for t in starts:
                if not actual or t>=actual[-1]+duration: actual.append(t)
            success=[]; calls=[]; delay=[]
            for recovered in range(240):
                hits=[t for t in actual if t>=recovered]
                if hits:
                    success.append(1); calls.append(actual.index(hits[0])+1); delay.append(hits[0]-recovered+duration)
                else:
                    success.append(0); calls.append(len(actual))
            scenarios.append({"requestDurationSeconds":duration,"persistentOutageAttempts":len(actual),
                "uniformRecoverySuccessFraction":sum(success)/240,"meanAttempts":sum(calls)/240,
                "meanRecoveryToReceiptSeconds":sum(delay)/len(delay) if delay else None})
        result.append({"policy":name,"plannedSeconds":slots,"scenarios":scenarios})
    return {"formalWindowSeconds":240,"assumptions":"hypothetical single race, persistent recovery, no network, no historical recovery path or concurrency modeled; not observed capture probability","policies":result}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--root",type=Path,default=ROOT)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    value={"freshness":aggregate(a.root),"retry":timing()}
    a.output.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False))
    print("FRESHNESS_TOTAL",json.dumps({k:v for k,v in value["freshness"].items() if k!="byDate"},ensure_ascii=False))
    for day in value["freshness"]["byDate"]:
        print("FRESHNESS_DAY",json.dumps(day,ensure_ascii=False))
    print("RETRY_SCENARIOS",json.dumps(value["retry"],ensure_ascii=False))
