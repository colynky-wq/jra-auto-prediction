"""Measure fixed underdog odds bands and audit availability of two pre-race price times."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import timedelta
import json
from pathlib import Path

import pandas as pd

import formal_portfolio_capture as capture
from evaluate_longshot_top3_v2 import METHODS, aligned_candidates, verified_fresh_win_odds
from inspect_frozen_win_probabilities import official_podium
from longshot_top3_v2_runtime import model_spec, path_for, validate_record
from research_longshot_wide_odds_replay import prices, source_age
from win_odds_freshness import parse_official_datetime

BANDS = ((10, 20), (20, 50), (50, 100), (100, float("inf")))
ROOT = Path(__file__).resolve().parents[1]


def band_metrics(samples):
    out = {}
    for method in METHODS:
        frame = samples.loc[samples.model == method]
        grouped = frame.groupby(["date", "race"])
        top = frame.loc[grouped.probability.idxmax()]
        brier = grouped.loss.mean()
        out[method] = dict(races=len(brier), horses=len(frame), days=top.date.nunique(),
                           topPickHits=int(top.hit.sum()), brier=float(brier.mean()))
    return out


def evaluate(root, snapshots):
    audit = json.loads((root/"AlignedPortfolioReview.json").read_text())
    aligned = audit["aligned"]
    if (audit["projectionState"] != "verified" or aligned["countsAreCurrent"] is not True
            or audit.get("cohortLockRecoveryRequired") or len(audit["races"]) != aligned["racesObserved"]):
        raise ValueError("verified audit required")
    spec = model_spec()
    obs, support = [], Counter(twoFreshWinTimes=0, freshT10WithEarlierWinFile=0)
    blocked = {(r["raceDate"], r["raceID"]) for r in audit["quality"]["resultExclusions"]}
    for r in audit["races"]:
        day, rid = r["raceDate"], r["raceID"]
        if r["resultState"] != "matched" or (day,rid) in blocked:
            continue
        book = capture.load(root,day,rid)
        if book["fingerprint"] != r["inputFingerprint"]:
            raise ValueError("formal capture differs from audit")
        race = book["prediction"]
        fresh, _ = verified_fresh_win_odds(race)
        support["matchedFormal"] += 1
        home = snapshots/"reports"/day.replace("-","")
        file = home/"EarlyPredictionData.json"
        if file.is_file():
            data = json.loads(file.read_text())
            if data.get("raceDate") != day:
                raise ValueError("early file date mismatch")
            early_races = [(snapshot, early) for stage, snapshot in data.get("snapshots",{}).items()
                           for early in snapshot.get("races", []) if early.get("raceID") == rid]
            if early_races:
                support["withEarlierWinFile"] += 1
                support["freshT10WithEarlierWinFile"] += int(fresh)
            for snapshot, early in early_races:
                evidence = early.get("winOddsFreshness") or {}
                curr = race.get("winOddsFreshness") or {}
                if not fresh or not all(
                    evidence.get(k) for k in ("sourceUpdatedAtJST", "receivedAtJST", "freshnessStatus")
                ):
                    continue
                orig = capture.stamp(evidence["sourceUpdatedAtJST"])
                recv = capture.stamp(evidence["receivedAtJST"])
                saved = capture.stamp(snapshot["capturedAtJST"])
                t10 = capture.stamp(race["capturedAtJST"])
                old_roster = sorted((h["number"],h["name"]) for h in early["horses"])
                curr_roster = sorted((h["number"],h["name"]) for h in race["horses"])
                if (early.get("raceDate") == day and early.get("startTime") == race["startTime"]
                        and evidence["freshnessStatus"] == "verified_within_30m"
                        and 0 <= (recv-orig).total_seconds() <= 1800
                        and 0 <= (saved-orig).total_seconds() <= 1800
                        and recv <= saved < t10 and orig < capture.stamp(curr["sourceUpdatedAtJST"])
                        and old_roster == curr_roster):
                    support["twoFreshWinTimes"] += 1
                    break
        if not fresh:
            continue
        path = path_for(snapshots, day, rid)
        if not path.is_file():
            support["withoutFrozenV2"] += 1
            continue
        candidate = json.loads(path.read_text())
        validate_record(candidate, day, rid, spec)
        field = aligned_candidates(race,candidate)
        try:
            podium = official_podium(r["actualFinish"],[h["number"] for h in race["horses"]],3,rid)
        except ValueError as exc:
            if "ambiguous podium dead heat" not in str(exc):
                raise
            podium = None
        if podium is None:
            continue
        odds = {h["number"]: h["odds"] for h in race["horses"]}
        for horse in field:
            hit = int(horse["number"] in podium)
            for model, key in METHODS.items():
                p = horse[key]/100
                obs.append(dict(date=day,race=rid,horse=horse["number"],odds=odds[horse["number"]],
                                hit=hit,model=model,probability=p,loss=(p-hit)**2))
    if not obs:
        raise ValueError("no verified fresh aligned observations")
    samples = pd.DataFrame(obs).sort_values(["date","race","horse"]).reset_index(drop=True)
    report = {"auditGeneratedAtJST":audit["generatedAtJST"], "winMovementCoverage":dict(support),
              "allQualifying":band_metrics(samples), "oddsBands":{}}
    for low,high in BANDS:
        band = samples.loc[samples.odds.ge(low) & samples.odds.lt(high)]
        if not band.empty:
            report["oddsBands"][f"{low:g}to{high:g}"] = band_metrics(band)
    report["odds10to50"] = band_metrics(samples.loc[samples.odds.ge(10) & samples.odds.lt(50)])
    report["wideMovementCoverage"] = wide_coverage(root,snapshots)
    return report


def wide_coverage(root, snapshots):
    counts = Counter()
    for path in sorted(root.glob("reports/*/wide_odds_live10/*.json")):
        counts["t10Files"] += 1
        try:
            current = json.loads(path.read_text())
            day, rid = current["raceDate"],current["raceID"]
            if (day.replace("-","") != path.parents[1].name or rid != path.stem
                    or current["apiType"] != 5 or current["apiStatus"] != "middle"
                    or current["frozenAtFirstSuccessfulCapture"] is not True):
                raise ValueError("T-10 identity mismatch")
            clock = capture.window(day,current["startTime"],current["capturedAtJST"])
            age = source_age(current,clock)
            price = prices(current)
        except (ValueError, KeyError, OSError, TypeError):
            counts["invalidT10"] += 1
            continue
        fresh = age <= 1800
        counts["freshT10" if fresh else "staleT10"] += 1
        other = snapshots/"reports"/day.replace("-","")/"wide_odds"/path.name
        if not other.is_file():
            counts["missingEarlier"] += 1
            continue
        try:
            first = json.loads(other.read_text())
            received = capture.stamp(first["capturedAtJST"])
            if (any(first[key] != current[key] for key in ("raceDate","raceID","startTime"))
                    or first["apiStatus"] != "middle" or first["apiType"] != 5
                    or first["frozenAtFirstSuccessfulCapture"] is not True
                    or not received < clock):
                raise ValueError("earlier identity or clock mismatch")
            first_price = prices(first)
            if first_price.keys() != price.keys():
                raise ValueError("pair roster changed")
            old = parse_official_datetime(first["officialDatetime"])
            new = parse_official_datetime(current["officialDatetime"])
            if old > received or old.date().isoformat() != day:
                raise ValueError("earlier source clock mismatch")
        except (ValueError, KeyError, OSError, TypeError):
            counts["unusableEarlier"] += 1
            continue
        counts["sameRosterAndOrderedReceipts"] += 1
        if old < new:
            counts["distinctOrderedSourceTimes"] += 1
            if fresh and received-old <= timedelta(minutes=30):
                counts["twoFreshWideTimes"] += 1
    return {**{"twoFreshWideTimes":0}, **counts}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audited-root", type=Path, required=True)
    parser.add_argument("--snapshot-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(args.audited_root,args.snapshot_root)
    args.output.write_text(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False)+"\n")
