"""Read-only integrity audit of original GitHub Actions outbox ZIPs.

No archive extraction, Git operations, requests, prediction generation,
formal validation, or publication. This tool counts evidence only; a
complete-looking bundle still requires the existing strict recovery review.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import stat
import zipfile

from live_bundle_publisher import Outbox, decode_json
from recover_live_outbox import FAMILIES

MAX_MEMBER_BYTES = 64 * 1024 * 1024
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_MEMBERS = 50_000
HASH = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _read_manifest(z):
    infos = z.infolist()
    if len(infos) > MAX_MEMBERS or sum(i.file_size for i in infos) > MAX_ARCHIVE_BYTES:
        raise ValueError("archive too large for bounded audit")
    names = [i.filename for i in infos]
    if len(names) != len(set(names)):
        raise ValueError("duplicate ZIP member")
    for info in infos:
        name = info.filename
        if (name not in {"state.json", "blobs/"} and not re.fullmatch(r"blobs/[0-9a-f]{64}", name)
                or stat.S_ISLNK(info.external_attr >> 16)
                or info.file_size > MAX_MEMBER_BYTES):
            raise ValueError("unexpected or unsafe ZIP member")
    if "state.json" not in names:
        raise ValueError("missing state.json")
    state = decode_json(z.read("state.json"))
    if (not isinstance(state, dict) or type(state.get("schemaVersion")) is not int
            or state["schemaVersion"] != 1 or state.get("role", "live") != "live"
            or not isinstance(state.get("date8"), str)
            or not re.fullmatch(r"[0-9]{8}", state["date8"])
            or not isinstance(state.get("sourceCommit"), str)
            or not COMMIT.fullmatch(state["sourceCommit"])):
        raise ValueError("invalid live outbox manifest")
    date8 = state["date8"]
    day = datetime.strptime(date8, "%Y%m%d").date().isoformat()
    policy = object.__new__(Outbox)
    policy.date8, policy.day, policy.role = date8, day, "live"
    for field in ("observed", "pending"):
        records = state.get(field)
        if not isinstance(records, dict):
            raise ValueError("invalid manifest map")
        for path, digest in records.items():
            if not policy.allowed(path) or not isinstance(digest, str) or not HASH.fullmatch(digest):
                raise ValueError("invalid manifest entry")
    if any(state["observed"].get(p) != h for p, h in state["pending"].items()):
        raise ValueError("pending and observed disagree")
    capture_errors = state.get("captureErrors", [])
    if not isinstance(capture_errors, list) or any(not isinstance(x, str) for x in capture_errors):
        raise ValueError("invalid capture error list")
    return state


def audit_archive(path, expected_date8=None):
    with zipfile.ZipFile(path) as z:
        state = _read_manifest(z)
        date8 = state["date8"]
        if expected_date8 is not None and date8 != expected_date8:
            raise ValueError("archive date does not match audit date")
        verified, bad = set(), {}
        for digest in set(state["observed"].values()):
            try:
                data = z.read("blobs/" + digest)
                if sha256(data).hexdigest() != digest:
                    raise ValueError("digest mismatch")
                verified.add(digest)
            except (KeyError, ValueError, OSError, zipfile.BadZipFile) as exc:
                bad[digest] = type(exc).__name__
        paths = {p: h for p, h in state["observed"].items() if h in verified}
        formal = defaultdict(set)
        pending_formal = set()
        prefix = re.escape(f"reports/{date8}/")
        pattern = re.compile(prefix + r"(" + "|".join(map(re.escape, FAMILIES)) + r")/([0-9]{12})\.json")
        for p in paths:
            if match := pattern.fullmatch(p):
                family, rid = match.groups()
                formal[rid].add(family)
        for p in state["pending"]:
            if match := pattern.fullmatch(p):
                pending_formal.add(match.group(2))
        complete = sorted(rid for rid, families in formal.items() if families == set(FAMILIES))
        recovery_candidates = sorted(set(complete) & pending_formal)
        return {
            "archive": Path(path).name, "date8": date8,
            "sourceCommit": state["sourceCommit"],
            "lastPublishedSHA": state.get("lastPublishedSHA"),
            "observedFiles": len(state["observed"]), "verifiedFiles": len(paths),
            "pendingFiles": len(state["pending"]),
            "badBlobCount": len(bad), "captureErrorCount": len(state.get("captureErrors", [])),
            "formalFamilyCounts": dict(Counter(f for fs in formal.values() for f in fs)),
            "pendingFormalRaces": sorted(pending_formal),
            "sameArchiveCompleteFormalFileSets": complete,
            "completePendingFileSetsForStrictReview": recovery_candidates,
        }, paths


def audit_archives(paths, expected_date8):
    datetime.strptime(expected_date8, "%Y%m%d")
    if not re.fullmatch(r"[0-9]{8}", expected_date8):
        raise ValueError("invalid audit date")
    summaries, failed, unique = [], [], defaultdict(set)
    for path in paths:
        try:
            summary, records = audit_archive(path, expected_date8)
        except (ValueError, OSError, zipfile.BadZipFile, KeyError, TypeError) as exc:
            failed.append({"archive": Path(path).name, "error": type(exc).__name__})
            continue
        summaries.append(summary)
        for name, digest in records.items():
            unique[name].add(digest)
    return {
        "schemaVersion": 1, "mode": "read_only_archive_integrity",
        "date8": expected_date8, "archives": summaries, "failedArchives": failed,
        "verifiedUniquePaths": len(unique),
        "pathsWithDifferentVerifiedVersions": sum(len(v) > 1 for v in unique.values()),
        "pendingFilesTotalAcrossArchives": sum(a["pendingFiles"] for a in summaries),
        "badBlobCountTotal": sum(a["badBlobCount"] for a in summaries),
        "completePendingFileSetsForStrictReview": sorted({
            rid for a in summaries for rid in a["completePendingFileSetsForStrictReview"]}),
        "formalEligibilityDetermined": False,
        "publicationAttempted": False,
        "scope": "archive bytes only; no cross-archive reconstruction or live-source requests",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True, help="Race date YYYYMMDD")
    parser.add_argument("archives", nargs="+", type=Path)
    args = parser.parse_args()
    report = audit_archives(args.archives, args.date)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return int(bool(report["failedArchives"] or report["badBlobCountTotal"]))


if __name__ == "__main__":
    raise SystemExit(main())
