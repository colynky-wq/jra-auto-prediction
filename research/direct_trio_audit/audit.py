"""Research only: compare a direct frozen trio market with existing fixed forecasts."""
import argparse, collections, itertools, json, math, random, subprocess, sys
from pathlib import Path

SNAPSHOT = "c3984c40a6f512155e02e69747b7b6c44e4a9096"
FRESH_MINUTES = 30
SEED = 20261216
DRAWS = 2000
def need(ok, msg):
    if not ok:
        raise ValueError(msg)

def direct(odds, ns):
    expected = {tuple(t) for t in itertools.combinations(sorted(ns), 3)}
    need(len(ns) == len(set(ns)) and len(ns) >= 3, "invalid roster")
    need(all(isinstance(k,str) and len(k)==6 and k.isdigit() for k in odds), "invalid keys")
    raw = {tuple(int(k[i:i+2]) for i in (0,2,4)): v for k,v in odds.items()}
    need(set(raw)==expected and len(raw)==len(odds), "incomplete direct odds")
    need(all(type(x) in (int,float) and math.isfinite(x) and x>=1 for x in raw.values()), "invalid odds")
    w={k:1/v for k,v in raw.items()}
    s=math.fsum(w.values())
    return {k:v/s for k,v in w.items()}

def bootstrap(rows, name, metric):
    days=collections.defaultdict(list)
    for row in rows:
        days[row["date"]].append(row["metrics"][name][metric]-row["metrics"]["direct_market"][metric])
    blocks=[(math.fsum(days[d]),len(days[d])) for d in sorted(days)]
    if len(blocks)<2: return None
    rng=random.Random(SEED)
    draws=[]
    for _ in range(DRAWS):
        sample=rng.choices(blocks,k=len(blocks))
        draws.append(math.fsum(x[0] for x in sample)/sum(x[1] for x in sample))
    draws.sort()
    return [draws[int(.025*(DRAWS-1))],draws[int(.975*(DRAWS-1))]]

def summarize(rows):
    if not rows:return {"races":0,"days":0}
    names=sorted(rows[0]["metrics"])
    need(all(set(r["metrics"])==set(names) for r in rows),"unequal model cohort")
    out={}
    for name in names:
        item={}
        for metric in ("brier","binaryLogLoss"):
            vals=[r["metrics"][name][metric] for r in rows]
            delta=[v-r["metrics"]["direct_market"][metric] for v,r in zip(vals,rows)]
            item[metric]=math.fsum(vals)/len(vals)
            item[metric+"DeltaVsDirect"]=math.fsum(delta)/len(delta)
            item[metric+"ClusterCI95"]=bootstrap(rows,name,metric)
        item["top1Hit"]=math.fsum(r["metrics"][name]["top1Hit"] for r in rows)/len(rows)
        out[name]=item
    return {"races":len(rows),"days":len({r["date"] for r in rows}),"models":out}

