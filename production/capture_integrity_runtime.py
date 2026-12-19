"""Append-only collection-integrity evidence, separate from formal predictions.

This journal never publishes a forecast, accepts stale inputs, recovers a
missing pre-race record retrospectively, or authorizes access to a blocked
provider. It records what the worker actually observed.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile

JST = timezone(timedelta(hours=9))
VERSION = "capture-integrity-v1"
KINDS = {"schedule", "source_observation", "jra_access_refused", "provider_blocked_session",
         "entry_roster", "entry_odds_reconciliation"}


def _day(date8):
    if not re.fullmatch(r"[0-9]{8}", date8):
        raise ValueError("invalid race date")
    return datetime.strptime(date8, "%Y%m%d").date()


def _stamp(value):
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("timezone-aware observation required")
    return value.astimezone(JST)


def _rid(value):
    value = str(value)
    if not re.fullmatch(r"[0-9]{12}", value):
        raise ValueError("invalid race ID")
    return value


def _digest(payload):
    return sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def fsync_directory(path):
    """Durably commit the directory entry after an atomic link/replace."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _base(date8, kind, observed_at):
    day, observed = _day(date8), _stamp(observed_at)
    if observed.date() != day:
        raise ValueError("observation date mismatch")
    if kind not in KINDS:
        raise ValueError("unsupported observation")
    return {
        "version": VERSION, "kind": kind, "raceDate": day.isoformat(),
        "observedAtJST": observed.isoformat(), "researchOnly": True,
        "eligibleForFormalValidation": False,
    }


def _journal(root, date8, payload):
    item = dict(payload)
    item["recordFingerprint"] = _digest(payload)
    folder = Path(root) / "reports" / date8 / "capture_integrity_v1" / item["kind"]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (item["recordFingerprint"] + ".json")
    data = (json.dumps(item, ensure_ascii=False, sort_keys=True, indent=2,
                       allow_nan=False) + "\n").encode()
    fd, name = tempfile.mkstemp(prefix=".integrity-", suffix=".tmp", dir=folder)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            if path.read_bytes() != data:
                raise ValueError("immutable integrity record conflict")
        fsync_directory(folder)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def validate_journal_record(raw, date8, kind, filename):
    """Reject identity, content-integrity or promotion-flag mismatches."""
    item = json.loads(raw)
    if not isinstance(item, dict):
        raise ValueError("integrity record must be an object")
    fingerprint = item.get("recordFingerprint")
    if (item.get("version") != VERSION or item.get("kind") != kind
            or kind not in KINDS or item.get("raceDate") != _day(date8).isoformat()
            or item.get("researchOnly") is not True
            or item.get("eligibleForFormalValidation") is not False
            or not isinstance(fingerprint, str) or filename != fingerprint + ".json"
            or fingerprint != _digest({k: v for k, v in item.items() if k != "recordFingerprint"})):
        raise ValueError("integrity journal identity/digest mismatch")
    if _stamp(datetime.fromisoformat(item["observedAtJST"])).date() != _day(date8):
        raise ValueError("integrity journal timestamp mismatch")
    if kind in {"entry_roster", "entry_odds_reconciliation"}:
        from entry_roster_runtime import validate_roster, compare_odds
        _rid(item["raceID"])
        validate_roster(item["roster"])
        if kind == "entry_roster":
            if (not re.fullmatch(r"[0-9a-f]{64}", item["sourceSHA256"])
                    or type(item["identityConfirmed"]) is not bool):
                raise ValueError("invalid roster source evidence")
        else:
            report = item["reconciliation"]
            if report != compare_odds(item["roster"], report["parsedActiveNumbers"], report["oddsNumbers"]):
                raise ValueError("entry/odds reconciliation evidence mismatch")
    return item


def record_entry_roster(root, date8, rid, observed_at, roster, source_sha256, identity_confirmed):
    """Record actual declared/active/withdrawn partition from the same response."""
    from entry_roster_runtime import validate_roster
    validate_roster(roster)
    if not re.fullmatch(r"[0-9a-f]{64}", source_sha256) or type(identity_confirmed) is not bool:
        raise ValueError("invalid roster source evidence")
    item = _base(date8, "entry_roster", observed_at)
    item.update(raceID=_rid(rid), roster=roster, sourceSHA256=source_sha256,
                identityConfirmed=identity_confirmed)
    return _journal(root, date8, item)


def record_entry_odds_reconciliation(root, date8, rid, observed_at, roster, report):
    """Classify explicit withdrawals separately from missing/unknown odds."""
    from entry_roster_runtime import compare_odds
    if report != compare_odds(roster, report["parsedActiveNumbers"], report["oddsNumbers"]):
        raise ValueError("entry/odds reconciliation evidence mismatch")
    item = _base(date8, "entry_odds_reconciliation", observed_at)
    item.update(raceID=_rid(rid), roster=roster, reconciliation=report)
    return _journal(root, date8, item)


