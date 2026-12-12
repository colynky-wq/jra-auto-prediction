"""Offline Wide entry experiment with 2025 reference medians and fixed pair ranks."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

import formal_portfolio_capture as capture
from aligned_portfolio_review import read, wide_results
from evaluate_longshot_top3_v2 import verified_fresh_win_odds
from inspect_frozen_win_probabilities import official_podium
from jra_wide_pilot import CAPTURE_NAME, frozen_models, validate_capture
from longshot_top3_v2_runtime import path_for
from research_longshot_wide_coherent import (
    build_races, fit, outcome_probabilities, pair_marginals, probability_of_any,
)
from research_longshot_wide_odds_replay import frozen_coherent_field, prices
from train_longshot_top3 import odds_underdog


HISTORY = "longshot_wide_portfolio_selection/portfolio_verified_payouts_2026.csv"
T10 = "longshot_wide_portfolio_t10/tickets_t10.csv"
DIGESTS = {
    HISTORY: "e9643d141f080c6f428ff6c8a95ad6d2dd3d133b4588e7694457eaa6bf374026",
    T10: "1237ef51520bb61485e6be8b86686be1b727183bcf4bbe2dbd614fd641069d91",
}


def reference(artifact, path):
    file = artifact/path
    if hashlib.sha256(file.read_bytes()).hexdigest() != DIGESTS[path]:
        raise ValueError("unexpected ticket data")
    table = pd.read_csv(file, dtype={"raceID": str})
    fixed = table[(table.model == "coherentV2") & (table.policy == "pairRank")]
    if (not fixed.hit.eq(fixed.payout > 0).all() or not np.isfinite(fixed.payout).all()
            or (fixed.payout < 0).any() or (fixed.payout % 1 != 0).any()):
        raise ValueError("invalid settlement")
    return {rid: part.sort_values("ticket") for rid, part in fixed.groupby("raceID")}


def cards(field, pairs, model):
    """pairs must correspond to the candidate edges, in their original order."""
    outcomes = outcome_probabilities(field, model)
    market = outcome_probabilities(field, {"spec": "market"})
    pool = field.candidate_edges
    q = pair_marginals(field, outcomes)[pool]
    baseline = pair_marginals(field, market)[pool]
    if len(pool) < 3 or len(pairs) != len(pool) or (baseline <= 0).any():
        raise ValueError("invalid candidate set")
    rank = np.argsort(-q, kind="stable")[:3]
    result = []
    for k in (2, 3):
        selected = rank[:k]
        chance = probability_of_any(field.edges, outcomes, pool[selected])
        ratio = float(np.mean(q[selected] / baseline[selected]))
        if not 0 < chance <= 1 or not np.isfinite(ratio):
            raise ValueError("invalid card forecast")
        result.append(dict(k=k, chance=chance, relative=ratio, probabilities=q[selected].tolist(),
                           tickets=[tuple(map(int, pair)) for pair in pairs[selected]]))
    return result


def snapshot_cards(race, saved, model):
    horses = sorted(race["horses"], key=lambda h: h["number"])
    outsiders = odds_underdog([h["popularity"] for h in horses], [h["odds"] for h in horses])
    field, pairs = frozen_coherent_field(race, horses, outsiders, saved)
    return cards(field, pairs[field.candidate_edges], model), pairs


def check_reference(card, original, day):
    # The top two can swap on a rounding tie. Check each stake's exact
    # unordered ticket set and match probabilities by horse pair.
    archived = list(zip(original.a, original.b, strict=True))
    probabilities = dict(zip(archived, original.pairProbability, strict=True))
    if (original.ticket.tolist() != [1, 2, 3] or not original.date.eq(day).all()
            or any(set(card["tickets"][:k]) != set(archived[:k]) for k in (2, 3))
            or not np.allclose(card["probabilities"], [probabilities[pair] for pair in card["tickets"]],
                               atol=1e-10, rtol=0)
            or not np.allclose(card["chance"], original.probabilityAnyHit, atol=1e-10, rtol=0)):
        raise ValueError("archived rank card mismatch")


def thresholds(cache):
    full = pd.read_parquet(cache/"full25.parquet")
    pairs = pd.read_parquet(cache/"pairs25.parquet")
    if not pairs.date.dt.year.eq(2025).all():
        raise ValueError("reference inputs must be from 2025")
    early = pairs.date < pd.Timestamp("2025-09-01")
    training = build_races(full, pairs[early].reset_index(drop=True))
    model, = fit(training, "coherentV2", [0.001])
    later = pairs[~early].reset_index(drop=True)
    fields = build_races(full, later)
    numbers = later[["a", "b"]].to_numpy()
    rows = [card for field in fields for card in cards(field, numbers[field.pair_rows], model)]
    if len(fields) != 952:
        raise ValueError("unexpected reference panel")
    cuts = pd.DataFrame(rows).groupby("k")[["chance", "relative"]].median()
    return {str(k): row.to_dict() for k, row in cuts.iterrows()}


def apply_rule(card, cuts):
    cut = cuts[str(card["k"])]
    probability = card["chance"] >= cut["chance"]
    return dict(allRaces=True, chanceOnly=probability, both=probability and card["relative"] >= cut["relative"])


def historical(cache, model, cuts, reference_rows):
    full = pd.read_parquet(cache/"full26.parquet")
    pairs = pd.read_parquet(cache/"pairs26.parquet")
    fields = build_races(full, pairs)
    numbers = pairs[["a", "b"]].to_numpy()
    ids = pairs.raceID.to_numpy()
    actual = pairs.hit.to_numpy(bool)
    rows = []
    for field in fields:
        rid = ids[field.pair_rows[0]]
        day = field.day.date().isoformat()
        ranked = cards(field, numbers[field.pair_rows], model)
        original = reference_rows.get(rid)
        if original is not None:
            check_reference(ranked[-1], original, day)
        winners = set(map(tuple, numbers[field.pair_rows][actual[field.pair_rows]]))
        for card in ranked:
            hit = any(pair in winners for pair in card["tickets"])
            paid = None if original is None else int(original.payout.iloc[:card["k"]].sum())
            if paid is not None and (paid > 0) != hit:
                raise ValueError("archived result mismatch")
            rows.append(dict(raceID=rid, day=day, **card, **apply_rule(card, cuts), hit=hit, paid=paid))
    return pd.DataFrame(rows)


def frozen_panel(book, snapshots, model, cuts, reference_rows):
    audit = read(book/"AlignedPortfolioReview.json")
    if (audit["projectionState"] != "verified" or audit["aligned"]["countsAreCurrent"] is not True
            or audit.get("cohortLockRecoveryRequired") or len(audit["races"]) != audit["aligned"]["racesObserved"]):
        raise ValueError("verified aligned input required")
    excluded = {(r["raceDate"], r["raceID"]) for r in audit["quality"]["resultExclusions"]}
    records = {(r["raceDate"], r["raceID"]): r for r in audit["races"] if r["resultState"] == "matched"}
    rows = []
    for rid, original in reference_rows.items():
        day = original.date.iloc[0]
        row = records[day, rid]
        frozen = capture.load(book, day, rid)
        if (day, rid) in excluded or row["inputFingerprint"] != frozen["fingerprint"]:
            raise ValueError("invalid input fingerprint or excluded race")
        race = frozen["prediction"]
        ranked, _ = snapshot_cards(race, read(path_for(snapshots, day, rid)), model)
        check_reference(ranked[-1], original, day)
        fresh, _ = verified_fresh_win_odds(race)
        podium = official_podium(row["actualFinish"], [h["number"] for h in race["horses"]], 3, rid)
        payouts = wide_results(book, race, podium)
        amounts = [payouts[f"{a:02d}{b:02d}"][1] for a, b in ranked[-1]["tickets"]]
        verified = dict(zip(ranked[-1]["tickets"], amounts, strict=True))
        if any(verified[(t.a, t.b)] != t.payout for t in original.itertuples()):
            raise ValueError("frozen settlement differs from source")
        for card in ranked:
            paid = sum(amounts[:card["k"]])
            rows.append(dict(raceID=rid, day=day, **card, **apply_rule(card, cuts),
                             fresh=bool(fresh), hit=paid > 0, paid=paid))
    return pd.DataFrame(rows)


def official_quotes(pilot, model, cuts):
    folder = pilot/"reports/20261212/jra_wide_pilot"
    rows = []
    for path in sorted(folder.glob("*/" + CAPTURE_NAME)):
        record = validate_capture(read(path), "2026-12-12")
        race = record["prediction"]
        rid = race["raceID"]
        if path.parent.name != rid:
            raise ValueError("pilot ID mismatch")
        saved = read(path_for(pilot, race["raceDate"], rid))
        if saved["recordFingerprint"] != record["longshotFingerprint"]:
            raise ValueError("pilot model input mismatch")
        ranked, pairs = snapshot_cards(race, saved, model)
        archived = record["probabilityCards"]["coherentV2/pairRank"]
        if (ranked[-1]["tickets"] != [(p["a"], p["b"]) for p in archived["tickets"]]
                or abs(ranked[-1]["chance"] - archived["probabilityAnyHit"]) > 1e-10):
            raise ValueError("pilot card mismatch")
        quotes = prices(record["officialWide"]) if record["officialWide"] is not None else {}
        if quotes and set(quotes) != set(map(tuple, pairs)):
            raise ValueError("incomplete pilot quotes")
        for card in ranked:
            estimate = [None, None]
            if quotes:
                odds = np.array([quotes[pair] for pair in card["tickets"]])
                estimate = 100 * np.asarray(card["probabilities"]) @ odds / card["k"]
            rows.append(dict(raceID=rid, **card, **apply_rule(card, cuts), lowPct=estimate[0],
                             highPct=estimate[1], fingerprint=record["fingerprint"]))
    return pd.DataFrame(rows)


def summary(frame, kind):
    report = {}
    for k, group in frame.groupby("k"):
        for rule in ("allRaces", "chanceOnly", "both"):
            chosen = group[group[rule]]
            n = len(chosen)
            item = dict(total=len(group), entered=n, skipped=len(group)-n, coveragePct=100*n/len(group))
            item["meanPredictedHitPct"] = 100 * float(chosen.chance.mean()) if n else None
            if kind == "quote":
                quoted = chosen.dropna(subset=["lowPct", "highPct"])
                item.update(quoted=len(quoted), meanLowerPct=float(quoted.lowPct.mean()) if len(quoted) else None,
                            meanUpperPct=float(quoted.highPct.mean()) if len(quoted) else None,
                            lowerAtLeast100=int(quoted.lowPct.ge(100).sum()))
            else:
                hits = int(chosen.hit.sum())
                item.update(hits=hits, hitPct=100*hits/n if n else None,
                            hitPctAllOpportunities=100*hits/len(group))
                if kind == "settled":
                    if group.paid.isna().any() or not group.paid.gt(0).eq(group.hit).all():
                        raise ValueError("missing or inconsistent payouts")
                    stake = n*int(k)*100
                    total = int(chosen.paid.sum())
                    item.update(stake=stake, payout=total, net=total-stake,
                                roiPct=100*total/stake if stake else None,
                                zeroLargestPct=100*(total-int(chosen.paid.max()))/stake if stake else None,
                                profitable=int(chosen.paid.gt(k*100).sum()))
            report[f"{k}/{rule}"] = item
    return report


def main(cache, artifact, book, snapshots, pilot, output):
    output.mkdir(exist_ok=True, parents=True)
    cuts = thresholds(cache)
    (output/"thresholds.json").write_text(json.dumps(cuts, indent=2, allow_nan=False)+"\n")
    model = frozen_models()["coherentV2"]
    past = historical(cache, model, cuts, reference(artifact, HISTORY))
    frozen = frozen_panel(book, snapshots, model, cuts, reference(artifact, T10))
    quoted = official_quotes(pilot, model, cuts)
    settled = past.dropna(subset=["paid"])
    separate = settled[~settled.raceID.isin(frozen.raceID)].copy()
    sizes = [df.raceID.nunique() for df in (past, settled, separate, frozen, quoted)]
    if sizes != [2829, 336, 314, 80, 14]:
        raise ValueError(f"fixed panels changed {sizes}")
    if any(df.duplicated(["raceID", "k"]).any() or len(df) != 2*count
           for df, count in zip((past, settled, separate, frozen, quoted), sizes, strict=True)):
        raise ValueError("expected exactly one two- and three-ticket plan per race")
    result = dict(thresholds=cuts, historical=summary(past, "hits"), disjointPaid=summary(separate, "settled"),
                  t10=summary(frozen, "settled"), freshT10=summary(frozen[frozen.fresh], "settled"),
                  omitDay={day: summary(frozen[frozen.day != day], "settled") for day in sorted(frozen.day.unique())},
                  official=summary(quoted, "quote"), sources=DIGESTS)
    (output/"results.json").write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")
    frozen.to_csv(output/"t10.csv", index=False)
    separate[["day", "raceID", "k", "chance", "relative", "chanceOnly", "both", "paid"]].to_csv(
        output/"history.csv", index=False, float_format="%.12f")
    quoted.to_csv(output/"official.csv", index=False)
    print(json.dumps({k:v for k,v in result.items() if k not in ("omitDay", "sources")}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("cache", "artifact", "book", "snapshots", "pilot", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    main(**vars(parser.parse_args()))
