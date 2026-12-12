"""Walk-forward Wide price diagnostics. Decisions are offline replays only."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

import formal_portfolio_capture as capture
from aligned_portfolio_review import read, wide_results
from inspect_frozen_win_probabilities import official_podium
from jra_wide_pilot import CAPTURE_NAME, frozen_models, validate_capture
from jra_wide_research_archive import verify_snapshot
from longshot_top3_v2_runtime import path_for
from research_longshot_wide_joint import joint
from research_longshot_wide_coherent import outcome_probabilities, pair_marginals
from research_longshot_wide_odds_replay import frozen_coherent_field, legacy_inputs, prices, source_age
from research_wide_two_price import propose
from train_longshot_top3 import odds_underdog
from win_odds_freshness import MAX_AGE

EVAL_DAYS = ("2026-11-23", "2026-11-30", "2026-12-05", "2026-12-06")
FEATURES = ["logLow", "logSpread", "logRelative", "size"]


def make_features(race, quotes):
    horses = sorted(race["horses"], key=lambda h: h["number"])
    weights = 1 / np.array([h["odds"] for h in horses], dtype=float)
    market = joint(weights)
    numbers = [h["number"] for h in horses]
    left, right = np.triu_indices(len(numbers), 1)
    keys = [(numbers[i], numbers[j]) for i, j in zip(left, right, strict=True)]
    if set(keys) != set(quotes):
        raise ValueError("incomplete pair coverage")
    low, high = np.array([quotes[pair] for pair in keys]).T
    frame = pd.DataFrame(dict(day=race["raceDate"], raceID=race["raceID"], pair=keys,
                              low=low, high=high, size=len(numbers), logLow=np.log(low),
                              logSpread=np.log(high/low), logRelative=np.log(market[left, right]*low)))
    if not np.isfinite(frame[FEATURES]).all().all():
        raise ValueError("invalid market probabilities")
    return frame


def train(winners, day):
    if winners.empty or not winners.day.lt(day).all() or not winners.actual.gt(0).all():
        raise ValueError("training requires earlier settled winning pairs")
    x = winners[FEATURES].to_numpy(float)
    y = np.log(winners.actual.to_numpy() / winners.low.to_numpy())
    mean = x.mean(axis=0)
    scale = np.maximum(x.std(axis=0), 1e-8)
    standard = (x-mean)/scale
    beta = np.linalg.solve(standard.T @ standard + 10*np.eye(x.shape[1]), standard.T @ (y-y.mean()))
    return dict(asOf=day, latestTrainingDay=winners.day.max(), races=winners.raceID.nunique(),
                pairs=len(winners), mean=mean.tolist(), scale=scale.tolist(),
                intercept=float(y.mean()), coefficients=beta.tolist())


def predict(features, model):
    if not features.day.eq(model["asOf"]).all() or model["latestTrainingDay"] >= model["asOf"]:
        raise ValueError("incompatible prediction date")
    x = (features[FEATURES].to_numpy(float)-model["mean"])/model["scale"]
    ratio = np.exp(model["intercept"] + x @ model["coefficients"])
    result = features.copy()
    result["mid"] = (features.low+features.high)/2
    result["constant"] = features.low*np.exp(model["intercept"])
    result["regression"] = features.low*ratio
    result["conservative"] = np.maximum(1, np.minimum(features.low, result.regression))
    return result


def historical(book, now):
    audit = read(book/"AlignedPortfolioReview.json")
    if (audit["projectionState"] != "verified" or audit["aligned"]["countsAreCurrent"] is not True
            or audit.get("cohortLockRecoveryRequired") or len(audit["races"]) != audit["aligned"]["racesObserved"]):
        raise ValueError("verified audit required")
    excluded = {(r["raceDate"], r["raceID"]) for r in audit["quality"]["resultExclusions"]}
    events, outcomes = {}, []
    for row in audit["races"]:
        day, rid = row["raceDate"], row["raceID"]
        if row["resultState"] != "matched" or (day, rid) in excluded:
            continue
        path = capture.path_for(book, day, rid)
        race, raw, clock = legacy_inputs(book, path, day, rid, now)
        if len(race["horses"]) < 8:
            continue
        if read(path)["fingerprint"] != row["inputFingerprint"] or rid in events:
            raise ValueError("invalid or duplicate input")
        if source_age(raw, clock) <= MAX_AGE.total_seconds():
            raise ValueError("expected older Wide source")
        features = make_features(race, prices(raw))
        numbers = [h["number"] for h in race["horses"]]
        podium = official_podium(row["actualFinish"], numbers, 3, rid)
        payments = wide_results(book, race, podium)
        if not payments:
            raise ValueError("missing outcome evidence")
        actual = {(a,b): payments[f"{a:02}{b:02}"][1] for a,b in features.pair}
        win = features[features.pair.map(actual) > 0].copy()
        if len(win) != 3:
            raise ValueError("expected three paying pairs")
        win["actual"] = win.pair.map(actual)/100
        outcomes.append(win)
        events[rid] = (race, features, actual)
    winners = pd.concat(outcomes, ignore_index=True)
    if len(events) != 202 or winners.raceID.nunique() != 202:
        raise ValueError("archive coverage changed")
    return winners, events


def assess(winners):
    metrics = {}
    for key in ("low", "mid", "constant", "regression", "conservative"):
        values = winners[key]
        metrics[key] = dict(meanAbsoluteLogError=float(np.abs(np.log(values/winners.actual)).mean()),
                            meanAbsoluteYenError=float((values-winners.actual).abs().mean()*100),
                            overestimates=int((values > winners.actual+1e-10).sum()))
    return dict(races=winners.raceID.nunique(), pairs=len(winners), metrics=metrics,
                belowLow=int((winners.actual < winners.low).sum()),
                aboveHigh=int((winners.actual > winners.high).sum()),
                medianChangePct=float(100*((winners.actual/winners.low).median()-1)))


def decide(race, saved, features, model, official=None):
    horses = sorted(race["horses"], key=lambda h: h["number"])
    short = odds_underdog([h["popularity"] for h in horses], [h["odds"] for h in horses])
    field, numbers = frozen_coherent_field(race, horses, short, saved)
    plans = {}
    for key in ("low", "conservative"):
        quotes = {key_pair: (price, high) for key_pair, price, high in
                  zip(features.pair, features[key], features.high, strict=True)}
        plans[key] = propose(field, numbers, quotes, model)
    if official is not None:
        plans["official"] = propose(field, numbers, official, model)
        q = pair_marginals(field, outcome_probabilities(field, model))
        for_pair = dict(zip(map(tuple, numbers), q, strict=True))
        for plan in plans.values():
            tickets = chosen(plan)
            if tickets:
                plan["repriced"] = float(50 * sum(for_pair[tuple(t)] * official[tuple(t)][0]
                                                   for t in tickets))
    return plans


def chosen(plan):
    selected = plan["plans"]["replace"]
    return sorted(selected["pairs"]) if selected else []


def score_decisions(rows):
    result = {}
    for variant in ("low", "conservative"):
        played = [r for r in rows if r[variant]]
        total = sum(r[variant+"Yen"] for r in played)
        n = len(played)
        hits = sum(r[variant+"Yen"] > 0 for r in played)
        result[variant] = dict(played=n, hits=hits, hitPct=100*hits/n if n else None,
                               stake=200*n, paid=total, net=total-200*n, roiPct=total/(2*n) if n else None)
    result["dropped"] = sum(bool(r["low"]) and not r["conservative"] for r in rows)
    result["changed"] = sum(bool(r["conservative"]) and r["low"] != r["conservative"] for r in rows)
    result["sameRaceDeltaYen"] = sum(r["conservativeYen"]-r["lowYen"] for r in rows if r["conservative"])
    return result


def replay(winners, events, snapshots, model):
    models, predictions, rows = {}, [], []
    for day in EVAL_DAYS:
        current = winners[winners.day == day]
        spec = train(winners[winners.day < day], day)
        models[day] = spec
        predictions.append(predict(current, spec))
        for rid in current.raceID.unique():
            race, features, pay = events[rid]
            saved = read(path_for(snapshots, day, rid))
            capture.window(day, race["startTime"], saved["recordedAtJST"])
            forecasts = decide(race, saved, predict(features, spec), model)
            entry = dict(day=day, raceID=rid, qualified=forecasts["low"]["entry"])
            for key, plan in forecasts.items():
                entry[key] = chosen(plan)
                entry[key+"Yen"] = sum(pay[tuple(pair)] for pair in entry[key]) if entry[key] else None
            if entry["conservative"] and not entry["low"]:
                raise ValueError("discount cannot create a new eligible race")
            rows.append(entry)
    if len(rows) != 80:
        raise ValueError("unexpected decision sample")
    return models, pd.concat(predictions, ignore_index=True), rows


def paired_sources(root, model, spec):
    day = spec["asOf"]
    folder = root/"reports"/day.replace("-", "")
    rows, comparisons = [], []
    for path in sorted((folder/"jra_wide_pilot").glob("*/"+CAPTURE_NAME)):
        item = validate_capture(read(path), day)
        race = item["prediction"]
        rid = race["raceID"]
        if rid != path.parent.name or item["officialWide"] is None:
            raise ValueError("expected a verified official snapshot")
        saved = read(path_for(root, day, rid))
        bundle = read(capture.path_for(root, day, rid))
        legacy = folder/"wide_odds_live10"/(rid+".json")
        raw = read(legacy)
        if (bundle["fingerprint"] != capture.digest({k:v for k,v in bundle.items() if k != "fingerprint"})
                or bundle["prediction"] != race or saved["recordFingerprint"] != item["longshotFingerprint"]
                or hashlib.sha256(legacy.read_bytes()).hexdigest() != bundle["sources"][legacy.relative_to(root).as_posix()]
                or raw["apiStatus"] != "middle" or raw["apiType"] != 5
                or raw["frozenAtFirstSuccessfulCapture"] is not True
                or any(raw[k] != race[k] for k in ("raceID", "raceDate", "startTime"))):
            raise ValueError("price sources not aligned")
        capture.window(day, race["startTime"], raw["capturedAtJST"])
        decision = max(capture.window(day, race["startTime"], t) for t in
                       (bundle["recordedAtJST"], saved["recordedAtJST"], item["recordedAtJST"]))
        age = source_age(raw, decision)
        fresh_age = verify_snapshot(item["officialWide"], day.replace("-", ""), rid, decision)
        if age <= MAX_AGE.total_seconds():
            raise ValueError("expected older feed for price comparison")
        fresh = prices(item["officialWide"])
        features = predict(make_features(race, prices(raw)), spec)
        plans = decide(race, saved, features, model, fresh)
        record = dict(raceID=rid, qualified=plans["low"]["entry"], oldAge=age,
                      freshAge=fresh_age, fingerprint=item["fingerprint"])
        for key, plan in plans.items():
            record[key] = chosen(plan)
            if record[key]:
                ticket = plan["plans"]["replace"]
                record[key+"Estimate"] = ticket["predictedLowerPct"]
                record[key+"AtOfficialLow"] = plan["repriced"]
        rows.append(record)
        compare = features[["raceID", "pair", "low", "conservative"]].copy()
        compare["official"] = [fresh[p][0] for p in compare.pair]
        comparisons.append(compare)
    if len(rows) != 16:
        raise ValueError("paired-source panel differs")
    all_pairs = pd.concat(comparisons, ignore_index=True)
    report = dict(races=len(rows), pairs=len(all_pairs), qualified=sum(r["qualified"] for r in rows),
                  selected={key: sum(bool(r[key]) for r in rows) for key in ("low", "conservative", "official")})
    for key in ("low", "conservative"):
        errors = np.abs(np.log(all_pairs[key]/all_pairs.official))
        played = [r for r in rows if r[key]]
        report[key] = dict(meanRaceAbsoluteLogError=float(errors.groupby(all_pairs.raceID).mean().mean()),
                           meanInitialPct=float(np.mean([r[key+"Estimate"] for r in played])) if played else None,
                           meanRepricedPct=float(np.mean([r[key+"AtOfficialLow"] for r in played])) if played else None,
                           stillAtLeast100=sum(r[key+"AtOfficialLow"] >= 100 for r in played),
                           onlyOld=sum(bool(r[key]) and not r["official"] for r in rows),
                           onlyOfficial=sum(bool(r["official"]) and not r[key] for r in rows),
                           sameSelectedCard=sum(bool(r[key]) and r[key]==r["official"] for r in rows),
                           differentSelectedCard=sum(bool(r[key]) and bool(r["official"])
                                                     and r[key]!=r["official"] for r in rows))
    return report, rows


def main(book, snapshots, pilot, output):
    model = frozen_models()["coherentV2"]
    winners, events = historical(book, datetime.now(capture.JST))
    models, predictions, rows = replay(winners, events, snapshots, model)
    today = train(winners, "2026-12-12")
    models[today["asOf"]] = today
    comparison, fresh_rows = paired_sources(pilot, model, today)
    result = dict(archive=dict(races=len(events), paidPairs=len(winners)),
                  rolling=assess(predictions), policy=score_decisions(rows),
                  perDay={day: assess(group) for day, group in predictions.groupby("day")},
                  comparison=comparison, features=FEATURES, models=models)
    output.mkdir(parents=True, exist_ok=True)
    for name, data in (("report", result), ("paired_sources", fresh_rows), ("decisions", rows)):
        (output/(name+".json")).write_text(json.dumps(data, indent=2, allow_nan=False)+"\n")
    predictions[["day","raceID","pair","low","high","actual","constant","regression","conservative"]].to_csv(
        output/"prices.csv", index=False, float_format="%.8f")
    print(json.dumps({k:v for k,v in result.items() if k not in ("perDay","models")}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("book", "snapshots", "pilot", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    main(**vars(parser.parse_args()))