def record_schedule(root, date8, races, observed_at):
    """Keep every roster observation, including explicit out-of-scope races."""
    item = _base(date8, "schedule", observed_at)
    observed = _stamp(observed_at)
    rows, seen = [], set()
    for race in races:
        rid = _rid(race["race_id"])
        if rid in seen:
            raise ValueError("duplicate race in schedule")
        seen.add(rid)
        race_no = int(race["race_no"])
        if not 1 <= race_no <= 12 or race_no != int(rid[-2:]):
            raise ValueError("schedule race number mismatch")
        post = datetime.strptime(date8 + race["start_time"], "%Y%m%d%H:%M").replace(tzinfo=JST)
        surface = str(race.get("surface") or "")
        obstacle = surface == "障" or "障害" in str(race.get("race_name", ""))
        scope = ("excluded_obstacle" if obstacle else
                 "eligible_flat" if surface in {"芝", "ダ"} else "course_unverified")
        rows.append({
            "raceID": rid, "venue": str(race["venue"]), "raceNumber": race_no,
            "scheduledPostJST": post.isoformat(), "surface": surface,
            "scope": scope, "observedBeforeScheduledPost": observed < post,
        })
    rows.sort(key=lambda r: (r["scheduledPostJST"], r["raceID"]))
    # Gaps are warnings, not claims that a race must exist or that a roster
    # is complete. The result-side reconciliation can confirm later.
    by_venue = {}
    for row in rows:
        by_venue.setdefault(row["venue"], set()).add(row["raceNumber"])
    item.update(races=rows, rosterCount=len(rows),
                possibleNumberGaps={venue: sorted(set(range(1, max(numbers)+1)) - numbers)
                                    for venue, numbers in by_venue.items()
                                    if set(range(1, max(numbers)+1)) - numbers})
    return _journal(root, date8, item)


def record_source_observation(root, date8, race, requested_at, received_at,
                              provider, source_timestamp, row_count, status):
    """Store provider timing/coverage evidence, never the odds or a forecast."""
    requested, received = _stamp(requested_at), _stamp(received_at)
    if requested > received:
        raise ValueError("source receipt precedes request")
    item = _base(date8, "source_observation", received)
    post = datetime.strptime(date8 + race["start_time"], "%Y%m%d%H:%M").replace(tzinfo=JST)
    item.update(raceID=_rid(race["race_id"]), requestedAtJST=requested.isoformat(),
                scheduledPostJST=post.isoformat(), receivedBeforeScheduledPost=received < post,
                provider=str(provider), providerTimestamp=None if source_timestamp is None else str(source_timestamp)[:160],
                rowCount=None if row_count is None else int(row_count), status=str(status)[:160])
    return _journal(root, date8, item)


def record_jra_refusal(root, date8, race_id, candidate_ids, observed_at, reason):
    item = _base(date8, "jra_access_refused", observed_at)
    item.update(raceID=_rid(race_id), affectedCandidateRaceIDs=sorted({_rid(x) for x in candidate_ids}),
                reason=str(reason)[:160])
    return _journal(root, date8, item)


def jra_refusal_recorded(root, date8):
    """A denial inhibits requests for the day; it never authorizes any request.

    A refusal of the mandatory entry/navigation endpoint blocks this worker.
    An optional odds-endpoint marker remains scoped to the existing odds
    fallback guard, so a later authorized primary observation is not rejected.
    A damaged marker fails closed rather than triggering a new probe.
    """
    _day(date8)
    folder = Path(root) / "reports" / date8
    if any((folder / "capture_integrity_v1" / "jra_access_refused").glob("*.json")):
        return True
    legacy = folder / "JRAWinOddsFallbackAccessRestricted.json"
    if not legacy.exists():
        return False
    try:
        marker = json.loads(legacy.read_text(encoding="utf-8"))
        reason = marker["reason"]
        if not isinstance(reason, str) or not reason:
            return True
        return reason.startswith(("jra_entry_", "jra_navigation_"))
    except (OSError, ValueError, KeyError, TypeError):
        return True


def record_blocked_session(root, date8, candidate_ids, observed_at):
    item = _base(date8, "provider_blocked_session", observed_at)
    item.update(candidateRaceIDs=sorted({_rid(x) for x in candidate_ids}),
                reason="prior_same_day_jra_access_refusal")
    return _journal(root, date8, item)


def best_effort(function, *args, **kwargs):
    """A diagnostics write failure is loud but never changes capture eligibility."""
    try:
        path = function(*args, **kwargs)
    except Exception as exc:
        print("CAPTURE_INTEGRITY_WRITE_FAILED", function.__name__, type(exc).__name__, flush=True)
        return None
    print("CAPTURE_INTEGRITY_SAVED", path, flush=True)
    return path
