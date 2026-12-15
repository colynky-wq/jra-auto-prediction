"""Same-race probability comparisons; never select stakes, fit parameters or promote."""
from collections import Counter, defaultdict
from itertools import combinations, permutations
from pathlib import Path
import argparse
import hashlib
import json
import math
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "production"))
from formal_portfolio_capture import load, stamp, window, digest
from auto_research_engine import analyze, need

VERSION = "auto-research-engine-v2-20261216"
KINDS = ("win", "wide", "trio")
MODELS = ("market", "formal_ai", "blend25_ai", "blend50_ai")
COHERENT = "frozen_coherent"

def normalize(weights):
    need(len(weights) >= 3 and all(type(v) in (float,int) and math.isfinite(v) and v > 0 for v in weights.values()),
         "invalid positive weights")
    total = math.fsum(weights.values())
    return {k:v/total for k,v in weights.items()}

def distributions(weights):
    w = normalize(weights)
    ns = sorted(w)
    trio = {t:0.0 for t in combinations(ns,3)}
    for a,b,c in permutations(ns,3):
        p = w[a]*w[b]/math.fsum(w[k] for k in ns if k!=a)*w[c]/math.fsum(w[k] for k in ns if k not in (a,b))
        trio[tuple(sorted((a,b,c)))] += p
    wide = {t:0.0 for t in combinations(ns,2)}
    for triple,p in trio.items():
        for pair in combinations(triple,2):
            wide[pair] += p
    return {"win":{(n,):p for n,p in w.items()},"wide":wide,"trio":trio}

def validate_tables(tables, ns):
    for kind,k,mass in (("win",1,1),("wide",2,3),("trio",3,1)):
        t=tables[kind]
        need(set(t)==set(combinations(sorted(ns),k)), "outcome coverage mismatch: "+kind)
        need(all(type(p) in (int,float) and math.isfinite(p) and 0<=p<=1+1e-10 for p in t.values()), "bad probability")
        need(math.isclose(math.fsum(t.values()),mass,abs_tol=1e-8), "probability mass mismatch: "+kind)
    for pair,p in tables["wide"].items():
        need(math.isclose(p,math.fsum(v for t,v in tables["trio"].items() if set(pair)<=set(t)),abs_tol=1e-8),
             "wide/trio joint inconsistency")

def targets(finish,ns):
    need(set(int(n) for n in finish)==set(ns) and len(finish)==len(ns), "result roster mismatch")
    ordered=[]
    for pos in (1,2,3):
        matched=[int(n) for n,v in finish.items() if type(v) is int and v==pos]
        need(len(matched)==1, "podium unavailable or dead heat")
        ordered.append(matched[0])
    return {"win":{(ordered[0],)},"wide":set(combinations(sorted(ordered),2)),
            "trio":{tuple(sorted(ordered))}}

def metrics(table, truth):
    ranked=sorted(table, key=lambda k:(-table[k],k))
    def log_loss(p,y):
        p=min(1-1e-15,max(1e-15,p))
        return -math.log(p) if y else -math.log1p(-p)
    return {"brier":math.fsum((p-(k in truth))**2 for k,p in table.items())/len(table),
            "binaryLogLoss":math.fsum(log_loss(p,k in truth) for k,p in table.items())/len(table),
            "top1Hit":int(ranked[0] in truth),
            "top3Hit":int(bool(set(ranked[:3])&truth)),
            "outcomes":len(table)}

def model_tables(prediction):
    hs=prediction["horses"]
    ns=[h["number"] for h in hs]
    need(all(type(n) is int and 1<=n<=18 for n in ns) and len(ns)==len(set(ns)), "invalid roster")
    ai=normalize({h["number"]:h["aiProbability"] for h in hs})
    market=normalize({h["number"]:h["marketProbability"] for h in hs})
    weights={"market":market,"formal_ai":ai}
    for label,w in (("blend25_ai",.25),("blend50_ai",.50)):
        weights[label]={n:w*ai[n]+(1-w)*market[n] for n in ns}
    out={k:distributions(v) for k,v in weights.items()}
    for t in out.values(): validate_tables(t,ns)
    return out

