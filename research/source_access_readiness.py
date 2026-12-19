"""Offline readiness assessment; no source access, jobs, orders or deployment.

Flags are operator declarations, not proof of license or successful access.
The only output is a research checklist and hypothetical stale-log thinning.
"""
from collections import Counter
from datetime import datetime
from pathlib import Path
import argparse
import base64
import gzip
import json

from jra_access_health import RETRY, JST

TRISTATE={True,False,None}
REQUIRED_DATA_LAB = (
    "authorized_for_intended_use","private_windows_runtime_verified",
    "owner_only_access_verified","retention_deletion_plan_verified",
    "approved_data_location_verified","source_validation_tool_passed",
)


def _flag(flags,name):
    value=flags.get(name)
    if value is not None and type(value) is not bool:
        raise ValueError("readiness flags must be true, false, or null")
    return value


def assess(flags, audit):
    """Fail closed on unverified source permission or runtime readiness.

    Even all positive declarations are not proof of real capture: an
    independent validation remains necessary. No real-source request is
    authorized by this function.
    """
    common={name:_flag(flags,name) for name in REQUIRED_DATA_LAB}
    windows_pc=_flag(flags,"owned_windows_pc")
    cloud_approved=_flag(flags,"private_domestic_windows_cloud_approved")
    owner_only=_flag(flags,"owner_only_access_verified")
    refusal=audit.get("accessStatus") in {"refusal_observed_not_resolved",
                                           "prior_refusal_stop_observed_not_resolved"}
    stale=audit.get("logSummary",{}).get("counts",{}).get("stale_retry_log_events",0)
    if type(stale) is not int or stale<0:
        raise ValueError("invalid stale event count")
    def lab_state(runtime):
        if runtime is False:
            return "runtime_unavailable_or_not_approved"
        if runtime is None:
            return "runtime_unknown"
        outstanding=[k for k,v in common.items() if v is not True]
        return "prerequisites_unverified" if outstanding else "declared_ready_for_separate_manual_validation"
    return {"schemaVersion":1,"mode":"read_only_source_readiness",
      "sourceAuditCommit":audit.get("sourceCommit"),
      "noSourceRequestsMade":True,"productionChanged":False,
      "formalEligibilityDetermined":False,"liveCollectionAuthorizedByThisAssessment":False,
      "sourceAccessRestored":False,
      "declaredPrerequisites":common,
      "routes":{
         "jra_official_web":{"state":"hold_refusal_observed" if refusal else "access_unverified",
                            "refusalEvidence":refusal,"doNotProbeDeniedEndpoint":True},
         "existing_alternative":{"state":"hold_stale_and_permission_unverified" if stale else "access_and_freshness_unverified",
                                "historicalStaleRetryLogEvents":stale,
                                "freshnessThresholdNotRelaxed":True},
         "data_lab_local":{"state":lab_state(windows_pc),"windowsPCDeclared":windows_pc,
                           "unmetPrerequisites":[k for k,v in common.items() if v is not True]},
         "data_lab_private_cloud":{"state":lab_state(cloud_approved),
                                  "privateDomesticWindowsCloudApproved":cloud_approved,
                                  "ownerOnlyDeclared":owner_only,
                                  "providerSupportsCloudRuntime":False,
                                  "unmetPrerequisites":[k for k,v in common.items() if v is not True]},
         "other_authorized_feed":{"state":"no_verified_source_documented"}
      },
      "limitations":["operator declarations are not verified provider permissions",
                     "cloud Windows operation is not supported or guaranteed by provider",
                     "do not transfer provider data to GitHub or external AI by this prototype",
                     "source readiness does not demonstrate actual acquisition",
                     "formal protocol and current production unchanged"]}


def replay_stale_log_events(jobs, day, spacings=(30,60,120)):
    """Counterfactual thinning of already observed log events only.

    This is not a request scheduler, provider-approved rate, forecast,
    expected capture quality, or estimate of network request counts.
    """
    events=set()
    job_ids=set()
    for job in jobs:
        jid=job["jobID"]
        if jid in job_ids:raise ValueError("duplicate job identity")
        job_ids.add(jid)
        for line in job["lines"]:
            try:
                clock,msg=line.split(" ",1)
                at=datetime.fromisoformat(clock.replace("Z","+00:00"))
                if at.utcoffset() is None or at.astimezone(JST).date().isoformat()!=day:
                    continue
            except (ValueError,TypeError):
                continue
            if m:=RETRY.fullmatch(msg):
                events.add((at,jid,m[1],m[2]))
    ordered=sorted(events)
    baseline=Counter(phase for _,_,_,phase in ordered)
    scenarios=[]
    for seconds in spacings:
        if type(seconds) is not int or seconds<=0:
            raise ValueError("positive integer illustrative spacing required")
        last={}; kept=Counter(); race_ids=set()
        for at,jid,rid,phase in ordered:
            prev=last.get(rid)
            if prev is None or (at-prev).total_seconds()>=seconds:
                last[rid]=at
                kept[phase]+=1
                race_ids.add(rid)
        count=sum(kept.values())
        scenarios.append({"illustrativeMinimumSeconds":seconds,
                          "selectedHistoricalLogEvents":count,
                          "omittedHistoricalLogEvents":len(ordered)-count,
                          "selectedByPhase":dict(kept),
                          "distinctRacesRetainingAtLeastOneLogEvent":len(race_ids)})
    return {"mode":"offline_log_thinning_sensitivity_only",
            "originalStaleRetryLogEvents":len(ordered),"originalByPhase":dict(baseline),
            "distinctRaces":len({r for _,_,r,_ in ordered}),
            "scenarios":scenarios,"actualRequestsMeasured":False,
            "noProviderApprovedFrequencyClaimed":True,
            "futureCaptureSuccessEstimated":False}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--audit",type=Path,required=True)
    p.add_argument("--jobs-base64-gzip",type=Path,required=True)
    p.add_argument("--windows-pc",choices=["yes","no","unknown"],default="unknown")
    p.add_argument("--out",type=Path,required=True)
    args=p.parse_args()
    audit=json.loads(args.audit.read_text())
    jobs=json.loads(gzip.decompress(base64.b64decode(args.jobs_base64_gzip.read_text().strip(),validate=True)))
    choice={"yes":True,"no":False,"unknown":None}[args.windows_pc]
    result=assess({"owned_windows_pc":choice,"private_domestic_windows_cloud_approved":False},audit)
    result["staleLogSensitivity"]=replay_stale_log_events(jobs,audit["day"])
    args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
