"""Offline only. Estimate conditional Wide payouts, then replay a fixed T-10 panel."""
import argparse
import hashlib
import json
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd

import formal_portfolio_capture as capture
from aligned_portfolio_review import wide_results
from evaluate_longshot_top3_v2 import aligned_candidates, verified_fresh_win_odds
from inspect_frozen_win_probabilities import official_podium
from jra_wide_pilot import frozen_models
from longshot_top3_v2_runtime import path_for
from research_longshot_wide_coherent import outcome_probabilities, pair_marginals, probability_of_any
from research_longshot_wide_odds_replay import frozen_coherent_field
from research_longshot_wide_portfolio import closing_edges
from train_longshot_top3 import odds_underdog

START = "2026-11-23"
SOURCE = "6ec81710c38f9be307232121099ea69221f798add367fe0515abd35dcb29d4c2"
REFERENCE = "1237ef51520bb61485e6be8b86686be1b727183bcf4bbe2dbd614fd641069d91"


def read_csv(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"unexpected data version {path}")
    return pd.read_csv(path, dtype={"raceID": str})


def fit(data, held_out):
    before = data.loc[pd.to_datetime(data.date) < pd.Timestamp(START)]
    if (set(before.raceID) & set(held_out) or before.duplicated(["raceID", "a", "b"]).any()
            or not before.hit.isin([0, 1]).all() or not before.market.between(1e-12, 1).all()
            or not np.isfinite(before.payout).all() or (before.payout < 0).any()
            or not ((before.payout > 0) == (before.hit == 1)).all()):
        raise ValueError("invalid training pairs, payouts or overlap")
    won = before[before.hit == 1]
    if won.market.nunique() < 2:
        raise ValueError("insufficient training variation")
    x, y = np.log(won.market), np.log(won.payout)
    slope, intercept = np.polyfit(x, y, 1)
    return dict(intercept=float(intercept), slope=float(slope),
                smear=float(np.exp(y - intercept - slope*x).mean()),
                low=float(won.market.min()), high=float(won.market.max()),
                first=before.date.min(), last=before.date.max(), days=before.date.nunique(),
                races=before.raceID.nunique(), winners=len(won))


def predict(model, market):
    x = np.clip(market, model["low"], model["high"])
    return model["smear"] * np.exp(model["intercept"] + model["slope"] * np.log(x))


def cards(field, n, outcomes, expected, k):
    """Exact k-edge union maximum, with and without the baseline reward floor."""
    q = pair_marginals(field, outcomes)
    pool = field.candidate_edges
    if (k not in (2, 3) or len(pool) < k or not np.isfinite(expected[pool]).all()
            or not np.isfinite(q).all() or (outcomes < 0).any() or abs(outcomes.sum()-1) > 1e-10):
        raise ValueError("invalid card inputs")
    rank = pool[np.argsort(-q[pool], kind="stable")[:k]]
    floor = probability_of_any(field.edges, outcomes, rank)
    # Union bound: even the largest k-1 partners cannot rescue smaller edges.
    eligible = np.sort(pool[q[pool] >= floor - q[rank[:-1]].sum() - 1e-12])
    options = np.array(list(combinations(eligible, k)))
    both = np.zeros((len(q), len(q)))
    for i, j in combinations(range(3), 2):
        a, b = field.edges[:, i], field.edges[:, j]
        both[a, b] = both[b, a] = outcomes
    chance = q[options].sum(axis=1)
    for i, j in combinations(range(k), 2):
        chance -= both[options[:, i], options[:, j]]
    if k == 3:
        a, b, c = options.T
        chance += (closing_edges(n)[a, b] == c) * both[a, b]
    reward = expected[options].sum(axis=1)

    def choose(min_reward):
        idx = np.flatnonzero((chance >= floor-1e-12) & (reward >= min_reward-1e-9))
        idx = idx[chance[idx] >= chance[idx].max()-1e-12]
        choice = idx[reward[idx].argmax()]
        selected = options[choice]
        if abs(probability_of_any(field.edges, outcomes, selected) - chance[choice]) > 1e-10:
            raise ValueError("union mismatch")
        return selected
    return {"rank": rank, "guard": choose(expected[rank].sum()), "maxHit": choose(0)}


