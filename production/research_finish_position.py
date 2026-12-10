"""Estimate position-specific market sensitivity and replay immutable T-10 forecasts."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize_scalar
from scipy.special import logsumexp, xlogy

import formal_portfolio_capture as capture

ROOT = Path(__file__).resolve().parents[1]
TRAIN_END = 2023
SEED = 20261210
EVENTS = ("top3", "longshotTop3", "wide", "longshotWide")
BINS = np.array([0, .01, .025, .05, .1, .2, .3, .5, 1.000001])


def history_fields(path, filters=None):
    d = pd.read_parquet(path, filters=filters).sort_values(["レースID", "馬番"])
    total = d["レースID"].nunique()
    if d.duplicated(["レースID", "馬番"]).any():
        raise ValueError("duplicate runner")
    races = []
    cols = ["馬番", "単勝オッズ", "着順", "人気"]
    for rid, rows in d.groupby("レースID", sort=False):
        n = len(rows)
        if n < 8 or rows["障害"].any() or not rows["頭数"].eq(n).all():
            continue
        numbers, odds, ranks, popularity = rows[cols].to_numpy(float).T
        # Require validated complete fields in historical results (including finishers).
        if (not np.isfinite([odds, ranks, popularity]).all() or (odds < 1).any()
                or (ranks < 1).any() or (ranks > n).any() or (ranks != ranks.astype(int)).any()
                or any((ranks == k).sum() != 1 for k in (1, 2, 3))):
            continue
        day = rows["日付"].iloc[0].date().isoformat()
        races.append((str(rid), day, numbers.astype(int), odds, ranks, popularity))
    return races, int(total), len(d)


def fit_powers(fields):
    """Conditional log likelihood for rank k, removing the actual earlier finishers."""
    fitted, objectives = [], []
    for stage in (1, 2, 3):
        logits = np.full((len(fields), max(len(row[3]) for row in fields)), -np.inf)
        observed = np.empty(len(fields))
        for i, (_, _, _, odds, ranks, _) in enumerate(fields):
            values = -np.log(odds)
            observed[i] = values[ranks == stage].item()
            logits[i, :len(odds)] = np.where(ranks >= stage, values, -np.inf)

        def nll(power, logits=logits, observed=observed):
            return float(np.mean(logsumexp(power * logits, axis=1) - power * observed))

        objectives.append(nll)
        fitted.append(optimum(nll))
    common = optimum(lambda a: sum(f(a) for f in objectives))
    return {"marketPL": [1.] * 3, "commonPower": [common] * 3, "stagePower": fitted}


def optimum(loss):
    res = minimize_scalar(loss, method="bounded", bounds=(.2, 2.5), options={"xatol": 1e-8})
    if not res.success or not .201 < res.x < 2.499:
        raise ValueError("unstable estimate or boundary optimum")
    return float(res.x)


def probabilities(odds, powers):
    """Marginalize exact ordered podium probabilities, without independence assumptions."""
    a, b, c = np.power(odds[None, :], -np.asarray(powers)[:, None])
    first = a / a.sum()
    second = b[None, :] / (b.sum() - b[:, None])
    np.fill_diagonal(second, 0)
    denom = c.sum() - c[:, None] - c[None, :]
    np.fill_diagonal(denom, 1)
    ordered = (first[:, None] * second / denom)[:, :, None] * c[None, None, :]
    inds = np.arange(len(odds))
    ordered[inds, :, inds] = 0
    ordered[:, inds, inds] = 0
    if ordered.min() < 0 or not np.isclose(ordered.sum(), 1, rtol=0, atol=1e-9):
        raise ValueError("invalid podium distribution")
    pair = ordered.sum(0) + ordered.sum(1) + ordered.sum(2)
    pair = pair + pair.T
    top = pair.sum(0) / 2
    if not np.isclose(top.sum(), 3) or not np.allclose(np.diag(pair), 0):
        raise ValueError("invalid top-three marginals")
    return top, pair


def race_masks(odds, ranks, popularity):
    short = (odds >= 10) & (popularity >= 6)
    a, b = np.triu_indices(len(ranks), 1)
    podium = (ranks >= 1) & (ranks <= 3)
    y = podium.astype(float)
    yp = (podium[a] & podium[b]).astype(float)
    return a, b, y, yp, short, short[a] | short[b]


def record(scores, calibration, cohort, day, rid, model, event, p, y):
    if len(y) == 0:
        return
    if not np.isfinite(p).all() or np.any((p < 0) | (p > 1)):
        raise ValueError("invalid event probability")
    safe = np.clip(p, 1e-12, 1 - 1e-12)
    ll = -(xlogy(y, safe) + xlogy(1-y, 1-safe)).mean()
    scores.append((cohort, day, rid, model, event, np.mean((p-y)**2), ll, len(y),
                   p.sum(), y.sum(), y[np.flatnonzero(np.isclose(p, p.max(), rtol=0, atol=1e-12))[0]]))
    key = (cohort, model, event)
    if key not in calibration:
        calibration[key] = np.zeros((3, len(BINS)-1))
    bucket = np.searchsorted(BINS, p, side="right") - 1
    for dest, weights in zip(calibration[key], (None, p, y)):
        dest += np.bincount(bucket, weights=weights, minlength=len(BINS)-1)


def score_field(scores, bins, cohort, row, models, stored=None):
    rid, day, _, odds, ranks, popularity = row
    a, b, y, yp, short, sp = race_masks(odds, ranks, popularity)
    for name, powers in models.items():
        top, pair = probabilities(odds, powers)
        pp = pair[a, b]
        for event, p, truth in zip(EVENTS, (top, top[short], pp, pp[sp]), (y, y[short], yp, yp[sp])):
            record(scores, bins, cohort, day, rid, name, event, p, truth)
    for name, p in (stored or {}).items():
        record(scores, bins, cohort, day, rid, name, "top3", p, y)
        record(scores, bins, cohort, day, rid, name, "longshotTop3", p[short], y[short])


def paired_interval(delta):
    daily = delta.groupby("date").brier.agg(["sum", "count"])
    if len(daily) < 20:
        return None
    idx = np.random.default_rng(SEED).integers(len(daily), size=(3000, len(daily)))
    draws = daily["sum"].to_numpy()[idx].sum(1) / daily["count"].to_numpy()[idx].sum(1)
    return np.quantile(draws, [.025, .975]).tolist()


def summarize(scores, baseline):
    rows = []
    for (cohort, event), g in scores.groupby(["cohort", "event"]):
        base = g[g.model == baseline].set_index("rid")
        for model, m in g.groupby("model"):
            m = m.set_index("rid")
            if not m.index.is_unique or set(m.index) != set(base.index):
                raise ValueError("mismatched scoring cohorts")
            diff = m.brier - base.brier
            rows.append(dict(cohort=cohort, event=event, model=model, races=len(m),
                             days=m.date.nunique(), observations=int(m.n.sum()),
                             predicted=m.prob.sum()/m.n.sum(), observed=m.hits.sum()/m.n.sum(),
                             topChoiceHitRate=m.choice.mean(), brier=m.brier.mean(), logLoss=m.ll.mean(),
                             deltaVsBaseline=diff.mean(), delta95=paired_interval(m.assign(brier=diff))))
    return rows


def replay(root, models, scores, bins, history):
    audit = json.loads((root/"AlignedPortfolioReview.json").read_text())
    if (audit.get("projectionState") != "verified" or audit["aligned"]["countsAreCurrent"] is not True
            or audit.get("cohortLockRecoveryRequired") or len(audit["races"]) != audit["aligned"]["racesObserved"]):
        raise ValueError("verified cohort required")
    excluded = {(r["raceDate"], r["raceID"]) for r in audit["quality"]["resultExclusions"]}
    counts = {"audited": len(audit["races"]), "matched": audit["aligned"]["matchedResultRaces"],
              "unmatchedOrExcluded": 0, "fieldIneligible": 0, "eligible": 0, "fresh": 0}
    overlap = []
    for row in audit["races"]:
        rid, day = row["raceID"], row["raceDate"]
        if row["resultState"] != "matched" or (day, rid) in excluded:
            counts["unmatchedOrExcluded"] += 1
            continue
        saved = capture.load(root, day, rid)
        race = saved["prediction"]
        if (saved["fingerprint"] != row["inputFingerprint"] or race["predictionTiming"] != "live_10min"
                or race["captureQuality"] != "formal_10min"):
            raise ValueError("unverified prediction")
        h = pd.DataFrame(race["horses"]).sort_values("number")
        nums = h.number.to_numpy(int)
        finish = row["actualFinish"]
        if set(finish) != set(map(str, nums)) or len(set(nums)) != len(nums):
            raise ValueError("roster mismatch")
        ranks = np.array([finish[str(n)] for n in nums], dtype=float)
        odds = h.odds.to_numpy(float)
        popularity = h.popularity.to_numpy(float)
        if (len(nums) < 8 or not race["course"].startswith(("芝", "ダ")) or not np.isfinite([odds, popularity]).all()
                or (odds < 1).any() or any((ranks == k).sum() != 1 for k in (1, 2, 3))):
            counts["fieldIneligible"] += 1
            continue
        stored = {"formalAI": h.aiTop3Probability.to_numpy()/100,
                  "formalMarket": h.marketTop3Probability.to_numpy()/100}
        stored["fixedHalfBlend"] = .5 * (stored["formalAI"] + stored["formalMarket"])
        item = (rid, day, nums, odds, ranks, popularity)
        score_field(scores, bins, "T10", item, models, stored)
        counts["eligible"] += 1
        closing = history.get(rid)
        if (closing is not None and day == closing[1] and np.array_equal(nums, closing[2])
                and np.array_equal(ranks, closing[4])):
            y = (ranks <= 3).astype(float)
            for source, prices in (("T10", odds), ("closing", closing[3])):
                brier = {name: float(np.mean((probabilities(prices, powers)[0] - y) ** 2))
                         for name, powers in models.items()}
                overlap.append(dict(source=source, date=day, rid=rid, **brier))
        if race.get("winOddsFreshness", {}).get("publicationFreshnessStatus") == "verified_within_30m":
            score_field(scores, bins, "T10Fresh", item, models, stored)
            counts["fresh"] += 1
    comparisons = []
    if overlap:
        for source, g in pd.DataFrame(overlap).groupby("source"):
            comparisons.append(dict(source=source, races=g.rid.nunique(), days=g.date.nunique(),
                                    first=g.date.min(), last=g.date.max(),
                                    equalRaceTop3Brier=g[list(models)].mean().to_dict()))
    return counts, comparisons


def run(root, output):
    history = root/"production/production_history.parquet"
    fields, n_races, n_rows = history_fields(history)
    train = [row for row in fields if int(row[1][:4]) <= TRAIN_END]
    models = fit_powers(train)
    scores, bins = [], {}
    for row in fields:
        year = int(row[1][:4])
        if year > TRAIN_END:
            score_field(scores, bins, str(year), row, models)
    audit, overlap = replay(root, models, scores, bins, {r[0]: r for r in fields})
    df = pd.DataFrame(scores, columns="cohort date rid model event brier ll n prob hits choice".split())
    bin_rows = []
    for (cohort, model, event), mat in bins.items():
        for lo, hi, (n, p, y) in zip(BINS, BINS[1:], mat.T):
            if n:
                bin_rows.append(dict(cohort=cohort, model=model, event=event, lo=lo, hi=min(hi, 1.),
                                     observations=int(n), predicted=p/n, observed=y/n))
    output.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(bin_rows).to_csv(output/"calibration.csv", index=False)
    info = dict(historySha256=hashlib.sha256(history.read_bytes()).hexdigest(), sourceRaces=n_races,
                sourceRows=n_rows, eligibleHistory=len(fields), trainingRaces=len(train), trainingEnd=TRAIN_END,
                finalOddsThrough=max(r[1] for r in fields), coefficients=models, t10Audit=audit,
                identicalFieldsAtBothTimes=overlap, metrics=summarize(df, "marketPL"))
    (output/"position_results.json").write_text(json.dumps(info, ensure_ascii=False, indent=2, allow_nan=False)+"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.root, args.output)