def self_test():
    ns=[1,2,3,4]
    p=direct({"010203":2,"010204":4,"010304":4,"020304":8},ns)
    need(math.isclose(sum(p.values()),1),"mass")
    need(math.isclose(p[(1,2,3)],4/9),"inverse odds")
    for bad in [{"010203":2}, {"010203":2,"010204":4,"010304":4,"020304":0}]:
        try: direct(bad,ns)
        except ValueError: pass
        else: raise AssertionError("invalid table accepted")
    x=[{"date":"a","metrics":{"direct_market":{"brier":.2},"test":{"brier":.1}}},
       {"date":"b","metrics":{"direct_market":{"brier":.4},"test":{"brier":.3}}}]
    ci=bootstrap(x,"test","brier")
    need(all(math.isclose(v,-.1) for v in ci),"cluster bootstrap")
    print("DIRECT_TRIO_SELF_TEST_OK")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--root",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    self_test()
    root=a.root.resolve()
    out=a.output.resolve()
    need(not out.is_relative_to(root) and not out.exists(),"new external output required")
    head=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
    need(head==SNAPSHOT,"wrong input snapshot")
    subprocess.run(["git","-C",str(root),"diff","--quiet","HEAD","--"],check=True)
    sys.path[:0]=[str(root/"research/auto_engine"),str(root/"production")]
    from model_comparison_v2 import model_tables, shadow_tables, targets, metrics
    from formal_portfolio_capture import load, window, stamp, digest
    from auto_research_engine import analyze
    import triple_forward
    audit=json.loads((root/"AlignedPortfolioReview.json").read_text())
    daily=json.loads((root/"research/AlignedDailyResearch.json").read_text())
    analyze(audit,daily)
    tracked=set(subprocess.check_output(["git","-C",str(root),"ls-tree","-r","--name-only",head],text=True).splitlines())
    counts=collections.Counter(); ages=[]; rows=[]; shadow_groups=collections.defaultdict(list); excluded=[]; shadow_excluded=[]
    for r in audit["races"]:
        if r["resultState"]!="matched":continue
        counts["matched"]+=1
        day,rid=r["raceDate"],r["raceID"]; folder=f"reports/{day.replace('-','')}"
        path=f"{folder}/portfolio_live10/{rid}.json"
        try:
            need(path in tracked,"untracked portfolio")
            b=load(root,day,rid)
            need(b["fingerprint"]==r["inputFingerprint"],"audit fingerprint mismatch")
            need(all(x in tracked for x in b["sources"]),"untracked source")
            pred=b["prediction"]
            need(pred["captureQuality"]=="formal_10min" and pred["predictionTiming"]=="live_10min","not formal")
            window(day,pred["startTime"],pred["capturedAtJST"])
            tpath=f"{folder}/triple_v1/trio/{rid}.json"
            need(tpath in b["sources"],"trio source not bound")
            t=triple_forward.validate(json.loads((root/tpath).read_text()))
            need(t["betType"]=="trio" and digest(t["prediction"])==digest(pred),"prediction mismatch")
            for k in ("predictionAvailableAtJST","requestStartedAtJST","receivedAtJST","recordedAtJST"):
                need(window(day,pred["startTime"],t[k])<=stamp(b["recordedAtJST"]),"future source")
            if t["status"]!="ready":
                counts["odds_unavailable"]+=1; continue
            ns=[h["number"] for h in pred["horses"]]
            direct_table=direct(t["odds"],ns)
            official=stamp(t["officialDatetime"])
            post=stamp(day+"T"+pred["startTime"]+":00")
            age=(post-official).total_seconds()/60
            need(0<=age and official<=stamp(t["receivedAtJST"]),"invalid source age")
            counts["ready_valid"]+=1
            ages.append(age)
            if age>FRESH_MINUTES:
                counts["stale"]+=1;continue
            truth=targets(r["actualFinish"],ns)["trio"]
            tables=model_tables(pred)
            m={"direct_market":metrics(direct_table,truth),
               "pl_win_market":metrics(tables["market"]["trio"],truth),
               "formal_ai":metrics(tables["formal_ai"]["trio"],truth)}
            row={"date":day,"raceID":rid,"sourceAgeMinutes":age,"metrics":m}
            rows.append(row);counts["fresh_compared"]+=1
            try:
                sp=f"{folder}/ticket_shadow_v1/prediction/{rid}.json"
                need(sp in tracked,"untracked shadow")
                identity, st=shadow_tables(json.loads((root/sp).read_text()),pred)
                shadow_groups[identity].append({**row,"metrics":{**m,"frozen_coherent":metrics(st["trio"],truth)}})
            except (ValueError,KeyError,TypeError,OSError) as e:
                shadow_excluded.append({"raceID":rid,"reason":str(e)})
        except (ValueError,KeyError,TypeError,OSError) as e:
            counts["invalid"]+=1; excluded.append({"raceID":rid,"reason":str(e)})
    need(counts["matched"]==audit["aligned"]["matchedResultRaces"],"cohort mismatch")
    result={"sourceCommit":head,"sourceAuditJST":audit["generatedAtJST"],"qualityIssues":len(audit["quality"]["issues"]),
        "researchOnly":True,"independentValidation":False,"freshnessMinutesBeforePost":FRESH_MINUTES,
        "counts":dict(counts),"sourceAgeMinutes":{"min":min(ages),"max":max(ages),"median":sorted(ages)[len(ages)//2]} if ages else None,
        "primary":summarize(rows),"shadowCohorts":{k:summarize(v) for k,v in sorted(shadow_groups.items())},
        "excluded":excluded,"shadowExcluded":shadow_excluded,"rows":rows,
        "limitations":["Previously explored cohort; not independent evidence.","Direct market is normalized inverse decimal odds, not ground truth.",
            "Source age from provider metadata; no independent feed verification.","No fitting, selection, recommendations or ROI. Day-cluster percentile interval descriptive with few days.",
            "Audit result labels inherited, quality issues unresolved."]}
    out.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+"\n")
    print("DIRECT_TRIO_RESULT",json.dumps({k:v for k,v in result.items() if k not in ("rows","excluded","shadowExcluded")},ensure_ascii=False))
    print("DIRECT_TRIO_EXCLUSIONS",json.dumps(dict(collections.Counter(x["reason"] for x in excluded)),ensure_ascii=False))
if __name__=="__main__":main()
