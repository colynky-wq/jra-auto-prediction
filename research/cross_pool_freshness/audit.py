"""Read-only forensic audit of recorded timestamps and cross-source win odds."""
import collections, itertools, json, math, statistics, subprocess, sys
from pathlib import Path
SNAPSHOT="c3984c40a6f512155e02e69747b7b6c44e4a9096"
def need(ok,msg):
    if not ok: raise ValueError(msg)
def stats(xs):
    return {"n":len(xs),"min":min(xs),"median":statistics.median(xs),"max":max(xs),"mean":statistics.mean(xs)} if xs else {"n":0}
def differences(a,b):
    need(set(a)==set(b) and len(a)>=3,"win roster mismatch")
    need(all(math.isfinite(v) and v>=1 for v in [*a.values(),*b.values()]),"bad win prices")
    return {"horses":len(a),"equal":sum(a[k]==b[k] for k in a),"medianAbsLogRatio":statistics.median(abs(math.log(a[k]/b[k])) for k in a),"allEqual":a==b}
def selftest():
    x=differences({1:2,2:4,3:5},{1:2,2:8,3:5})
    need(x["equal"]==2 and not x["allEqual"],"difference test")
    try:differences({1:2,2:3,3:4},{1:2,2:3,4:5})
    except ValueError:pass
    else:raise AssertionError("invalid roster accepted")
    print("CROSS_POOL_SELF_TEST_OK")
