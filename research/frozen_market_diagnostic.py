"""Read-only retrospective diagnostic on prospectively frozen market shadows."""
import json
import math
import sys
from collections import Counter
from pathlib import Path
from statistics import mean

import frozen_market_research as research

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "production"))
import evaluate_market_shrink_shadow as review
from independent_ticket_review import (
    inputs, pool_results, read, require, result_state, stamp, index_unique, load_rows,
)
from win_odds_freshness import validate_win_odds_freshness

CHECKPOINT = research.BASELINE_END.isoformat()


def exclusion_reason(prediction):
    """Keep the original JRA-only cohort when primary Netkeiba quotes return."""
    evidence = prediction.get("winOddsFreshness")
    if evidence is None:
        return "missingFreshness"
    require(isinstance(evidence, dict), "invalid freshness evidence")
    provider = evidence.get("sourceProvider")
    require(provider in ("netkeiba_api", "jra_official_web"), "unknown odds provider")
    require(evidence.get("freshnessStatus") == "verified_within_30m"
            and evidence.get("publicationFreshnessStatus") == "verified_within_30m",
            "unverified odds freshness")
    if provider == "netkeiba_api":
        # The primary feed does not carry the JRA page's race ID or digest.
        receipt = stamp(evidence["receivedAtJST"])
        require(receipt <= stamp(prediction["capturedAtJST"]), "odds received after capture")
        source = {"sourceProvider": provider,
                  "data": {"official_datetime": evidence["sourceUpdatedAtJST"]}}
        checked = validate_win_odds_freshness(source, receipt)
        require(evidence.get("sourceField") == checked["sourceField"], "wrong odds field")
        validate_win_odds_freshness(source, stamp(prediction["capturedAtJST"]))
        return "netkeibaOutsideJraCohort"
    return None  # JRA records must also pass inputs() below.


def forecast(shadow):
    """No outcomes or settlement data enter ranking. Break ties by horse number."""
    horses = shadow["horses"]
    out = {}
    for name in review.SERIES:
        events = {e: {h["number"]: h["probabilitiesPct"][e][name] / 100
                      for h in horses} for e in review.FIELDS}
        win = events["win"]
        require(len(win) == len(horses) > 0, "duplicate or missing horses")
        require(all(0 <= p <= 1 for ps in events.values() for p in ps.values()),
                "invalid probability")
        pick = min(win, key=lambda n: (-win[n], n))
        out[name] = (pick, events)
    return out


def score(ps, winners):
    require(set(winners) <= ps.keys(), "unknown winner")
    errors, losses = [], []
    for n, p in ps.items():
        hit = n in winners
        errors.append((p - hit) ** 2)
        losses.append(-math.log(max(1e-15, p if hit else 1 - p)))
    return mean(errors), mean(losses)


def summarize(rows, name):
    metrics = {}
    for event, k in (("win", 1), ("top2", 2), ("top3", 3)):
        scores = [score(r["models"][name][1][event], r["finish"][:k]) for r in rows]
        metrics[event] = dict(brier=round(mean(b for b, _ in scores), 8),
                              logLoss=round(mean(l for _, l in scores), 8))
    payments = []
    expected = hits = different = 0
    for r in rows:
        pick, events = r["models"][name]
        hits += pick == r["finish"][0]
        expected += events["win"][pick]
        different += pick != r["models"]["marketOnly"][0]
        if r["receipt"] is not None:
            payments.append((r["day"], r["receipt"].get(f"{pick:02}", 0)))

    def roi(omit=None):
        # Uniform 100 yen stakes: mean yen returned equals percentage.
        amounts = [yen for day, yen in payments if day != omit]
        return round(mean(amounts), 2) if amounts else None

    return dict(events=metrics, hits=hits, expectedHits=round(expected, 3),
                differentFromMarket=different, stakeYen=len(payments)*100,
                returnedYen=sum(y for _, y in payments), roiPct=roi(),
                roiPctOmittingDay={d: roi(d) for d in sorted(set(d for d, _ in payments))})


