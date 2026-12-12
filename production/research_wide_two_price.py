"""Offline Wide pair selection with frozen entry thresholds and real price ranges."""
import argparse
from collections import Counter
import csv
from datetime import datetime
import hashlib
from itertools import combinations
import json
from pathlib import Path

import numpy as np

import formal_portfolio_capture as capture
from aligned_portfolio_review import read, wide_results
from all_bet_baseline import result_state
from build_bet_research_data import checked_results
from jra_wide_pilot import CAPTURE_NAME, frozen_models, validate_capture
from longshot_top3_v2_runtime import path_for
from research_longshot_wide_coherent import outcome_probabilities, pair_marginals, probability_of_any
from research_longshot_wide_odds_replay import frozen_coherent_field, legacy_inputs, prices, source_age
from train_longshot_top3 import odds_underdog
from win_odds_freshness import MAX_AGE

# Fixed in the 2025 calibration period (research PR 219).
MIN_CHANCE = 0.1804669269430734
MIN_RATIO = 1.0582034461484033
REFERENCE_HASH = "1237ef51520bb61485e6be8b86686be1b727183bcf4bbe2dbd614fd641069d91"
POLICIES = ("rank", "skip", "replace")


def propose(field, numbers, quotes, model):
    if set(quotes) != set(map(tuple, numbers)):
        raise ValueError("incomplete Wide prices")
    bounds = np.array([quotes[tuple(pair)] for pair in numbers])
    if not np.isfinite(bounds).all() or (bounds[:, 0] < 1).any() or (bounds[:, 1] < bounds[:, 0]).any():
        raise ValueError("invalid Wide bounds")
    outcomes = outcome_probabilities(field, model)
    q = pair_marginals(field, outcomes)
    market = pair_marginals(field, outcome_probabilities(field, {"spec": "market"}))
    pool = field.candidate_edges
    if len(pool) < 2 or (market[pool] <= 0).any():
        raise ValueError("incomplete probability panel")
    rank = pool[np.argsort(-q[pool], kind="stable")[:2]]
    chance = probability_of_any(field.edges, outcomes, rank)
    ratio = float(np.mean(q[rank] / market[rank]))
    entry = chance >= MIN_CHANCE and ratio >= MIN_RATIO
    plans = dict.fromkeys(POLICIES)
    result = dict(entry=entry, initialHitPct=100*chance, relative=ratio, plans=plans)
    if not entry:
        return result

    def describe(index):
        low, high = q[index] @ bounds[index] * 100
        return dict(pairs=numbers[index].tolist(), lowerOdds=bounds[index, 0].tolist(),
                    predictedHitPct=100*probability_of_any(field.edges, outcomes, index),
                    predictedLowerPct=float(low/2), predictedUpperPct=float(high/2))

    base = describe(rank)
    plans["rank"] = base
    if min(base["lowerOdds"]) >= 2 and base["predictedLowerPct"] >= 100:
        plans["skip"] = plans["replace"] = base
        return result

    eligible = np.sort(pool[bounds[pool, 0] >= 2])
    if len(eligible) < 2:
        return result
    # Intersections are the probabilities of both tickets winning on one podium.
    shared = np.zeros((len(q), len(q)))
    for i, j in combinations(range(3), 2):
        a, b = field.edges[:, i], field.edges[:, j]
        shared[a, b] = shared[b, a] = outcomes
    i, j = np.triu_indices(len(eligible), 1)
    left, right = eligible[i], eligible[j]
    hit = q[left] + q[right] - shared[left, right]
    expected = q * bounds[:, 0]
    reward = expected[left] + expected[right]
    feasible = np.flatnonzero((hit >= MIN_CHANCE) & (reward >= 2))
    if feasible.size:
        best = feasible[np.lexsort((feasible, -reward[feasible], -hit[feasible]))[0]]
        choice = describe(np.array([left[best], right[best]]))
        if abs(choice["predictedHitPct"] - 100*hit[best]) > 1e-9:
            raise ValueError("inconsistent union probability")
        plans["replace"] = choice
    return result


def forecast(race, saved, source, model, age, fingerprint):
    horses = sorted(race["horses"], key=lambda h: h["number"])
    short = odds_underdog([h["popularity"] for h in horses], [h["odds"] for h in horses])
    field, numbers = frozen_coherent_field(race, horses, short, saved)
    policy = propose(field, numbers, prices(source), model)
    return dict(day=race["raceDate"], raceID=race["raceID"], venue=race["venue"],
                raceNumber=race["raceNumber"], quoteAgeSeconds=age, captureFingerprint=fingerprint,
                **policy)