def main():
    selftest()
    root=Path(sys.argv[1]).resolve();out=Path(sys.argv[2]).resolve()
    need(not out.is_relative_to(root) and not out.exists(),"new external output required")
    need(subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()==SNAPSHOT,"snapshot mismatch")
    subprocess.run(["git","-C",str(root),"diff","--quiet","HEAD","--"],check=True)
    sys.path[:0]=[str(root/"production"),str(root/"research/auto_engine")]
    from formal_portfolio_capture import load,stamp,digest,window
    from auto_research_engine import analyze
    import all_bet_forward,triple_forward
    audit=json.loads((root/"AlignedPortfolioReview.json").read_text())
    analyze(audit,json.loads((root/"research/AlignedDailyResearch.json").read_text()))
    tracked=set(subprocess.check_output(["git","-C",str(root),"ls-tree","-r","--name-only",SNAPSHOT],text=True).splitlines())
    rows=[];excluded=[]
    for r in audit["races"]:
        if r["resultState"]!="matched":continue
        day,rid=r["raceDate"],r["raceID"];folder=f"reports/{day.replace('-','')}"
        try:
            pp=f"{folder}/portfolio_live10/{rid}.json"
            need(pp in tracked,"untracked bundle")
            b=load(root,day,rid);p=b["prediction"];ns=[h["number"] for h in p["horses"]]
            need(b["fingerprint"]==r["inputFingerprint"] and all(x in tracked for x in b["sources"]),"audit source mismatch")
            need(p["captureQuality"]=="formal_10min" and p["predictionTiming"]=="live_10min","not formal")
            post=stamp(day+"T"+p["startTime"]+":00")
            window(day,p["startTime"],p["capturedAtJST"])
            w=all_bet_forward.validate(json.loads((root/f"{folder}/all_bet_v1/win/{rid}.json").read_text()))
            t=triple_forward.validate(json.loads((root/f"{folder}/triple_v1/trio/{rid}.json").read_text()))
            q=json.loads((root/f"{folder}/wide_odds_live10/{rid}.json").read_text())
            need(w["betType"]=="win" and t["betType"]=="trio" and digest(w["prediction"])==digest(p)==digest(t["prediction"]),"prediction mismatch")
            need(w["status"]==t["status"]=="ready","unavailable pool")
            need(all(q[k]==p[k] for k in ("raceID","raceDate","startTime")) and q["apiType"]==5 and q["apiStatus"]=="middle" and q["frozenAtFirstSuccessfulCapture"] is True,"wide identity")
            pairs=[tuple(sorted((int(z["number1"]),int(z["number2"])))) for z in q["pairs"]]
            need(len(pairs)==len(set(pairs)) and set(pairs)==set(itertools.combinations(sorted(ns),2)),"wide coverage")
            need(all(type(z[k]) in (int,float) and math.isfinite(z[k]) for z in q["pairs"] for k in ("oddsLow","oddsHigh")) and all(1<=z["oddsLow"]<=z["oddsHigh"] for z in q["pairs"]),"wide price")
            times={}
            for name,obj in (("win",w),("wide",q),("trio",t)):
                rec=window(day,p["startTime"],obj["capturedAtJST"] if name=="wide" else obj["receivedAtJST"])
                src=stamp(obj["officialDatetime"])
                need(src.date().isoformat()==day and src<=rec<=stamp(b["recordedAtJST"]),"bad source sequence")
                times[name]={"providerTimestamp":src.isoformat(),"minutesBeforePost":(post-src).total_seconds()/60,"ageAtReceipt":(rec-src).total_seconds()/60}
            row={"date":day,"raceID":rid,"poolTimes":times,"sameProviderTimestamp":len({x["providerTimestamp"] for x in times.values()})==1}
            fr=p.get("winOddsFreshness")
            if fr:
                try:
                    need(fr["sourceProvider"]=="jra_official_web" and fr["sourceRaceID"]==rid and fr["sourceRaceDateJST"]==day.replace("-",""),"JRA identity")
                    js=stamp(fr["sourceUpdatedAtJST"]);jr=stamp(fr["receivedAtJST"]);capture=stamp(p["capturedAtJST"])
                    need(js<=jr<=capture<post and js.date().isoformat()==day,"JRA sequence")
                    need(fr["freshnessStatus"]=="verified_within_30m" and fr["publicationFreshnessStatus"]=="verified_within_30m" and (capture-js).total_seconds()<=1800,"JRA freshness flag")
                    a={int(k):v["low"] for k,v in w["odds"].items()}
                    z={h["number"]:h["odds"] for h in p["horses"]}
                    row["jraComparison"]={**differences(a,z),"minutesBeforePost":(post-js).total_seconds()/60,"providerLagVsJRA":(js-stamp(w["officialDatetime"])).total_seconds()/60}
                except (ValueError,KeyError,TypeError) as e:row["jraExclusion"]=str(e)
            rows.append(row)
        except (ValueError,KeyError,TypeError,OSError) as e:excluded.append({"raceID":rid,"reason":str(e)})
    need(len(rows)+len(excluded)==audit["aligned"]["matchedResultRaces"],"cohort mismatch")
    j=[x["jraComparison"] for x in rows if "jraComparison" in x]
    summary={"sourceCommit":SNAPSHOT,"auditQualityIssues":len(audit["quality"]["issues"]),"matched":len(rows)+len(excluded),"validAllPools":len(rows),"excluded":len(excluded),"days":len({x["date"] for x in rows}),"sameProviderTimestamp":sum(x["sameProviderTimestamp"] for x in rows),"pools":{name:{"prePostMinutes":stats([x["poolTimes"][name]["minutesBeforePost"] for x in rows]),"ageAtReceipt":stats([x["poolTimes"][name]["ageAtReceipt"] for x in rows]),"within30minBeforePost":sum(x["poolTimes"][name]["minutesBeforePost"]<=30 for x in rows)} for name in ("win","wide","trio")},"jraComparison":{"races":len(j),"missingOrInvalid":len(rows)-len(j),"horses":sum(x["horses"] for x in j),"equalHorsePrices":sum(x["equal"] for x in j),"allEqualRaces":sum(x["allEqual"] for x in j),"providerLagMinutes":stats([x["providerLagVsJRA"] for x in j]),"jraPrePostMinutes":stats([x["minutesBeforePost"] for x in j]),"raceMedianAbsLogPriceRatio":stats([x["medianAbsLogRatio"] for x in j])},"limitations":["Frozen source hashes and embedded JRA freshness metadata only; original upstream page not independently re-fetched.","Price disagreement demonstrates differing observations, not definitive provider timestamp semantics or proof that wide/trio values were stale.","No clock adjustment, model fitting, market comparison, production changes, or independent evaluation."]}
    out.write_text(json.dumps({"summary":summary,"rows":rows,"excluded":excluded},ensure_ascii=False,indent=2,allow_nan=False)+"\n")
    print("CROSS_POOL_RESULT",json.dumps(summary,ensure_ascii=False))
    print("CROSS_POOL_EXCLUSIONS",json.dumps(dict(collections.Counter(x["reason"] for x in excluded)),ensure_ascii=False))
if __name__=="__main__":main()
