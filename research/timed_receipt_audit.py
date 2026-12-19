"""Read-only audit joining a verified first-observed schedule and timed receipts.

Planning feasibility and actual evidence are intentionally separate. An
empty snapshot is never evidence of deployment, a provider failure, or a
successful capture. This tool performs no source requests or formal promotion.
"""
from collections import Counter
from datetime import datetime, timedelta
import argparse
import json
from pathlib import Path

from timed_schedule_preflight import (
    continuous_opportunity, due_bounds, protected, schedule_from_fixture,
)
from timed_odds_observation import (
    DIRECTORY, MAX_BYTES, POOLS, STAGES, aware, parse_stamp, relpath, validate_record,
)

PILOT_STATES = {"enabled", "disabled", "unknown"}


def _record(root, rel, day):
    path = root / rel
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES * 2:
        raise ValueError("invalid or oversized record file")
    return validate_record(rel, path.read_bytes(), day)


def _exists(path):
    return path.exists() or path.is_symlink()


def _planning_state(post, stage, observed, rows):
    low, high = due_bounds(post, stage)
    if observed > high:
        return "first_schedule_observed_after_request_window"
    if not continuous_opportunity(rows, max(observed, low), high):
        return "entire_available_window_protected_under_first_schedule"
    return "theoretical_opportunity_under_first_schedule"


def _evidence(root, day, rid, stage, pool, post, observed, rows, as_of):
    claim_rel = relpath(day, rid, stage, pool, "claim")
    receipt_rel = relpath(day, rid, stage, pool, "receipt")
    c_exists, r_exists = (_exists(root / claim_rel), _exists(root / receipt_rel))
    base = {"claimPresentInSnapshot": c_exists, "receiptPresentInSnapshot": r_exists,
            "recordStatus": "absent_in_snapshot", "sourceTransportStatus": None,
            "sourceFreshnessStatus": None, "sourceIdentityStatus": None,
            "coverageStatus": None, "timingStatus": None,
            "claimFingerprint": None, "receiptFingerprint": None,
            "claimedAtJST": None, "receivedAtJST": None,
            "guardConflictUnderFirstSchedule": None, "claimBeforeFirstSchedule": None}
    if not c_exists and not r_exists:
        return base
    try:
        c = _record(root, claim_rel, day) if c_exists else None
        r = _record(root, receipt_rel, day) if r_exists else None
    except (ValueError, KeyError, TypeError, AttributeError, OSError, OverflowError):
        base["recordStatus"] = "invalid_record"
        return base
    if c is None:
        base["recordStatus"] = "receipt_without_claim"
        return base
    claimed = parse_stamp(c["claimedAtJST"])
    if claimed > as_of or (r is not None and parse_stamp(r["receivedAtJST"]) > as_of):
        # A later snapshot cannot be treated as proof of an earlier status.
        base["recordStatus"] = "evidence_after_audit_cutoff"
        return base
    base["claimFingerprint"] = c["recordFingerprint"]
    base["claimedAtJST"] = claimed.isoformat()
    base["claimBeforeFirstSchedule"] = claimed < observed
    if r is None:
        base["recordStatus"] = "claim_without_receipt"
        return base
    if r["claim"] != c:
        base["recordStatus"] = "claim_receipt_mismatch"
        return base
    base["receiptFingerprint"] = r["recordFingerprint"]
    base["receivedAtJST"] = r["receivedAtJST"]
    base["sourceTransportStatus"] = r["transportStatus"]
    q = r["quality"]
    base.update(sourceFreshnessStatus=q["freshnessStatus"],
                sourceIdentityStatus=q["sourceIdentityStatus"],
                coverageStatus=q["coverageStatus"], timingStatus=q["timingStatus"])
    if parse_stamp(c["scheduledPostJST"]) != post:
        # May reflect a real rescheduling. Do not override the frozen time.
        base["recordStatus"] = "schedule_differs_from_first_observation"
        return base
    started = r["requestStartedAtJST"]
    base["guardConflictUnderFirstSchedule"] = (protected(rows, claimed) or
        (started is not None and protected(rows, parse_stamp(started))))
    if base["claimBeforeFirstSchedule"] or base["guardConflictUnderFirstSchedule"]:
        base["recordStatus"] = "hold_first_schedule_consistency"
    else:
        base["recordStatus"] = "structurally_valid_receipt"
    return base