def shadow_tables(record,prediction):
    v=dict(record)
    finger=v.pop("recordFingerprint",None)
    need(finger==digest(v) and v["schemaVersion"]==1 and v["version"]=="ticket-shadow-forward-v1-20261031",
         "shadow fingerprint/version mismatch")
    need(v["mode"]=="prospective_shadow_only" and v["recommendationEnabled"] is False and
         v["autoBetEnabled"] is False and v["selectedBets"]==0 and v["stakes"] is None, "shadow safety mismatch")
    f=v["formalPrediction"]
    for k in ("raceID","raceDate","startTime","predictionTiming","captureQuality"):
        need(f[k]==prediction[k],"shadow formal identity mismatch: "+k)
    ns=[h["number"] for h in prediction["horses"]]
    need(f["horseNumbers"]==ns and stamp(f["capturedAtJST"])==stamp(prediction["capturedAtJST"]),"shadow capture mismatch")
    need(stamp(v["recordedAtJST"])>=stamp(f["capturedAtJST"]), "shadow recorded before capture")
    window(f["raceDate"],f["startTime"],v["recordedAtJST"])
    rows=v["horseMarginals"]
    need([r["number"] for r in rows]==ns,"shadow roster mismatch")
    need(all(type(r["win"]) in (int,float) and 0<r["win"]<=r["top2"]<=r["top3"]<=1+1e-10 and
             abs(r["win"]-float(h["aiProbability"])/100)<=0.000011
             for r,h in zip(rows,prediction["horses"])), "shadow full precision mismatch")
    need(all(math.isclose(math.fsum(r[k] for r in rows),mass,abs_tol=1e-7)
             for k,mass in (("win",1),("top2",2),("top3",3),("fittedRankingWeight",1))),"shadow marginal mass mismatch")
    # The coherent model's win probability is the first-place marginal of its joint ranking model.
    t={"win":{(r["number"],):r["fittedRankingWeight"] for r in rows}}
    for kind,k in (("wide",2),("trio",3)):
        raw=v["ticketProbabilities"][kind]
        need(all(len(s)==2*k and s.isdigit() for s in raw),"bad shadow ticket key")
        t[kind]={tuple(int(s[i:i+2]) for i in range(0,len(s),2)):p for s,p in raw.items()}
    validate_tables(t,ns)
    # Group by exact model/runtime identity; never pool changed model versions.
    identity=digest(v["models"])
    return identity,t

def race_metrics(models,truth):
    return {kind:{m:metrics(t[kind],truth[kind]) for m,t in models.items()} for kind in KINDS}

def summarize(rows,models):
    n=len(rows)
    out={}
    for kind in KINDS:
        result={}
        for name in models:
            rr=[r["metrics"][kind][name] for r in rows]
            base=[r["metrics"][kind]["market"] for r in rows]
            delta=[r["brier"]-b["brier"] for r,b in zip(rr,base)]
            days=sorted({r["date"] for r in rows})
            daily=[]
            for day in days:
                dd=[x for x,r in zip(delta,rows) if r["date"]==day]
                daily.append({"date":day,"races":len(dd),"meanBrierDeltaVsMarket":math.fsum(dd)/len(dd)})
            result[name]={"races":n,"days":len(days),
                          **{k:(math.fsum(r[k] for r in rr)/n if n else None)
                             for k in ("brier","binaryLogLoss","top1Hit","top3Hit")},
                          "meanBrierDeltaVsMarket":math.fsum(delta)/n if n else None,
                          "betterRacesVsMarket":sum(d < -1e-15 for d in delta),
                          "worseRacesVsMarket":sum(d > 1e-15 for d in delta),
                          "dailyPairedBrier":daily}
        out[kind]=result
    return out