def official(root, snapshots, day8, model, now):
    day = datetime.strptime(day8, "%Y%m%d").date().isoformat()
    folder = root/"reports"/day8
    paths = sorted((folder/"jra_wide_pilot").glob("*/"+CAPTURE_NAME))
    if (folder/CAPTURE_NAME).exists():
        paths.append(folder/CAPTURE_NAME)
    records, rows, missing = {}, [], []
    for path in paths:
        record = validate_capture(read(path), day)
        race = record["prediction"]
        rid = race["raceID"]
        if rid in records or (path.parent != folder and path.parent.name != rid):
            raise ValueError("pilot identity mismatch")
        records[rid] = race
        if record["officialWide"] is None:
            missing.append(rid)
            continue
        saved = read(path_for(snapshots, day, rid))
        if saved["recordFingerprint"] != record["longshotFingerprint"]:
            raise ValueError("pilot snapshot mismatch")
        if capture.stamp(record["recordedAtJST"]) > now:
            raise ValueError("future pilot record")
        plan = forecast(race, saved, record["officialWide"], model,
                        record["quoteAgeSeconds"], record["fingerprint"])
        if plan["entry"]:
            original = record["probabilityCards"]["coherentV2/pairRank"]["tickets"][:2]
            if sorted(plan["plans"]["rank"]["pairs"]) != sorted([t["a"], t["b"]] for t in original):
                raise ValueError("original pilot selection differs")
        rows.append(plan)
    return records, rows, missing


def legacy(book, snapshots, reference, model, now):
    if hashlib.sha256(reference.read_bytes()).hexdigest() != REFERENCE_HASH:
        raise ValueError("unexpected reference cohort")
    with reference.open() as handle:
        cohort = {(r["date"], r["raceID"]) for r in csv.DictReader(handle)}
    audit = read(book/"AlignedPortfolioReview.json")
    if (audit["projectionState"] != "verified" or audit["aligned"]["countsAreCurrent"] is not True
            or audit.get("cohortLockRecoveryRequired") or len(audit["races"]) != audit["aligned"]["racesObserved"]):
        raise ValueError("invalid historical audit")
    valid = {(r["raceDate"], r["raceID"]): r["inputFingerprint"]
             for r in audit["races"] if r["resultState"] == "matched"}
    excluded = {(r["raceDate"], r["raceID"]) for r in audit["quality"]["resultExclusions"]}
    if len(cohort) != 80 or cohort & excluded or not cohort <= valid.keys():
        raise ValueError("unexpected frozen cohort")
    rows, records = [], {}
    for day, rid in sorted(cohort):
        path = capture.path_for(book, day, rid)
        race, source, frozen = legacy_inputs(book, path, day, rid, now)
        fingerprint = read(path)["fingerprint"]
        if fingerprint != valid[day, rid]:
            raise ValueError("unmatched T-10 fingerprint")
        saved = read(path_for(snapshots, day, rid))
        ready = max(frozen, capture.window(day, race["startTime"], saved["recordedAtJST"]))
        age = source_age(source, ready)
        if ready > now or age <= MAX_AGE.total_seconds():
            raise ValueError("expected only stale historical quotes")
        records[rid] = race
        rows.append(forecast(race, saved, source, model, age, fingerprint))
    return records, rows


def settle(root, records, rows, now):
    results = {}
    for row in rows:
        day, rid = row["day"], row["raceID"]
        if day not in results:
            path = root/"reports"/day.replace("-", "")/"ResultData.json"
            results[day] = checked_results(path, day, now)
        race = records[rid]
        state, finish = result_state(race, results[day].get((day, rid)))
        row["resultState"] = state
        if state != "matched":
            continue
        payouts = wide_results(root, race, finish)
        if not payouts:
            row["resultState"] = "awaitingPayout"
            continue
        row["resultState"] = "settled"
        row["payments"] = {}
        for name, plan in row["plans"].items():
            if plan is None:
                continue
            amounts = [payouts[f"{a:02}{b:02}"][1] for a, b in plan["pairs"]]
            below = sum(0 < pay < 100*price-1e-8 for pay, price in zip(amounts, plan["lowerOdds"], strict=True))
            row["payments"][name] = dict(paid=sum(amounts), winningPairs=sum(x > 0 for x in amounts),
                                         belowQuotedLow=below)


