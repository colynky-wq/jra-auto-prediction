"""Read-only source-specific KeibaAI health evidence; no provider requests.

Parse saved job log lines and pinned report extracts. A result-side success
or lack of a logged refusal never proves pre-race access restoration.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
import argparse
import hashlib
import json
import re

JST=timezone(timedelta(hours=9))
RID=r"\d{12}"
RETRY=re.compile(rf"RESILIENT_TRIGGER_RETRY ({RID}) (FORMAL|LATE_RECOVERY) WinOddsFreshnessError: win_odds_source_stale_over_30m$")
REFUSAL=re.compile(rf"(JRA_ACCESS_RESTRICTED_STOP|JRA_WIN_ODDS_FALLBACK_ACCESS_RESTRICTED) ({RID}) (?:JRA(?:Entry)?AccessRestricted )?(jra_[a-z0-9_]+)$")
SUCCESS=re.compile(rf"RESILIENT_TRIGGER_SUCCESS ({RID}) (FORMAL|LATE_RECOVERY)$")
INCOMPLETE=re.compile(r"LIVE_SESSION_INCOMPLETE pending=(\d+) missed=(\d+)$")


def job_evidence(job, day):
    counts=Counter(); retry_races=set(); refusals=[]; successes=[]; incomplete=[]
    seen=set()
    for line in job["lines"]:
        try:
            clock, message=line.split(" ",1)
            at=datetime.fromisoformat(clock.replace("Z","+00:00"))
            if at.utcoffset() is None or at.astimezone(JST).date().isoformat()!=day:
                continue
        except (ValueError,TypeError):
            continue
        if line in seen:
            continue
        seen.add(line)
        now=at.astimezone(JST).isoformat()
        if match:=RETRY.fullmatch(message):
            rid,phase=match.groups()
            counts["stale_retry_log_events"]+=1
            counts["stale_retry_formal" if phase=="FORMAL" else "stale_retry_late"]+=1
            retry_races.add(rid)
        elif match:=REFUSAL.fullmatch(message):
            marker,rid,reason=match.groups()
            refusals.append({"atJST":now,"marker":marker,"raceID":rid,"reason":reason})
        elif match:=SUCCESS.fullmatch(message):
            rid,phase=match.groups()
            successes.append({"atJST":now,"raceID":rid,"phase":phase})
        elif message.startswith("JRA_ACCESS_RESTRICTED_PRIOR_SAME_DAY"):
            counts["prior_refusal_stop_log_events"]+=1
        elif message.startswith("LIVE_WORKER_READY "):
            counts["worker_ready_log_events"]+=1
        elif match:=INCOMPLETE.fullmatch(message):
            incomplete.append({"pending":int(match[1]),"missed":int(match[2])})
    return {"jobID":job["jobID"],"runID":job["runID"],"counts":dict(counts),
            "staleRetryRaceIDs":sorted(retry_races),"refusalLogEvidence":refusals,
            "successfulCaptureLogEvidence":successes,"incompleteSessionEvidence":incomplete}


def _ids(rows, day):
    ids=[x["raceID"] for x in rows if x["raceDate"]==day]
    if len(ids)!=len(set(ids)) or any(not re.fullmatch(RID,x) for x in ids):
        raise ValueError("invalid or duplicate race IDs")
    return set(ids)


def audit(sources, jobs):
    day=sources["day"]
    result_ids=_ids(sources["result"],day)
    scheduled=_ids(sources["schedule"],day)
    pace_ids=_ids(sources["pace"],day)
    formal_missing=set(sources["formalMissingIDs"])
    if not formal_missing<=scheduled:
        raise ValueError("formal missing records outside schedule")
    if len({j["jobID"] for j in jobs})!=len(jobs):
        raise ValueError("duplicate job identity")
    evidence=[job_evidence(j,day) for j in jobs]
    total=Counter(); retry_races=set(); refusals=[]; success=[]
    for j in evidence:
        total.update(j["counts"]);retry_races.update(j["staleRetryRaceIDs"])
        refusals.extend(j["refusalLogEvidence"])
        success.extend(j["successfulCaptureLogEvidence"])
    marker=sources.get("refusalMarker")
    marker_scope=("none_in_supplied_snapshot" if not marker else "invalid_marker")
    if marker and marker.get("raceDate")==day and re.fullmatch(RID,str(marker.get("raceID"))) and isinstance(marker.get("reason"),str):
        reason=marker["reason"]
        if reason.startswith(("jra_navigation_","jra_entry_")):
            marker_scope="mandatory_entry_navigation"
        elif reason.startswith("jra_odds_"):
            marker_scope="optional_odds_endpoint"
        else:
            marker_scope="unknown"
    if refusals or marker_scope in {"mandatory_entry_navigation","optional_odds_endpoint"}:
        state="refusal_observed_not_resolved"
    elif total["prior_refusal_stop_log_events"]:
        state="prior_refusal_stop_observed_not_resolved"
    else:
        state="no_refusal_in_supplied_evidence_access_unverified"
    pace_counts=Counter(x["recordingState"] for x in sources["pace"] if x["raceDate"]==day)
    p_stale={x["raceID"] for x in sources["pace"] if x["raceDate"]==day and
             any("30分" in issue and "オッズ" in issue for issue in x.get("issues",[]))}
    result_sources=Counter(x["resultCollectionSource"] for x in sources["result"] if x["raceDate"]==day)
    official_laps=sum(bool(x.get("raceLapValidated")) and x.get("raceLapSource")=="JRA official race-level sectionals"
                      for x in sources["result"] if x["raceDate"]==day)
    return {"schemaVersion":1,"mode":"read_only_source_specific_health",
            "day":day,"sourceCommit":sources["sourceCommit"],"sourceBlobSHAs":sources["blobSHAs"],
            "sourceRequestsMade":0,"productionChanged":False,"accessStatus":state,
            "accessRestorationDemonstrated":False,"refusalMarkerScope":marker_scope,
            "persistedRefusalMarker":marker,"refusalLogEvidence":refusals,
            "logSummary":{"jobCount":len(jobs),"counts":dict(total),
                          "distinctStaleRetryRaces":len(retry_races),
                          "distinctStaleRetryRaceIDs":sorted(retry_races),
                          "successfulCaptureLogEvidence":success,"jobs":evidence},
            "schedule":{"retainedFlatRaceCount":len(scheduled),
                        "paceRosterMatchesSchedule":pace_ids==scheduled},
            "paceProjection":{"asOfJST":sources["paceAsOf"],"counts":dict(pace_counts),
                              "racesWithStaleAttemptIssue":len(p_stale)},
            "formalProjection":{"asOfJST":sources["alignedAsOf"],
                                "missingCount":len(formal_missing),
                                "allRetainedScheduleRacesMarkedMissing":formal_missing==scheduled},
            "resultProjection":{"resultRaceCount":len(result_ids),
                                "retainedFlatRacesWithResults":len(result_ids&scheduled),
                                "extraResultRacesOutsideRetainedFlatSchedule":len(result_ids-scheduled),
                                "collectionSourceCounts":dict(result_sources),
                                "validatedOfficialRaceLapCount":official_laps},
            "limitations":["selected retained jobs and pinned projections only",
                           "stale retry log events are not network request counts",
                           "two refusal log messages may describe one event",
                           "result-side availability does not demonstrate pre-race availability",
                           "no new provider request, no access-restoration claim, no formal promotion"]}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--sources",type=Path,required=True)
    p.add_argument("--jobs",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    args=p.parse_args()
    s=args.sources.read_bytes();j=args.jobs.read_bytes()
    report=audit(json.loads(s),json.loads(j))
    report["inputExtractSHA256"]={"sources":hashlib.sha256(s).hexdigest(),
                                  "selectedJobLines":hashlib.sha256(j).hexdigest()}
    args.out.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps({k:report[k] for k in ("accessStatus","refusalMarkerScope","paceProjection","formalProjection","resultProjection")},ensure_ascii=False,indent=2))
    print("job_counts",report["logSummary"]["counts"])


if __name__=="__main__":
    main()