def audit(root, fixture, as_of, *, pilot_state="unknown", pools=("win",), snapshot_label="local_snapshot"):
    if pilot_state not in PILOT_STATES:
        raise ValueError("invalid pilot state")
    if not pools or len(pools) != len(set(pools)) or any(p not in POOLS for p in pools):
        raise ValueError("invalid pool scope")
    root=Path(root)
    if not root.is_dir():
        raise ValueError("snapshot root must be an existing directory")
    observed, rows = schedule_from_fixture(fixture)
    as_of = aware(as_of)
    if observed > as_of:
        raise ValueError("first schedule not observed by audit cutoff")
    day = fixture["day"]
    expected = []
    known = set()
    stages = {}
    for stage in STAGES:
        stages[stage] = {k: Counter() for k in ("planning", "record", "absentDisposition", "transport", "freshness")}
        for post,rid in rows:
            window_start, request_end = due_bounds(post,stage)
            window_end = post-timedelta(minutes=STAGES[stage]-2)
            window = ("not_yet_open" if as_of<window_start else
                      "open" if as_of<=window_end else "elapsed")
            plan = _planning_state(post,stage,observed,rows)
            for pool in pools:
                for kind in ("claim","receipt"):
                    known.add(relpath(day,rid,stage,pool,kind))
                ev = _evidence(root,day,rid,stage,pool,post,observed,rows,as_of)
                disposition = None
                if ev["recordStatus"] == "absent_in_snapshot":
                    if pilot_state == "disabled":
                        disposition = "not_expected_pilot_disabled"
                    elif pilot_state == "unknown":
                        disposition = "pilot_state_unknown"
                    elif window != "elapsed":
                        disposition = "not_due_or_window_open"
                    elif plan != "theoretical_opportunity_under_first_schedule":
                        disposition = "planning_constraint_consistent_with_absence"
                    else:
                        disposition = "unexplained_absence_in_supplied_snapshot"
                stages[stage]["planning"][plan]+=1
                stages[stage]["record"][ev["recordStatus"]]+=1
                if disposition is not None:
                    stages[stage]["absentDisposition"][disposition]+=1
                # Source outcomes on structurally valid receipts only.
                if ev["recordStatus"] == "structurally_valid_receipt":
                    stages[stage]["transport"][ev["sourceTransportStatus"]]+=1
                    stages[stage]["freshness"][ev["sourceFreshnessStatus"]]+=1
                expected.append({"raceID":rid,"stage":stage,"betType":pool,
                                 "scheduledPostJST":post.isoformat(),"windowState":window,
                                 "windowStartJST":window_start.isoformat(),
                                 "lastSafeRequestJST":request_end.isoformat(),
                                 "planningStatus":plan,"absentDisposition":disposition,
                                 "pilotStatusConflict":pilot_state=="disabled" and
                                     (ev["claimPresentInSnapshot"] or ev["receiptPresentInSnapshot"]),
                                 **ev})
    # A preceding refusal or an unresolved claim is a stop-signal in
    # the existing candidate, but a snapshot alone cannot prove the live
    # monitor saw it. Keep this separate from the window opportunity.
    signals=[]
    for e in expected:
        if e["recordStatus"] == "structurally_valid_receipt" and e["sourceTransportStatus"] == "provider_access_refused":
            signals.append({"raceID":e["raceID"],"stage":e["stage"],"betType":e["betType"],
                            "kind":"provider_refusal","atJST":e["receivedAtJST"]})
        elif e["recordStatus"] == "claim_without_receipt":
            signals.append({"raceID":e["raceID"],"stage":e["stage"],"betType":e["betType"],
                            "kind":"claim_without_receipt_in_snapshot","atJST":e["claimedAtJST"]})
    for e in expected:
        previous=[v for v in signals if parse_stamp(v["atJST"])<parse_stamp(e["windowStartJST"])]
        e["priorStopEvidence"]=sorted(previous,key=lambda v:v["atJST"])
        if previous and e["absentDisposition"] == "unexplained_absence_in_supplied_snapshot":
            # Evidence is consistent with a stop, never an asserted cause.
            counts=stages[e["stage"]]["absentDisposition"]
            counts[e["absentDisposition"]]-=1
            if not counts[e["absentDisposition"]]:
                del counts[e["absentDisposition"]]
            e["absentDisposition"]="prior_stop_evidence_consistent_with_absence"
            counts[e["absentDisposition"]]+=1
    prefix=root/"reports"/day/DIRECTORY
    extra=sorted(p.relative_to(root).as_posix() for p in prefix.rglob("*.json")
                 if p.relative_to(root).as_posix() not in known)
    # Explicitly separate possible out-of-roster/pool data; never silently
    # adopt an extra record into the expected schedule denominator.
    return {"schemaVersion":1,"mode":"read_only_timed_receipt_audit",
            "day":day,"asOfJST":as_of.isoformat(),"snapshotLabel":snapshot_label,
            "pilotStateProvided":pilot_state,"sourceScheduleBlobSha":fixture["blobSha"],
            "scheduleObservedAtJST":observed.isoformat(),"expectedSlots":len(expected),
            "pools":list(pools),"productionChanged":False,"sourceRequestsMade":0,
            "formalEligibilityDetermined":False,
            "counts":{s:{k:dict(v) for k,v in parts.items()} for s,parts in stages.items()},
            "pilotStatusConflictCount":sum(e["pilotStatusConflict"] for e in expected),
            "stopSignalsInSuppliedSnapshot":signals,
            "unregisteredJsonPaths":extra,
            "limitations":["first-observed schedule only; possible changes not reconciled",
                           "absence is limited to provided snapshot; no proof of no capture",
                           "planning feasibility or earlier stop evidence is not a demonstrated failure cause",
                           "fresh timestamp is not complete or verified source roster",
                           "pilot state supplied by caller, not inferred"],
            "records":expected}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--root",type=Path,required=True)
    p.add_argument("--fixtures",type=Path,required=True)
    p.add_argument("--day",required=True)
    p.add_argument("--as-of",required=True)
    p.add_argument("--pilot-state",choices=sorted(PILOT_STATES),default="unknown")
    p.add_argument("--snapshot-label",required=True)
    p.add_argument("--pool",action="append")
    p.add_argument("--out",type=Path,required=True)
    args=p.parse_args()
    fixtures=[x for x in json.loads(args.fixtures.read_text()) if x["day"]==args.day]
    if len(fixtures)!=1:
        raise ValueError("one matching schedule fixture required")
    result=audit(args.root,fixtures[0],datetime.fromisoformat(args.as_of),
                 pilot_state=args.pilot_state,pools=tuple(args.pool or ["win"]),
                 snapshot_label=args.snapshot_label)
    args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps(result["counts"],indent=2))


if __name__=="__main__":
    main()