def replay(book, snapshots, reference, model):
    audit = json.loads((book/"AlignedPortfolioReview.json").read_text())
    if (audit["projectionState"] != "verified" or audit["aligned"]["countsAreCurrent"] is not True
            or audit.get("cohortLockRecoveryRequired") or len(audit["races"]) != audit["aligned"]["racesObserved"]):
        raise ValueError("verified audit required")
    excluded = {(r["raceDate"], r["raceID"]) for r in audit["quality"]["resultExclusions"]}
    races = {(r["raceDate"], r["raceID"]): r for r in audit["races"] if r["resultState"] == "matched"}
    models, rows = frozen_models(), []
    for (day, rid), raw in reference.groupby(["date", "raceID"]):
        if day < START or (day, rid) in excluded or (day, rid) not in races:
            raise ValueError(f"invalid test race {rid}")
        row = races[day, rid]
        frozen = capture.load(book, day, rid)
        if row["inputFingerprint"] != frozen["fingerprint"]:
            raise ValueError("T-10 fingerprint mismatch")
        race = frozen["prediction"]
        saved = json.loads(path_for(snapshots, day, rid).read_text())
        if not aligned_candidates(race, saved):
            raise ValueError("missing longshot candidates")
        fresh, _ = verified_fresh_win_odds(race)
        horses = sorted(race["horses"], key=lambda h: h["number"])
        longshot = odds_underdog([h["popularity"] for h in horses], [h["odds"] for h in horses])
        field, pairs = frozen_coherent_field(race, horses, longshot, saved)
        p = outcome_probabilities(field, models["coherentV2"])
        q = pair_marginals(field, p)
        market = pair_marginals(field, outcome_probabilities(field, models["market"]))
        expected = q * predict(model, market)
        choices = {k: cards(field, len(horses), p, expected, k) for k in (2, 3)}
        # Only inspect finish/payout and archived baseline tickets after selection.
        podium = official_podium(row["actualFinish"], [h["number"] for h in horses], 3, rid)
        payouts = wide_results(book, race, podium)
        if not payouts:
            raise ValueError(f"missing payout data {rid}")
        base = raw.sort_values("ticket")
        rank = choices[3]["rank"]
        keys = [f"{a:02}{b:02}" for a, b in pairs]
        if (base.ticket.tolist() != [1, 2, 3] or not np.array_equal(pairs[rank], base[["a","b"]].values)
                or not np.allclose(q[rank], base.pairProbability, atol=1e-10, rtol=0)
                or [payouts[keys[i]][1] for i in rank] != base.payout.tolist()):
            raise ValueError(f"baseline discrepancy {rid}")
        for k, variants in choices.items():
            for method, selected in variants.items():
                rows.append(dict(day=day, raceID=rid, fresh=bool(fresh), k=k, method=method,
                                 tickets=" ".join(sorted(keys[i] for i in selected)),
                                 pAny=probability_of_any(field.edges, p, selected),
                                 expectedYen=float(expected[selected].sum()),
                                 paid=sum(payouts[keys[i]][1] for i in selected)))
    return pd.DataFrame(rows), audit["generatedAtJST"]


