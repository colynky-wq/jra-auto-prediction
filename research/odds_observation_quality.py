"""Independent quality and immutable observation ledger for archived odds.

No network, no prediction generation, no change to registered cohorts or
production validation. Never supply retrospective odds to formal evaluation.
"""
from __future__ import annotations
import argparse
import base64
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import zipfile

JST = timezone(timedelta(hours=9))
MAX_AGE = timedelta(minutes=30)
POOLS = ("win", "place", "frame_quinella", "quinella", "exacta", "wide", "trio", "trifecta")
FOLDERS = {**{k: "all_bet_v1/" + k for k in POOLS[:5]},
           "wide": "wide_odds_live10", "trio": "triple_v1/trio",
           "trifecta": "triple_v1/trifecta"}
PATH = re.compile(r"reports/(\d{8})/(" + "|".join(map(re.escape, FOLDERS.values())) + r")/(\d{12})\.json")
FOLDER_KIND = {v: k for k, v in FOLDERS.items()}


def stamp(value):
    if not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})?", value):
        raise ValueError("unrecognized timestamp")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return (dt.replace(tzinfo=JST) if dt.tzinfo is None else dt.astimezone(JST))


def assess(path, raw):
    match = PATH.fullmatch(path)
    if not match:
        raise ValueError("unrecognized odds source path")
    day8, folder, rid = match.groups()
    day = datetime.strptime(day8, "%Y%m%d").date().isoformat()
    kind = FOLDER_KIND[folder]
    data = json.loads(raw)
    identity = data if kind == "wide" else data["prediction"]
    if identity["raceID"] != rid or identity["raceDate"] != day:
        raise ValueError("race identity mismatch")
    if kind != "wide" and data.get("betType") != kind:
        raise ValueError("pool identity mismatch")
    post = stamp(day + "T" + identity["startTime"] + ":00")
    received_at = data.get("capturedAtJST") if kind == "wide" else data.get("receivedAtJST")
    recorded_at = received_at if kind == "wide" else data.get("recordedAtJST")
    source_at = data.get("officialDatetime")
    status = "unavailable"
    ready = (data.get("apiStatus") == "middle" and bool(data.get("pairs")) if kind == "wide"
             else data.get("status") == "ready" and data.get("apiStatus") == "middle"
             and bool(data.get("odds")))
    age_receipt = age_record = None
    stage = "unknown"
    timing = "invalid"
    try:
        receipt, recorded = stamp(received_at), stamp(recorded_at)
        if not receipt <= recorded or receipt.date().isoformat() != day:
            raise ValueError("receipt/record sequence")
        remaining = (post - recorded).total_seconds() / 60
        # Research windows only. Current live producer supplies T-10 records;
        # a recorded time proves the stage, not a job name or requested stage.
        if remaining <= 0:
            timing = "after_post"
        else:
            timing = "pre_post"
            stage = next((name for name, center in (("T30", 30), ("T20", 20), ("T10", 10))
                          if abs(remaining - center) <= 2), "other_pre_post")
        if ready:
            try:
                source = stamp(source_at)
                age_receipt = (receipt - source).total_seconds()
                age_record = (recorded - source).total_seconds()
                if source.date().isoformat() != day or age_receipt < 0:
                    status = "future_or_wrong_day_source" if age_receipt < 0 else "wrong_day_source"
                elif receipt - source > MAX_AGE:
                    status = "stale_at_receipt"
                elif recorded - source > MAX_AGE:
                    status = "stale_at_record"
                else:
                    status = "fresh"
            except (ValueError, TypeError):
                status = "unknown_source_timestamp"
    except (ValueError, TypeError):
        status = "invalid_record_clock"
    return {"raceDate": day, "raceID": rid, "betType": kind, "provider": "netkeiba_api",
            "sourcePath": path, "rawSha256": hashlib.sha256(raw).hexdigest(),
            "scheduledPostJST": post.isoformat(), "sourceUpdatedAtReported": source_at,
            "receivedAtReported": received_at, "recordedAtReported": recorded_at,
            "sourceAgeAtReceiptSeconds": age_receipt, "sourceAgeAtRecordSeconds": age_record,
            "stage": stage, "timingStatus": timing, "freshnessStatus": status,
            "qualityOnlyPass": timing == "pre_post" and stage in {"T30", "T20", "T10"}
            and status == "fresh",
            "formalEligibilityDetermined": False}


