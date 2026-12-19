"""Read-only research diagnostic: never change a frozen verification gate.

Inputs are projections from a single pinned repository revision, optionally
with independently verified archive audit summaries. An observation of stale
odds is evidence of a failed attempt, not a proof of the exclusive cause.
"""
from collections import Counter, defaultdict
import argparse
from datetime import date
import json
from pathlib import Path
import re

STALE = "単勝オッズの提供元更新時刻が30分を超えた試行がありました。"
RECOVERY_START = "2026-11-28"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def identity(row):
    day, rid = row["raceDate"], row["raceID"]
    if date.fromisoformat(day).isoformat() != day or not re.fullmatch(r"[0-9]{12}", rid):
        raise ValueError("invalid race identity")
    return day, rid


def indexed(rows):
    out = {}
    for r in rows:
        key = identity(r)
        if key in out:
            raise ValueError("duplicate race date/id")
        out[key] = r
    return out


def settlement_diagnostic(root, issue):
    day, rid = identity(issue)
    folder = root / "reports" / day.replace("-", "")
    capture = folder / "portfolio_live10" / (rid + ".json")
    results = folder / "ResultData.json"
    row = {"raceDate": day, "raceID": rid, "existingGate": "unchanged",
           "disposition": "quarantined", "reason": "raw_evidence_unavailable"}
    if not capture.exists() or not results.exists():
        return row
    pred = read(capture)["prediction"]
    actual = indexed(read(results)).get((day, rid))
    if identity(pred) != (day, rid) or actual is None:
        row["reason"] = "race_identity_mismatch_or_missing"
        return row
    row["capturedStartTime"] = pred["startTime"]
    row["resultStartTime"] = actual["startTime"]
    row["reason"] = ("start_time_mismatch" if pred["startTime"] != actual["startTime"]
                     else "other_settlement_integrity")
    row["explicitNonfinishCount"] = sum(
        h.get("finishPosition") is None and h.get("resultStatus") in {"中止", "失格"}
        for h in actual["horses"])
    return row


def audit(root, source_commit, archive_audits=()):
    if not re.fullmatch(r"[0-9a-f]{40}", source_commit):
        raise ValueError("full source commit required")
    a = read(root / "AlignedPortfolioReview.json")
    p = read(root / "PaceRecordingStatus.json")
    quality = a["quality"]
    issues = quality["issues"]
    codes = Counter(i["code"] for i in issues)
    missing = indexed(i for i in issues if i["code"] == "capture_missing_after_window")
    if len(missing) != quality["missingCaptureCount"]:
        raise ValueError("missing count does not match unique issue records")
    pace = indexed(p["races"])
    archive_by_date = {}
    for arc in archive_audits:
        if arc["mode"] != "read_only_archive_integrity":
            raise ValueError("unexpected archive report mode")
        d = arc["date8"]
        day = date.fromisoformat(f"{d[:4]}-{d[4:6]}-{d[6:]}").isoformat()
        if day in archive_by_date:
            raise ValueError("duplicate archive date")
        archive_by_date[day] = arc
    archive_summary = []
    by_day = defaultdict(lambda: {"formalMissing": 0, "paceStates": Counter(),
                                   "staleAttemptEvidence": 0})
    for day, rid in missing:
        r = pace.get((day, rid))
        entry = by_day[day]
        entry["formalMissing"] += 1
        entry["paceStates"][r["recordingState"] if r else "not_indexed"] += 1
        entry["staleAttemptEvidence"] += int(bool(r and STALE in r.get("issues", [])))
    for day, row in sorted(by_day.items()):
        arc = archive_by_date.get(day)
        row["archiveCoverage"] = ("audited" if arc else "not_audited")
        if arc:
            ids = {rid for d, rid in missing if d == day}
            complete = {rid for a in arc["archives"] for rid in
                        a["sameArchiveCompleteFormalFileSets"]}
            pending = set(arc["completePendingFileSetsForStrictReview"])
            archive_summary.append({
                "raceDate": day,
                "archiveCount": len(arc["archives"]),
                "failedArchiveCount": len(arc["failedArchives"]),
                "badBlobCount": arc["badBlobCountTotal"],
                "pendingFiles": arc["pendingFilesTotalAcrossArchives"],
                "verifiedUniquePaths": arc["verifiedUniquePaths"],
                "completeFileSets": len(complete),
                "completeFileSetsOverlappingFormalMissing": len(complete & ids),
                "pendingCompleteSetsOverlappingFormalMissing": len(pending & ids),
                "recoveryConfirmed": False,
            })
    notices = []
    for i in issues:
        if i["code"] == "schedule_integrity":
            m = re.fullmatch(r"reports/(\d{8})/PaceRecordingSchedule\.json: (\d+)件は予定時刻後の観測のため事前予定の根拠から除外しました。", i.get("detail", ""))
            notices.append({"date8": m[1], "excludedObservations": int(m[2])}
                           if m else {"detail": i.get("detail")})
    return {
        "schemaVersion": 1, "mode": "read_only_research_diagnostic",
        "sourceCommit": source_commit,
        "alignedGeneratedAtJST": a["generatedAtJST"],
        "paceGeneratedAtJST": p["generatedAtJST"],
        "issueCount": len(issues), "issueCodes": dict(sorted(codes.items())),
        "formalMissingCount": len(missing),
        "invalidCaptureCount": quality["invalidCaptureCount"],
        "staleAttemptEvidenceCount": sum(r["staleAttemptEvidence"] for r in by_day.values()),
        "missingBeforeApprovedRecoveryStart": sum(d < RECOVERY_START for d, _ in missing),
        "missingByDate": dict(sorted(by_day.items())),
        "scheduleNotices": notices,
        "excludedScheduleObservationCount": sum(x.get("excludedObservations", 0) for x in notices),
        "unparsedScheduleNoticeCount": sum("excludedObservations" not in x for x in notices),
        "settlementDiagnostics": [settlement_diagnostic(root, i) for i in issues
                                  if i["code"] == "settlement_integrity"],
        "separateResultExclusionCodes": dict(Counter(
            r["reason"] for r in quality["resultExclusions"])),
        "archiveAudits": archive_summary,
        "alignedRecorded": a["aligned"]["racesObserved"],
        "alignedMatched": a["aligned"]["matchedResultRaces"],
        "formalEligibilityChanged": False, "recoveryAttempted": False,
        "notes": [
            "Quality issues and excluded observations have different units.",
            "Pace evidence is not an aligned formal capture.",
            "An observed stale attempt is not proof it was the exclusive cause.",
            "Archive coverage only includes audited retained live outbox ZIPs; not audited does not mean nonexistent.",
            "No post-race reconstruction, no changes to cohort or publication.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--archive-audit", type=Path, nargs="*", default=[])
    args = parser.parse_args()
    print(json.dumps(audit(args.root, args.source_commit,
                           [read(x) for x in args.archive_audit]),
                     ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
