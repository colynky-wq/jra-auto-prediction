"""Read-only timing feasibility replay, not a model or odds replay.

Uses immutable, first-observed flat-race schedule receipts. No network,
prediction, source request, source eligibility decision, or production write.
"""
from collections import Counter
from datetime import datetime, timedelta
import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "production"))
from timed_odds_observation import JST, REQUEST_MARGIN, STAGES, post_for

POLL_INTERVALS = (10, 30, 60, 120)


def schedule_from_fixture(fixture):
    raw = fixture["raw"].encode("utf-8")
    git_hash = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
    if git_hash != fixture["blobSha"]:
        raise ValueError("schedule blob identity mismatch")
    doc = json.loads(raw)
    date8 = fixture["day"]
    observed = datetime.fromisoformat(doc["observedAtJST"])
    if observed.utcoffset() is None:
        raise ValueError("schedule clock must carry a timezone")
    observed = observed.astimezone(JST)
    if doc["raceDate"].replace("-", "") != date8 or observed.strftime("%Y%m%d") != date8:
        raise ValueError("schedule day mismatch")
    ids = set()
    rows = []
    for row in doc["races"]:
        rid = row["raceID"]
        if rid in ids or row["raceDate"] != doc["raceDate"]:
            raise ValueError("duplicate or conflicting race identity")
        ids.add(rid)
        # PaceRecordingSchedule contains only the races the worker selected
        # as flat. It has no surface field, so this audit assumes the retained
        # rows are the eligible roster and does not infer any absent races.
        race = {"race_id": rid, "start_time": row["startTime"]}
        post = post_for(date8, race)
        if datetime.fromisoformat(row["scheduledPostJST"]) != post:
            raise ValueError("conflicting post clock")
        rows.append((post, rid))
    if not rows:
        raise ValueError("empty schedule")
    return observed, sorted(rows)


def due_bounds(post, stage):
    center = STAGES[stage]
    return (post - timedelta(minutes=center + 2),
            post - timedelta(minutes=center - 2) - REQUEST_MARGIN)


def protected(rows, tick):
    return any(timedelta(minutes=5) <= post - tick <=
               timedelta(minutes=12) + REQUEST_MARGIN for post, _ in rows)


def continuous_opportunity(rows, low, high):
    """Exact closed guard union; a nonempty gap is a theoretical opportunity."""
    if high < low:
        return False
    intervals = sorted((post - timedelta(minutes=12) - REQUEST_MARGIN,
                        post - timedelta(minutes=5)) for post, _ in rows)
    cursor = low
    for left, right in intervals:
        if right < cursor:
            continue
        if left > cursor:
            return True
        cursor = max(cursor, right)
        if cursor >= high:
            return False
    return True


def replay(observed, rows, interval=10, *, ideal_start=False, phase=0):
    """Optimistic continuous worker with one observation each poll maximum.

    No load, transport, setup, handoff or provider failure is simulated.
    Phase is anchored to JST midnight, not the historical runner's actual
    unseen poll clock. Only existing formal/recovery guard is evaluated.
    """
    if interval <= 0 or not 0 <= phase < interval:
        raise ValueError("invalid poll interval/phase")
    targets = [(post, rid, s, *due_bounds(post, s))
               for post, rid in rows for s in STAGES]
    first = min(x[3] for x in targets)
    end = max(x[4] for x in targets)
    start = first if ideal_start else max(first, observed)
    midnight = start.replace(hour=0, minute=0, second=0, microsecond=0)
    tick = midnight + timedelta(seconds=phase)
    elapsed = (start - tick).total_seconds()
    if elapsed > 0:
        import math
        tick += timedelta(seconds=math.ceil(elapsed / interval) * interval)
    seen_unprotected, seen_any, taken = set(), set(), {}
    while tick <= end:
        due = [x for x in targets if x[3] <= tick <= x[4]]
        keys = [(x[1], x[2]) for x in due]
        seen_any.update(keys)
        if due and not protected(rows, tick):
            seen_unprotected.update(keys)
            # The ordering matches choose_due: ascending post, race ID,
            # then STAGES insertion order.
            for key in keys:
                if key not in taken:
                    taken[key] = tick.isoformat()
                    break
        tick += timedelta(seconds=interval)
    counts = {s: Counter() for s in STAGES}
    details = []
    for post, rid, stage, low, high in targets:
        key = (rid, stage)
        if key in taken:
            state = "opportunity_selected"
        elif not ideal_start and high < observed:
            state = "schedule_not_yet_observed"
        elif not continuous_opportunity(rows, low if ideal_start else max(low, observed), high):
            state = "entire_available_window_protected"
        elif key not in seen_any:
            state = "no_poll_in_window"
        elif key not in seen_unprotected:
            state = "all_polled_opportunities_protected"
        else:
            state = "one_per_poll_contention"
        counts[stage][state] += 1
        details.append({"raceID": rid, "stage": stage, "state": state,
                        "postJST": post.isoformat(), "selectedAtJST": taken.get(key)})
    return {"intervalSeconds": interval, "phaseSeconds": phase,
            "idealStart": ideal_start, "counts": {s: dict(c) for s,c in counts.items()},
            "details": details}


def audit(fixtures, include_details=False):
    days = []
    for f in sorted(fixtures, key=lambda x: x["day"]):
        observed, rows = schedule_from_fixture(f)
        ideal = replay(observed, rows, 10, ideal_start=True)
        observed_start = replay(observed, rows, 10)
        sensitivity = []
        for step in POLL_INTERVALS:
            # Sample distinct offsets (ten-second increments) at each
            # nominal cadence. This is scenario sensitivity, not a CI.
            samples = [replay(observed, rows, step, phase=p)
                       for p in range(0, step, 10)]
            sensitivity.append({"intervalSeconds": step,
                                "sampledPhases": len(samples),
                                "minSelected": min(sum(c.get("opportunity_selected", 0)
                                       for c in v["counts"].values()) for v in samples),
                                "maxSelected": max(sum(c.get("opportunity_selected", 0)
                                       for c in v["counts"].values()) for v in samples)})
        if not include_details:
            ideal.pop("details"); observed_start.pop("details")
        days.append({"day": f["day"], "sourceBlobSha": f["blobSha"],
                     "observedAtJST": observed.isoformat(), "races": len(rows),
                     "ideal": ideal, "observedStart": observed_start,
                     "pollPhaseSensitivity": sensitivity})
    def aggregate(key):
        result = {s: Counter() for s in STAGES}
        for d in days:
            for s, c in d[key]["counts"].items():
                result[s].update(c)
        return {s: dict(c) for s,c in result.items()}
    return {"schemaVersion": 1, "mode": "offline_schedule_opportunity_only",
            "source": "first-observed PaceRecordingSchedule.json blobs",
            "productionChanged": False, "sourceRequestsMade": 0,
            "formalEligibilityDetermined": False,
            "limitations": ["optimistic uninterrupted worker after start",
                           "no observed request success, actual runner availability or market freshness",
                           "frozen first schedule only; changes and absent races unobserved",
                           "poll phase hypothetical; only one observation per poll",
                           "no active-roster or provider validation"],
            "days": days, "idealAggregate": aggregate("ideal"),
            "observedStartAggregate": aggregate("observedStart")}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--fixtures", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--include-details", action="store_true")
    args = p.parse_args()
    result = audit(json.loads(args.fixtures.read_text()), args.include_details)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n")
    print(json.dumps({k: result[k] for k in ("idealAggregate", "observedStartAggregate")}, indent=2))


if __name__ == "__main__":
    main()