def archive_observation(root, row, raw):
    """Idempotent append-only ledger entry, with exact input bytes and hash.

    Never overwrites an existing entry. Caller must use a separate research
    directory and only supply original receipts, not reconstructed data.
    """
    if assess(row["sourcePath"], raw) != row:
        raise ValueError("metadata does not match original bytes")
    root = Path(root)
    folder = root / row["raceDate"].replace("-", "") / row["raceID"] / row["betType"] / row["stage"]
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / (row["rawSha256"] + ".json")
    body = json.dumps({"schemaVersion": 1, "metadata": row,
                       "originalBytesBase64": base64.b64encode(raw).decode("ascii")},
                      sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
            tmp = Path(f.name)
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, target)
        except FileExistsError:
            if target.is_symlink() or target.read_bytes() != body:
                raise ValueError("immutable ledger collision")
        # Make directory entry durable on POSIX.
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return target


def audit_archives(paths, ledger=None):
    # Reuse the repository's bounded, path-validated, checksum-verified ZIP audit.
    from audit_capture_outbox_zip import audit_archive
    sources = defaultdict(dict)
    archives, failures = [], []
    for path in paths:
        try:
            summary, verified = audit_archive(path)
            archives.append({k: summary[k] for k in ("archive", "date8", "verifiedFiles",
                            "badBlobCount", "pendingFiles")})
            with zipfile.ZipFile(path) as z:
                for name, digest in verified.items():
                    if PATH.fullmatch(name):
                        raw = z.read("blobs/" + digest)
                        if hashlib.sha256(raw).hexdigest() != digest:
                            raise ValueError("verified blob changed")
                        sources[name][digest] = raw
        except (ValueError, OSError, KeyError, TypeError, zipfile.BadZipFile) as exc:
            failures.append({"archive": Path(path).name, "error": type(exc).__name__})
    rows, conflicts, invalid = [], [], []
    embedded_win_evidence = Counter()
    for path, variants in sorted(sources.items()):
        if len(variants) != 1:
            conflicts.append({"path": path, "verifiedVersionCount": len(variants)})
            continue
        try:
            raw = next(iter(variants.values()))
            row = assess(path, raw)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            invalid.append({"path": path, "error": type(exc).__name__})
            continue
        if ledger is not None:
            archive_observation(ledger, row, raw)
        rows.append(row)
        if row["betType"] == "win":
            e = json.loads(raw)["prediction"].get("winOddsFreshness") or {}
            embedded_win_evidence[(e.get("sourceProvider", "unknown"),
                                   e.get("freshnessStatus", "unknown"),
                                   e.get("publicationFreshnessStatus", "unknown"))] += 1
    by_day = {}
    for day in sorted({datetime.strptime(a["date8"], "%Y%m%d").date().isoformat() for a in archives}):
        day_rows = [r for r in rows if r["raceDate"] == day]
        by_pool = {k: dict(Counter(r["freshnessStatus"] for r in day_rows if r["betType"] == k))
                   for k in POOLS}
        races = defaultdict(list)
        for r in day_rows:
            races[r["raceID"]].append(r)
        complete = [v for v in races.values() if {r["betType"] for r in v} == set(POOLS)]
        all_fresh = [v for v in complete if all(r["qualityOnlyPass"] and r["stage"] == "T10" for r in v)]
        by_day[day] = {"uniqueObservedRecords": len(day_rows), "raceIDsWithAnyRecords": len(races),
                       "freshnessByPool": by_pool,
                       "completeEightPoolPathSets": len(complete),
                       "eightPoolSetsPassingT10QualityOnly": len(all_fresh),
                       "qualityOnlyPassRecords": sum(r["qualityOnlyPass"] for r in day_rows)}
    return {"schemaVersion": 1, "mode": "read_only_research_quality",
            "freshnessLimitSeconds": 1800, "archives": archives, "failedArchives": failures,
            "conflictingPaths": conflicts, "invalidRecords": invalid, "days": by_day,
            "freshnessCounts": dict(Counter(r["freshnessStatus"] for r in rows)),
            "stageCounts": dict(Counter(r["stage"] for r in rows)),
            "embeddedPrimaryWinEvidenceLabels": [
                {"provider": p, "receiptStatusReported": r, "publicationStatusReported": s, "count": n}
                for (p, r, s), n in sorted(embedded_win_evidence.items())],
            "ledgerWritten": ledger is not None, "formalEligibilityDetermined": False,
            "productionChanged": False,
            "scope": "verified retained live-outbox pool records only; absence is not a measured zero-odds observation. Timestamp quality only, not formal acceptance, prediction accuracy or complete schedule coverage."}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archives", nargs="+", type=Path)
    p.add_argument("--source-commit", required=True)
    p.add_argument("--ledger-dir", type=Path)
    args = p.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.source_commit):
        p.error("full source commit required")
    result = audit_archives(args.archives, args.ledger_dir)
    result["baseCommit"] = args.source_commit
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    return int(bool(result["failedArchives"] or result["invalidRecords"] or result["conflictingPaths"]
                    or any(a["badBlobCount"] for a in result["archives"])))


if __name__ == "__main__":
    raise SystemExit(main())