def compare(root,audit,tracked):
    primary=[]; shadows=defaultdict(list); exclusions=[]; shadow_exclusions=[]
    def track(path):
        need(path in tracked,"input not tracked by source commit: "+path)
    for r in audit["races"]:
        day,rid=r["raceDate"],r["raceID"]
        if r["resultState"]!="matched":
            exclusions.append({"date":day,"id":rid,"reason":r["resultState"]})
            continue
        folder=f"reports/{day.replace('-','')}"
        path=f"{folder}/portfolio_live10/{rid}.json"
        # Fail closed if the audit's matched source cannot be revalidated.
        track(path)
        bundle=load(root,day,rid)
        for p in bundle["sources"]: track(p)
        need(bundle["fingerprint"]==r["inputFingerprint"], "audit/bundle fingerprint mismatch")
        pred=bundle["prediction"]
        need(pred["predictionTiming"]=="live_10min" and pred["captureQuality"]=="formal_10min","not a formal capture")
        window(day,pred["startTime"],pred["capturedAtJST"])
        tables=model_tables(pred)
        truth=targets(r["actualFinish"],[h["number"] for h in pred["horses"]])
        row={"date":day,"id":rid,"metrics":race_metrics(tables,truth)}
        primary.append(row)
        sp=f"{folder}/ticket_shadow_v1/prediction/{rid}.json"
        if sp not in tracked:
            shadow_exclusions.append({"date":day,"id":rid,"reason":"not_recorded"})
            continue
        try:
            identity, st=shadow_tables(json.loads((root/sp).read_text(encoding="utf-8")),pred)
        except (ValueError,KeyError,TypeError,OSError) as e:
            shadow_exclusions.append({"date":day,"id":rid,"reason":str(e)})
            continue
        shadows[identity].append({"date":day,"id":rid,"metrics":race_metrics({**tables,COHERENT:st},truth)})
    need(len(primary)==audit["aligned"]["matchedResultRaces"],"matched cohort mismatch")
    return {"version":VERSION,"researchOnly":True,"promotionApproved":False,"autoBetEnabled":False,
            "sourceAuditJST":audit["generatedAtJST"],"qualityIssues":len(audit["quality"]["issues"]),
            "status":"quality_limited_descriptive_only" if audit["quality"]["issues"] else "descriptive_only",
            "primary":{"evidence":"retrospective_probability_comparison_on_original_formal_capture",
                       "races":len(primary),"models":list(MODELS),"byBetType":summarize(primary,MODELS),
                       "raceRows":primary},
            "shadowCohorts":{identity:{"evidence":"frozen_coherent_vs_recalculated_comparators_same_capture",
                           "races":len(rows),"models":[*MODELS,COHERENT],
                           "byBetType":summarize(rows,(*MODELS,COHERENT)),"raceRows":rows}
                           for identity,rows in sorted(shadows.items())},
            "excludedUnmatched":exclusions,"excludedShadow":shadow_exclusions,
            "limitations":["Probability metrics only. No retrospective ROI, stake rule or ticket recommendation.",
                           "Compare models within the same bet type and cohort only.",
                           "Market is a normalized single-win market converted via PL, not direct Wide/Trio odds.",
                           "Fixed 25/50 blends are not independently frozen candidate predictions in this report.",
                           "No model selection on evaluation races; existing H1-H4 and forward gates unchanged.",
                           "Existing audit projection supplies matched outcomes; this is not a new official result audit."]}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--root",type=Path,default=Path("."))
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    root=args.root.resolve()
    output=args.output.resolve()
    need(not output.is_relative_to(root) and output.is_dir(),"output must be existing external directory")
    report=output/"model_comparison_v2.json"
    summary=output/"model_comparison_v2.md"
    need(not report.exists() and not summary.exists(),"output already exists")
    head=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
    subprocess.run(["git","-C",str(root),"diff","--quiet","HEAD","--"],check=True)
    tracked=set(subprocess.check_output(["git","-C",str(root),"ls-tree","-r","--name-only",head],text=True).splitlines())
    paths=["AlignedPortfolioReview.json","research/AlignedDailyResearch.json"]
    raw=[subprocess.check_output(["git","-C",str(root),"show",head+":"+path]) for path in paths]
    audit,daily=map(json.loads,raw)
    analyze(audit,daily)
    data=compare(root,audit,tracked)
    data.update(sourceCommit=head,inputSHA256={k:hashlib.sha256(b).hexdigest() for k,b in zip(paths,raw)})
    report.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    lines=["# KeibaAI v2 model comparison","",f"Commit: {head}",f"Audit: {data['sourceAuditJST']}",
           f"Status: {data['status']}; quality issues: {data['qualityIssues']}",
           "Probability metrics only; no promotion, no ROI.",""]
    for label,section in [("Primary",data["primary"]),*[(f"Frozen shadow {key[:12]}",v) for key,v in data["shadowCohorts"].items()]]:
        lines.extend([f"## {label}: {section['races']} races","",
                      "| Bet | Model | Brier | Binary log loss | Top1 coverage | Top3 coverage |",
                      "| --- | --- | ---: | ---: | ---: | ---: |"])
        for kind,models in section["byBetType"].items():
            for name,v in models.items():
                if v["races"]:
                    lines.append(f"| {kind} | {name} | {v['brier']:.8f} | {v['binaryLogLoss']:.8f} | {v['top1Hit']:.2%} | {v['top3Hit']:.2%} |")
        lines.append("")
    lines.append(f"Excluded unmatched: {len(data['excludedUnmatched'])}; excluded shadow: {len(data['excludedShadow'])}")
    summary.write_text("\n".join(lines)+"\n",encoding="utf-8")
    print("\n".join(lines))

if __name__=="__main__": main()