def attribution(rows):
    """Separate changes in tickets from savings on skipped races."""
    retained = [r for r in rows if r["plans"]["replace"]]
    changed = [r for r in retained if r["plans"]["skip"] is None]
    skipped = [r for r in rows if r["entry"] and not r["plans"]["replace"]]
    report = {"retained": len(retained), "changed": len(changed), "dropped": len(skipped)}
    for key in ("rank", "replace"):
        plans = [r["plans"][key] for r in retained]
        report[key] = {
            metric: sum(p[metric] for p in plans)/len(plans) if plans else None
            for metric in ("predictedHitPct", "predictedLowerPct")
        }
    report["lowerStillBreakEvenAt5PctDecline"] = sum(
        r["plans"]["replace"]["predictedLowerPct"] * 0.95 >= 100 for r in retained)
    if any(r["entry"] for r in rows) and all(r["resultState"] == "settled" for r in rows if r["entry"]):
        report["substitutionDeltaYen"] = sum(
            r["payments"]["replace"]["paid"] - r["payments"]["rank"]["paid"] for r in changed)
        report["avoidedStakeYen"] = len(skipped) * 200
        report["missedPayoutYen"] = sum(r["payments"]["rank"]["paid"] for r in skipped)
    return report


def summarize(rows):
    report = {}
    for name in POLICIES:
        orders = [r for r in rows if r["plans"][name] is not None]
        payments = [r["payments"][name] for r in orders if r["resultState"] == "settled"]
        pending = sum(r["resultState"] in ("awaiting_results", "awaitingPayout") for r in orders)
        stake = 200*len(payments)
        total = sum(r["paid"] for r in payments)
        hits = sum(r["paid"] > 0 for r in payments)
        report[name] = dict(entered=len(orders), skipped=len(rows)-len(orders), settled=len(payments),
                            pending=pending, excluded=len(orders)-len(payments)-pending,
                            hitCount=hits if stake else None,
                            hitPct=100*hits/len(payments) if stake else None,
                            stakeYen=stake, payoutYen=total if stake else None,
                            netYen=total-stake if stake else None, roiPct=100*total/stake if stake else None,
                            profitable=sum(r["paid"] > 200 for r in payments) if stake else None,
                            winningPairs=sum(r["winningPairs"] for r in payments) if stake else None,
                            belowQuotedLow=sum(r["belowQuotedLow"] for r in payments) if stake else None)
        for metric in ("predictedHitPct", "predictedLowerPct", "predictedUpperPct"):
            report[name][metric] = sum(r["plans"][name][metric] for r in orders)/len(orders) if orders else None
    return dict(races=len(rows), entry=sum(r["entry"] for r in rows),
                ageSeconds=[min(r["quoteAgeSeconds"] for r in rows), max(r["quoteAgeSeconds"] for r in rows)]
                if rows else None, resultStates=dict(Counter(r["resultState"] for r in rows)),
                policies=report, attribution=attribution(rows))


def run(book, snapshots, reference, pilot, output, day):
    now = datetime.now(capture.JST)
    model = frozen_models()["coherentV2"]
    docs = {}
    for label, root, inputs, date in (("priorOfficial", book, snapshots, "20261205"),
                                      ("currentOfficial", pilot, pilot, day)):
        records, rows, missing = official(root, inputs, date, model, now)
        settle(root, records, rows, now)
        docs[label] = dict(summary=summarize(rows), missingQuote=missing, rows=rows)
    records, rows = legacy(book, snapshots, reference, model, now)
    settle(book, records, rows, now)
    if any(r["resultState"] != "settled" for r in rows):
        raise ValueError("historical settlement coverage differs")
    docs["staleDiagnostic"] = dict(summary=summarize(rows), rows=rows)
    output.mkdir(parents=True, exist_ok=True)
    for key, value in docs.items():
        (output/(key+".json")).write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)+"\n")
        print(key, json.dumps(value["summary"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("book", "snapshots", "reference", "pilot", "output"):
        parser.add_argument("--"+arg, type=Path, required=True)
    parser.add_argument("--day", default="20261212")
    run(**vars(parser.parse_args()))
