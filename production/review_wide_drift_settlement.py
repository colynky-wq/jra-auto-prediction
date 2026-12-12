"""Settle the 12 December price comparison against individually sourced results."""
import argparse
from datetime import datetime
import hashlib
from itertools import combinations
import json
from pathlib import Path

import numpy as np

from jra_wide_pilot import CAPTURE_NAME, validate_capture
from research_wide_two_price import official, frozen_models, capture


def review(root, later, evidence, cards):
    day = "2026-12-12"
    result = {}
    for row in evidence:
        rid = row["raceID"]
        if rid in result or row["url"] != "https://race.sp.netkeiba.com/?pid=race_result&race_id="+rid:
            raise ValueError("unexpected result identity")
        result[rid] = row
    if len(cards) != 16 or {r["raceID"] for r in cards} != set(result) or len(result) != 16:
        raise ValueError("incomplete morning panel")
    policies = ("rank", "low", "conservative", "official")
    metrics = {key: [] for key in policies}
    details = []
    errors = []
    for plan in cards:
        rid = plan["raceID"]
        receipt = result[rid]
        source = validate_capture(json.loads((root/"reports"/"20261212"/"jra_wide_pilot"/rid/CAPTURE_NAME).read_text()), day)
        race = source["prediction"]
        if source["fingerprint"] != plan["fingerprint"] or rid != race["raceID"]:
            raise ValueError("morning input changed")
        roster = {str(h["number"]):h["name"] for h in race["horses"]}
        if hashlib.sha256(json.dumps(roster, ensure_ascii=False, sort_keys=True, separators=(",",":")).encode()).hexdigest() != receipt["rosterSha256"]:
            raise ValueError("result roster differs")
        podium = receipt["podium"]
        # A tie for third pays both third-place horses with first or second.
        valid = {tuple(sorted((a,b))) for (pa,a),(pb,b) in combinations(podium,2) if not pa==pb==3}
        paid = {(a,b):v for a,b,v in receipt["pairs"]}
        if (sorted(rank for rank,_ in podium) not in ([1,2,3],[1,2,3,3])
                or set(paid) != valid or len(paid) != len(receipt["pairs"])
                or any(v<=0 or v%10 for v in paid.values())):
            raise ValueError("published Wide winners and podium disagree")
        rank = source["probabilityCards"]["coherentV2/pairRank"]["tickets"][:2]
        selected = {k:plan[k] for k in policies if k != "rank"}
        selected["rank"] = [[t["a"],t["b"]] for t in rank] if plan["qualified"] else []
        settled = {}
        for key, pairs in selected.items():
            if not pairs:
                continue
            if len(pairs)!=2 or len(set(map(tuple,pairs)))!=2:
                raise ValueError("two distinct tickets required")
            amounts = [paid.get(tuple(p),0) for p in pairs]
            metrics[key].append(sum(amounts))
            settled[key] = {"pairs":pairs,"paid":amounts}
        raw = json.loads((root/"reports"/"20261212"/"wide_odds_live10"/(rid+".json")).read_text())
        if raw["raceID"] != rid or raw["raceDate"] != day:
            raise ValueError("legacy source mismatch")
        tables = [{(p["number1"],p["number2"]):p["oddsLow"] for p in s["pairs"]}
                  for s in (raw,source["officialWide"])]
        if len(podium)==3:
            for pair,v in paid.items():
                errors.append([rid,v,100*tables[0][pair],100*tables[1][pair]])
        details.append(dict(raceID=rid,qualified=plan["qualified"],settled=settled))
    counts = {}
    for k, amounts in metrics.items():
        n=len(amounts)
        counts[k]=dict(races=n,hits=sum(x>0 for x in amounts),stake=200*n,paid=sum(amounts),
                       net=sum(amounts)-200*n,roiPct=sum(amounts)/(2*n) if n else None)
    x=np.array([r[1:] for r in errors],dtype=float)
    comparison={}
    for i,key in enumerate(("older","official"),1):
        comparison[key]=dict(meanAbsoluteYen=float(np.abs(x[:,i]-x[:,0]).mean()),
                             meanAbsoluteLogError=float(np.abs(np.log(x[:,i]/x[:,0])).mean()),
                             belowLower=int((x[:,0]+1e-7<x[:,i]).sum()))
    _, extra, missing = official(later,later,"20261212",frozen_models()["coherentV2"],datetime.now(capture.JST))
    remaining = [r for r in extra if r["raceID"] not in result]
    if {r["raceID"] for r in remaining} != {"202606050307","202607040306","202609050307"} or missing:
        raise ValueError("additional panel mismatch")
    return dict(policies=counts,prices=dict(pairs=len(errors),races=len(set(r[0] for r in errors)),metrics=comparison),
                additionalParticipation={r["raceID"]:r["entry"] for r in remaining},rows=details)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ("root","later","output"):
        parser.add_argument("--"+arg,type=Path,required=True)
    args=parser.parse_args()
    load=lambda name:json.loads((args.output/(name+".json")).read_text())
    summary=review(args.root,args.later,load("public_payments"),load("paired_sources"))
    (args.output/"public_settlement.json").write_text(json.dumps(summary,indent=2,allow_nan=False)+"\n")
    print(json.dumps({k:v for k,v in summary.items() if k!="rows"}))
