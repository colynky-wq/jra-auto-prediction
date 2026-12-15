"""Read-only research diagnostics. No selection, model fitting, or promotion."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import subprocess

VERSION = "auto-research-engine-v1-20261216"
PROTOCOL = "aligned-portfolio-confirmation-v1-20261102"

def need(ok, message):
    if not ok:
        raise ValueError(message)

def number(x):
    return type(x) in (int, float) and math.isfinite(x)

def ratio(a, b):
    return a / b if b else None

def summarize(rows):
    stake = sum(r["totalStakeYen"] for r in rows)
    pay = sum(r["returnYen"] for r in rows)
    largest = sorted((r["returnYen"] for r in rows), reverse=True)
    return {"races": len(rows), "stakeYen": stake, "returnYen": pay,
            "roi": ratio(pay, stake), "hitRaces": sum(r["hitAny"] for r in rows),
            "roiWithoutLargestPayout": ratio(pay-sum(largest[:1]), stake),
            "roiWithoutLargestTwoPayouts": ratio(pay-sum(largest[:2]), stake)}

def calibration(tickets):
    bins = []
    for lo, hi in [(0,5),(5,10),(10,20),(20,30),(30,50),(50,100.001)]:
        group = [t for t in tickets if lo <= t["probabilityPct"] < hi]
        p = sum(t["probabilityPct"]/100 for t in group)
        hit = sum(t["hit"] for t in group)
        bins.append({"lowerPct":lo,"upperPct":min(100,hi),"n":len(group),
                     "expectedHits":p,"observedHits":hit,
                     "meanProbability":ratio(p,len(group)),
                     "observedRate":ratio(hit,len(group))})
    return {"tickets":len(tickets), "expectedHits":sum(t["probabilityPct"]/100 for t in tickets),
            "observedHits":sum(t["hit"] for t in tickets), "bins":bins}

def valid_ticket(t):
    return (number(t.get("probabilityPct")) and 0 <= t["probabilityPct"] <= 100
            and type(t.get("hit")) is bool
            and type(t.get("unitYen")) is int and t["unitYen"] > 0
            and type(t.get("payoutYen")) is int and t["payoutYen"] >= 0
            and (t["payoutYen"] > 0) == t["hit"])

def analyze(a, daily):
    need(a["projectionState"] == "verified" and a["aligned"]["countsAreCurrent"] is True,
         "unverified audit")
    need(a["protocolVersion"] == PROTOCOL, "protocol mismatch")
    need(a["formalRecommendationsEnabled"] is False and a["autoBetEnabled"] is False,
         "unexpected production flags")
    need(daily["source"]["generatedAtJST"] == a["generatedAtJST"], "daily audit timestamp mismatch")
    need(daily["researchOnly"] is True and daily["automaticBettingEnabled"] is False,
         "daily report is not research only")
    datetime.fromisoformat(a["generatedAtJST"])
    rows = a["races"]
    ids = [(r["raceDate"],r["raceID"]) for r in rows]
    need(len(set(ids)) == len(ids) == a["aligned"]["racesObserved"], "race count or duplicate")
    need(sum(r["resultState"]=="matched" for r in rows)==a["aligned"]["matchedResultRaces"],
         "matched count mismatch")
    settled = [r for r in rows if r["settled"] and r["resultState"]=="matched" and r["totalStakeYen"]>0]
    for r in settled:
        need(type(r["hitAny"]) is bool and all(valid_ticket(t) for t in r["legs"]), "invalid settlement")
        need(sum(t["unitYen"] for t in r["legs"])==r["totalStakeYen"] and
             sum(t["payoutYen"] for t in r["legs"])==r["returnYen"] and
             any(t["hit"] for t in r["legs"])==r["hitAny"], "settlement does not reconcile")
    summary = summarize(settled)
    reported = a["aligned"]["overall"]
    for k, other in [("races","settledSelectedRaces"),("stakeYen","stakeYen"),
                     ("returnYen","returnYen"),("hitRaces","hitAnyRaces")]:
        need(summary[k]==reported[other], "audit total mismatch: "+k)
    by_date = defaultdict(list)
    by_plan = defaultdict(list)
    for r in settled:
        by_date[r["raceDate"]].append(r)
        by_plan[r["planType"]].append(r)
    wide = [t for r in rows if r["resultState"]=="matched" and r["referenceSettled"]
            for t in r["commonWideReference"]]
    need(all(valid_ticket(t) and t["betType"]=="wide" for t in wide), "invalid reference ticket")
    issues = Counter(i["code"] for i in a["quality"]["issues"])
    blocked = (bool(issues) or a["quality"]["status"]!="ok" or daily["diagnosticsCurrent"] is not True
               or a["betaDecision"]["eligibleForResearchBeta"] is not True)
    # Explicitly separate exploratory matched-subset descriptions from fixed hypotheses.
    # Do not recreate H1-H4 on incomplete cohorts.
    return {"version":VERSION, "researchOnly":True, "formalPredictionAIChanged":False,
            "autoBetEnabled":False,"promotionApproved":False,
            "sourceAuditJST":a["generatedAtJST"], "protocolVersion":PROTOCOL,
            "status":"blocked_for_confirmation" if blocked else "review_only",
            "fixedHypothesesStatus":daily["status"],
            "fixedHypothesesSource":"research/AlignedDailyResearch.json",
            "qualityIssues":dict(issues), "betaDecision":a["betaDecision"],
            "matchedSubsetDescriptiveOnly":True, "observedRaces":len(rows),
            "matchedRaces":a["aligned"]["matchedResultRaces"],
            "portfolio":summary, "byDate":{k:summarize(v) for k,v in sorted(by_date.items())},
            "byPlan":{k:summarize(v) for k,v in sorted(by_plan.items())},
            "wideReferenceCalibration":calibration(wide),
            "limitations":["Not a fresh raw archive audit; trusts verified projection and reconciles totals.",
                           "No missing/held records are reconstructed or scored as losses.",
                           "Conditional subgroup summaries are descriptive; not independent confirmations.",
                           "No parameter fitting, new ticket selection, automatic promotion, or betting."]}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--root",type=Path,default=Path("."))
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    root=args.root.resolve()
    output=args.output.resolve()
    need(not output.is_relative_to(root), "output must be outside the checkout")
    need(not output.exists(), "output already exists")
    head=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
    files=["AlignedPortfolioReview.json","research/AlignedDailyResearch.json"]
    inputs={}
    hashes={}
    for path in files:
        # Read Git objects, never mutable working tree files.
        data=subprocess.check_output(["git","-C",str(root),"show",head+":"+path])
        hashes[path]=hashlib.sha256(data).hexdigest()
        inputs[path]=json.loads(data)
    result=analyze(inputs[files[0]],inputs[files[1]])
    result.update(sourceCommit=head, inputSHA256=hashes)
    output.mkdir(parents=True)
    (output/"report.json").write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    s=result["portfolio"]
    (output/"summary.md").write_text(
        "# KeibaAI read-only research engine\n\n"
        +f"- Commit: {head}\n- Audit: {result['sourceAuditJST']}\n"
        +f"- Status: {result['status']}\n- Matched: {result['matchedRaces']}\n"
        +f"- Quality issues: {sum(result['qualityIssues'].values())}\n"
        +f"- Descriptive settled subset: {s['races']} races, stake {s['stakeYen']}, payout {s['returnYen']}\n"
        +"- Fixed H1-H4 remain owned by AlignedDailyResearch; no approval or betting.\n",encoding="utf-8")
    print(json.dumps({"status":result["status"],"matched":result["matchedRaces"]}))

if __name__=="__main__":
    main()