def paired(rows):
    output = {}
    for event, k in (("win", 1), ("top2", 2), ("top3", 3)):
        dated = [(r["day"], {name: score(ps[event], r["finish"][:k])[0]
                             for name, (_, ps) in r["models"].items()}) for r in rows]
        output[event] = review.paired_day_diagnostics(dated)
    return output


def follow_up(rows, exclusions=None):
    # Fixed calendar boundary, never choose it by scanning the returns.
    later = [r for r in rows if r["day"] > CHECKPOINT]
    return dict(afterJST=CHECKPOINT, races=len(later), exclusions=dict(exclusions or {}),
                days=dict(Counter(r["day"] for r in later)),
                missingPayouts=sum(r["receipt"] is None for r in later),
                pairedBrier=paired(later) if later else {},
                models={name: summarize(later, name) for name in review.SERIES} if later else {})


def evaluate(root, audit):
    bundles = {}

    def collect(base, day, rid):
        bundles[day, rid] = review.capture.load(base, day, rid)
        return bundles[day, rid]

    # Existing evaluator validates cohort, hashes, clocks and frozen arithmetic.
    verified = review.evaluate(root, audit, load_bundle=collect)
    now = stamp(audit["generatedAtJST"])
    audited = {(r["raceDate"], r["raceID"]): r for r in audit["races"]}
    excluded = Counter()
    later_excluded = Counter()
    results, rows = {}, []
    for (day, rid), bundle in sorted(bundles.items()):
        reason = exclusion_reason(bundle["prediction"])
        if reason:
            excluded[reason] += 1
            if day > CHECKPOINT:
                later_excluded[reason] += 1
            continue
        row = audited[day, rid]
        folder = root / "reports" / day.replace("-", "")
        # Check official post, source clock and freshness with existing rules.
        p, source, _, _ = inputs(root, day, rid, now, row["inputFingerprint"])
        shadow = review._read_shadow(folder / "market_shrink_shadow_v1" / (rid + ".json"))
        review.expected_window(p, shadow)
        require(stamp(shadow["recordedAtJST"]) <= now, "shadow after audit")
        require(shadow["sourcePredictionSha256"] == review.fingerprint(p)
                and shadow["raceID"] == rid and shadow["raceDate"] == day,
                "shadow binding changed")
        models = forecast(shadow)
        if day not in results:
            results[day] = index_unique(load_rows(folder / "ResultData.json"))
        actual = results[day][day, rid]
        require(stamp(actual["resultUpdatedAtJST"]) <= now, "result after audit")
        state, finish = result_state(p, actual)
        require(state == "matched" and all(row["actualFinish"][str(n)] == k
                                           for k, n in enumerate(finish, 1)),
                "audit finish mismatch")
        receipt = pool_results(root, p, source, "win", finish, now)
        rows.append(dict(day=day, models=models, finish=finish, receipt=receipt,
                         resultDay=stamp(actual["resultUpdatedAtJST"]).date().isoformat(),
                         fingerprint=shadow["recordFingerprint"]))
    require(len(rows) + sum(excluded.values()) == verified["counts"]["pairedAuditedRaces"],
            "coverage mismatch")
    return dict(status="retrospective_diagnostic_only", auditAt=audit["generatedAtJST"],
                auditIssues=verified["qualityIssueCount"], upstream=verified["counts"],
                exclusions=dict(excluded), races=len(rows), days=dict(Counter(r["day"] for r in rows)),
                missingPayouts=sum(r["receipt"] is None for r in rows),
                followUp=follow_up(rows, later_excluded),
                research=research.analyze(rows, now.date().isoformat(), score),
                pairedBrier=paired(rows),
                cohortHash=review.fingerprint([r["fingerprint"] for r in rows]),
                models={name: summarize(rows, name) for name in review.SERIES} if rows else {})


if __name__ == "__main__":
    print(json.dumps(evaluate(ROOT, read(ROOT / "AlignedPortfolioReview.json")), indent=2))