def summarize(frame):
    result = {}
    for (k, method), group in frame.groupby(["k", "method"]):
        ref = frame[(frame.k == k) & (frame.method == "rank")].set_index("raceID").loc[group.raceID]
        hits = group.paid.values > 0
        cost = int(k)*100
        result[f"{k}/{method}"] = dict(
            races=len(group), stakes=len(group)*cost, paid=int(group.paid.sum()), hits=int(hits.sum()),
            profits=int((group.paid > cost).sum()), changed=int((group.tickets.values != ref.tickets.values).sum()),
            gained=int((hits & (ref.paid.values == 0)).sum()), lost=int((~hits & (ref.paid.values > 0)).sum()),
            hitPct=round(100*hits.mean(), 4), returnPct=round(group.paid.mean()*100/cost, 4),
            meanPredictedHitPct=round(100*group.pAny.mean(), 4),
            estimatedReturnPct=round(group.expectedYen.mean()*100/cost, 4))
    return result


def marginal(two, three, expense=None):
    if not two.index.equals(three.index) or (three < two).any():
        raise ValueError("non-nested payouts")
    def outcome(paid, cost):
        return dict(stake=int(cost), paid=int(paid.sum()), hits=int((paid > 0).sum()),
                    hitPct=round(100*(paid > 0).mean(), 4),
                    returnPct=round(100*paid.sum()/cost, 4))
    n = len(two)
    report = dict(races=n, two=outcome(two, n*200), three=outcome(three, n*300),
                  extraHits=int(((two == 0) & (three > 0)).sum()),
                  thirdYen=int((three-two).sum()), thirdReturnPct=round((three-two).mean(), 4))
    if expense is not None:
        if not expense.index.equals(two.index) or not np.isfinite(expense).all():
            raise ValueError("missing forecasts")
        add = expense >= 100
        report["exploratory"] = dict(thirds=int(add.sum()),
                                     **outcome(three.where(add, two), 200*n+100*add.sum()))
    return report


def historical_rank(train):
    ordered = train[train.date < START].sort_values(["raceID", "coherentV2"], ascending=[True, False],
                                                    kind="stable")
    top = ordered.groupby("raceID").head(3).copy()
    top["position"] = top.groupby("raceID").cumcount()
    paid = top.pivot(index="raceID", columns="position", values="payout")
    if paid.isna().any().any():
        raise ValueError("three pairs required")
    return marginal(paid[0]+paid[1], paid.sum(axis=1))


def rank_diagnostic(frame):
    rank = frame[frame.method == "rank"]
    two, three = [rank[rank.k == k].set_index("raceID") for k in (2, 3)]
    if not all(set(a.split()) < set(b.split()) for a, b in zip(two.tickets, three.tickets, strict=True)):
        raise ValueError("rank cards must be nested")
    return marginal(two.paid, three.paid, three.expectedYen-two.expectedYen)


def main(artifact, book, snapshots, output):
    train = read_csv(artifact/"longshot_wide_coherent/verified_payout_pairs_2026.csv", SOURCE)
    ref = read_csv(artifact/"longshot_wide_portfolio_t10/tickets_t10.csv", REFERENCE)
    ref = ref[(ref.model == "coherentV2") & (ref.policy == "pairRank")]
    if ref.raceID.nunique() != 80 or len(ref) != 240:
        raise ValueError("incomplete fixed panel")
    model = fit(train, ref.raceID)
    frame, audit = replay(book, snapshots, ref, model)
    result = dict(trainSHA256=SOURCE, referenceSHA256=REFERENCE, auditJST=audit, model=model,
                  all=summarize(frame), freshWin=summarize(frame[frame.fresh]),
                  thirdTicket=dict(historicalFinal=historical_rank(train), t10=rank_diagnostic(frame),
                                   freshWin=rank_diagnostic(frame[frame.fresh]),
                                   days={d: rank_diagnostic(v) for d, v in frame.groupby("day")}),
                  days={d: summarize(v) for d, v in frame.groupby("day")})
    output.mkdir(exist_ok=True, parents=True)
    (output/"results.json").write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")
    frame.to_csv(output/"cards.csv", index=False, float_format="%.10f")
    print(json.dumps(result["thirdTicket"], indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("artifact", "book", "snapshots", "output"):
        parser.add_argument(name, type=Path)
    main(**vars(parser.parse_args()))
