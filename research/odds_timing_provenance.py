"""Read-only retrospective clock provenance, not evidence of early availability."""
from collections import Counter,defaultdict
from pathlib import Path
from statistics import median
import argparse
import base64
import json

from odds_observation_quality import assess,stamp

def bucket(minutes):
    if minutes is None:return "unavailable"
    if minutes<0:return "after_post_or_invalid"
    if minutes<20:return "under_20"
    if minutes<30:return "20_to_under_30"
    if minutes<40:return "30_to_under_40"
    if minutes<60:return "40_to_under_60"
    if minutes<120:return "60_to_under_120"
    return "120_or_more"

def clock_row(entry):
    meta=entry["metadata"]
    raw=base64.b64decode(entry["originalBytesBase64"],validate=True)
    if assess(meta["sourcePath"],raw)!=meta:
        raise ValueError("ledger metadata does not match original")
    usable_source_clock=meta["freshnessStatus"] in {"fresh","stale_at_receipt","stale_at_record"}
    post=stamp(meta["scheduledPostJST"])
    receipt=stamp(meta["receivedAtReported"]) if meta["timingStatus"]=="pre_post" else None
    source=stamp(meta["sourceUpdatedAtReported"]) if usable_source_clock else None
    return {"raceDate":meta["raceDate"],"raceID":meta["raceID"],"betType":meta["betType"],
            "sourceUpdatedAtReported":meta["sourceUpdatedAtReported"] if source else None,
            "recordedStage":meta["stage"],"rawSha256":meta["rawSha256"],
            "sourceReportedMinutesBeforePost":(post-source).total_seconds()/60 if source else None,
            "receiptMinutesBeforePost":(post-receipt).total_seconds()/60 if receipt else None,
            "sourceReportedAgeAtReceiptMinutes":(receipt-source).total_seconds()/60 if source and receipt else None,
            "earlyAvailabilityProven":False,"formalEligibilityDetermined":False}

def summarize(rows):
    def stats(field,selected):
        values=[x[field] for x in selected if x[field] is not None]
        return {"count":len(values),"missingOrUnusable":len(selected)-len(values),
                "min":min(values) if values else None,
                "median":median(values) if values else None,
                "max":max(values) if values else None,
                "bins":dict(Counter(bucket(x[field]) for x in selected))}
    groups={}
    for name,selected in (("all_pools",rows),("win_only",[x for x in rows if x["betType"]=="win"])):
        groups[name]={"records":len(selected),
            "sourceLead":stats("sourceReportedMinutesBeforePost",selected),
            "receiptLead":stats("receiptMinutesBeforePost",selected),
            "reportedAgeAtReceipt":stats("sourceReportedAgeAtReceiptMinutes",selected),
            "recordedStages":dict(Counter(x["recordedStage"] for x in selected))}
    race_times=defaultdict(set)
    for x in rows:
        if x["sourceUpdatedAtReported"] is not None:
            race_times[(x["raceDate"],x["raceID"])].add(x["sourceUpdatedAtReported"])
    return {"schemaVersion":1,"mode":"read_only_reported_clock_provenance",
            "sourceRequestsMade":0,"productionChanged":False,
            "formalEligibilityDetermined":False,"earlyAvailabilityProven":False,
            "groups":groups,
            "racesWithSourceClock":len(race_times),
            "distinctSourceTimestampCountsPerRace":dict(Counter(len(s) for s in race_times.values())),
            "limitations":["source timestamp label is not independently verified",
                           "receipt timestamp is the actual preserved acquisition clock",
                           "a record obtained at T10 cannot establish availability at T30 or T60",
                           "no forecast accuracy or early-source availability established",
                           "one race's multiple pools are not independent races"]}

def audit(root):
    rows=[];seen=set()
    for path in sorted(Path(root).rglob("*.json")):
        row=clock_row(json.loads(path.read_bytes()))
        if path.stem!=row["rawSha256"]:
            raise ValueError("ledger filename hash mismatch")
        key=(row["raceDate"],row["raceID"],row["betType"])
        if key in seen:raise ValueError("multiple versions of same observation: quarantine before audit")
        seen.add(key);rows.append(row)
    if not rows:raise ValueError("no verified ledger rows")
    return summarize(rows)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--ledger",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    args=p.parse_args()
    result=audit(args.ledger)
    args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
