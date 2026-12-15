"""Exploratory historical probability coverage audit; no live ticket selection."""
from collections import defaultdict
from itertools import combinations
from pathlib import Path
import argparse, json, math, statistics, subprocess
from datetime import datetime
from model_comparison_v2 import load, stamp, window, digest, need, targets, distributions, shadow_tables, normalize
from auto_research_engine import analyze
from triple_forward import validate

VERSION="trio-concentration-audit-v1-20261216"

def read(path):
    return json.loads(path.read_text(encoding="utf-8"))

def key(t):
    return "".join(f"{n:02}" for n in t)

def quantiles(values):
    values=sorted(values)
    if not values: return None
    def q(p):
        i=(len(values)-1)*p
        a,b=math.floor(i),math.ceil(i)
        return values[a]+(values[b]-values[a])*(i-a)
    return [q(.25),q(.5),q(.75)]

def mean(x): return statistics.fmean(x) if x else None

def coverage(table,truth,k):
    ranked=sorted(table,key=lambda t:(-table[t],t))
    subset=ranked[:k]
    return sum(table[t] for t in subset), int(truth in subset),len(subset)

def summarize(rows):
    n=len(rows)
    if not n: return {"n":0}
    models=("market_win_pl","formal_ai_pl","market_trio_direct","frozen_coherent")
    score={}
    for m in models:
        rr=[r["model"][m] for r in rows]
        if any(x is None for x in rr):
            continue
        score[m]={"logloss":mean([x["loss"] for x in rr]),"brier":mean([x["brier"] for x in rr]),
                  "top1Coverage":mean([x["top1"] for x in rr]),"top3Coverage":mean([x["top3"] for x in rr]),
                  "top3PredictedMass":mean([x["mass3"] for x in rr])}
    diagnostics={}
    for k in (1,3,5,"variable15cap5"):
        entries=[r["coverage"][str(k)] for r in rows]
        stake=100*sum(x[2] for x in entries)
        payouts=[r["payout"]*x[1] for r,x in zip(rows,entries)]
        total=sum(payouts)
        big=sorted(payouts,reverse=True)
        diagnostics[str(k)]={"meanCount":mean([x[2] for x in entries]),
                             "meanPredictedCoverage":mean([x[0] for x in entries]),
                             "observedCoverage":mean([x[1] for x in entries]),
                             "retrospectivePaperStakeYen":stake,"retrospectivePaperPayoutYen":total,
                             "retrospectivePaperROI":total/stake if stake else None,
                             "retrospectivePaperROIWithoutLargestPayout":(total-sum(big[:1]))/stake if stake else None,
                             "retrospectivePaperROIWithoutLargestTwoPayouts":(total-sum(big[:2]))/stake if stake else None}
    return {"n":n,"days":len({r["day"] for r in rows}),"models":score,
            "winningQuoteQuartiles":quantiles([r["winningQuote"] for r in rows]),
            "winningPayoutYenQuartiles":quantiles([r["payout"] for r in rows]),
            "allOutcomeQuoteMedianQuartiles":quantiles([r["medianQuote"] for r in rows]),
            "marketTop3MassMean":mean([r["marketMass3"] for r in rows]),
            "effectiveOutcomesMedian":statistics.median(r["effectiveOutcomes"] for r in rows),
            "coherentMinusDirectLogloss":mean([r["model"]["frozen_coherent"]["loss"]-r["model"]["market_trio_direct"]["loss"] for r in rows]),
            "coverageDiagnostics":diagnostics}

def run(root):
    audit=read(root/"AlignedPortfolioReview.json")
    daily=read(root/"research/AlignedDailyResearch.json")
    analyze(audit,daily)
    rows=[]; exclusions=[]
    for r in audit["races"]:
        if r["resultState"]!="matched": continue
        day,rid=r["raceDate"],r["raceID"]
        folder=root/"reports"/day.replace("-","")
        try:
            b=load(root,day,rid); need(b["fingerprint"]==r["inputFingerprint"],"audit binding")
            p=b["prediction"]; ns=[h["number"] for h in p["horses"]]
            truth=next(iter(targets(r["actualFinish"],ns)["trio"]))
            t=validate(read(folder/"triple_v1"/"trio"/(rid+".json")))
            need(t["status"]=="ready" and t["prediction"]==p,"quote prediction mismatch")
            window(day,p["startTime"],t["recordedAtJST"])
            payout=read(folder/"triple_payouts_v1"/"trio"/(rid+".json"))
            finger=payout.pop("fingerprint")
            need(digest(payout)==finger and payout["recordFingerprint"]==t["recordFingerprint"],"payout binding")
            need(stamp(day+"T"+p["startTime"])<=stamp(payout["retrievedAtJST"]),"payout before race")
            need(set(payout["payouts"])=={key(truth)},"payout result mismatch")
            pay=payout["payouts"][key(truth)]
            need(type(pay) is int and pay>0,"invalid payout")
            odds={x:float(t["odds"][key(x)]) for x in combinations(sorted(ns),3)}
            need(all(math.isfinite(v) and v>=1 for v in odds.values()),"bad odds")
            inv={x:1/v for x,v in odds.items()}
            direct={x:v/sum(inv.values()) for x,v in inv.items()}
            identity, st=shadow_tables(read(folder/"ticket_shadow_v1"/"prediction"/(rid+".json")),p)
            tables={"market_win_pl":distributions({h["number"]:h["marketProbability"] for h in p["horses"]})["trio"],
                    "formal_ai_pl":distributions({h["number"]:h["aiProbability"] for h in p["horses"]})["trio"],
                    "market_trio_direct":direct,"frozen_coherent":st["trio"]}
            scores={}
            for m,tab in tables.items():
                need(set(tab)==set(odds),"distribution keys mismatch")
                mass3,top3,_=coverage(tab,truth,3)
                scores[m]={"loss":-math.log(max(tab[truth],1e-15)),
                           "brier":mean([(v-(k==truth))**2 for k,v in tab.items()]),
                           "top1":coverage(tab,truth,1)[1],"top3":top3,"mass3":mass3}
            mass=coverage(direct,truth,3)[0]
            # A predeclared illustrative coverage-set diagnostic, not a betting strategy.
            coh=st["trio"]
            cv={str(k):coverage(coh,truth,k) for k in (1,3,5)}
            k=next((k for k in range(1,6) if coverage(coh,truth,k)[0]>=.15),5)
            cv["variable15cap5"]=coverage(coh,truth,k)
            rows.append({"day":day,"id":rid,"chaos":r["chaosLevel"],"shadowIdentity":identity,
                         "marketMass3":mass,"effectiveOutcomes":math.exp(-sum(v*math.log(v) for v in direct.values())),
                         "winningQuote":odds[truth],"payout":pay,"medianQuote":statistics.median(odds.values()),
                         "model":scores,"coverage":cv})
        except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as e:
            exclusions.append({"day":day,"id":rid,"reason":str(e)})
    need(len(rows)+len(exclusions)==audit["aligned"]["matchedResultRaces"],"cohort count mismatch")
    need(bool(rows),"no verified joined rows")
    need(len({r["shadowIdentity"] for r in rows})==1,"multiple shadow versions; separate cohorts required")
    groups={str(c):summarize([r for r in rows if r["chaos"]==c]) for c in range(1,6)}
    bands={"low_lt10pct":summarize([r for r in rows if r["marketMass3"]<.10]),
           "mid_10to20pct":summarize([r for r in rows if .10<=r["marketMass3"]<.20]),
           "high_ge20pct":summarize([r for r in rows if r["marketMass3"]>=.20])}
    return {"version":VERSION,"status":"exploratory_historical_only","researchOnly":True,
            "autoBetEnabled":False,"promotionApproved":False,"auditJST":audit["generatedAtJST"],
            "sourceCommit":subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip(),
            "auditQualityIssues":len(audit["quality"]["issues"]),"overall":summarize(rows),
            "byChaos":groups,"byMarketConcentration":bands,"exclusions":exclusions,
            "limits":["Quote probabilities normalized from reciprocal odds, not calibrated true probabilities.",
                      "Coverage-set comparison uses previously observed races; not independently preregistered.",
                      "Retrospective paper settlement only, equal nominal unit per outcome; total stakes differ. No live selection, recommendations or tuning.",
                      "Fixed 15% target and cap 5 are illustrative diagnostics, not optimal settings.",
                      "Historical audit issues remain; retrospective paper ROI is not proof of profitability."]}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    root=Path(__file__).resolve().parents[2]
    need(not a.output.resolve().is_relative_to(root) and not a.output.exists(),"external new output only")
    subprocess.run(["git","-C",str(root),"diff","--quiet","HEAD","--"],check=True)
    result=run(root)
    a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+"\n")
    print("TRIO_AUDIT_RESULT "+json.dumps(result,ensure_ascii=False,allow_nan=False))

if __name__=="__main__": main()
